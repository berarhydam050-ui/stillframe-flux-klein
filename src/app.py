"""
Stillframe – FLUX 3 Image Klein on Modal
Supports Free (4-step distilled, ad-gated) and Paid (50-step base) in one app.
"""

from __future__ import annotations

import io
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import modal

# Support both package import and direct `modal deploy src/app.py`
try:
    from .config import (
        APP_NAME,
        FREE_GUIDANCE,
        FREE_STEPS,
        GPU,
        MODEL_BASE,
        MODEL_DISTILLED,
        MONETAG_POSTBACK_SECRET,
        PAID_GUIDANCE,
        PAID_STEPS,
        VOLUME_NAME,
        Mode,
    )
except ImportError:
    from config import (
        APP_NAME,
        FREE_GUIDANCE,
        FREE_STEPS,
        GPU,
        MODEL_BASE,
        MODEL_DISTILLED,
        MONETAG_POSTBACK_SECRET,
        PAID_GUIDANCE,
        PAID_STEPS,
        VOLUME_NAME,
        Mode,
    )

# ---------------------------------------------------------------------------
# Image & App
# ---------------------------------------------------------------------------

MINUTES = 60

cuda_image = (
    modal.Image.from_registry(
        "nvidia/cuda:12.4.0-devel-ubuntu22.04",
        add_python="3.11",
    )
    .entrypoint([])
    .apt_install(
        "git",
        "libglib2.0-0",
        "libsm6",
        "libxrender1",
        "libxext6",
        "ffmpeg",
        "libgl1",
    )
    .pip_install(
        "torch==2.5.1",
        "torchvision",
        "accelerate>=1.0.0",
        "safetensors>=0.4.5",
        "sentencepiece",
        "protobuf",
        "huggingface_hub[hf_transfer]>=0.26.0",
        "transformers>=4.46.0",
        "Pillow",
        "numpy<2",
        "fastapi[standard]",
        "pydantic>=2.0",
        # Latest diffusers for FLUX 3 support
        "git+https://github.com/huggingface/diffusers.git",
    )
    .env(
        {
            "HF_HUB_ENABLE_HF_TRANSFER": "1",
            "TORCHINDUCTOR_CACHE_DIR": "/root/.inductor-cache",
        }
    )
)

app = modal.App(APP_NAME, image=cuda_image)

# Persistent volume for model weights + optional output cache
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Shared state
stats = modal.Dict.from_name(f"{APP_NAME}-stats", create_if_missing=True)
# Stores allowed free generations: ymid -> {"telegram_user_id": ..., "expires": ...}
rewarded_ymids = modal.Dict.from_name(f"{APP_NAME}-rewarded", create_if_missing=True)
# Job status: job_id -> status dict
jobs = modal.Dict.from_name(f"{APP_NAME}-jobs", create_if_missing=True)


# ---------------------------------------------------------------------------
# Model class – loads both pipelines (or lazy)
# ---------------------------------------------------------------------------

@app.cls(
    gpu=GPU,
    timeout=20 * MINUTES,
    scaledown_window=10 * MINUTES,
    secrets=[modal.Secret.from_name("huggingface")],
    volumes={"/cache": volume},
    container_idle_timeout=5 * MINUTES,
)
class FluxKlein:
    """Holds both distilled and base pipelines."""

    @modal.enter()
    def load(self):
        import torch
        from diffusers import ModularPipeline  # FLUX 3 uses ModularPipeline in recent diffusers
        from huggingface_hub import login

        hf_token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN")
        if hf_token:
            login(token=hf_token)

        print("Loading FLUX 3 Image Klein (distilled)...")
        # Prefer ModularPipeline as shown in official docs
        try:
            self.pipe_distilled = ModularPipeline.from_pretrained(
                MODEL_DISTILLED,
                torch_dtype=torch.bfloat16,
                cache_dir="/cache/hf",
            )
            self.pipe_distilled.load_components(
                dtype={"vae": torch.float32, "default": torch.bfloat16}
            )
            self.pipe_distilled.to("cuda")
            print("✅ Distilled model loaded")
        except Exception as e:
            print(f"ModularPipeline failed for distilled, falling back: {e}")
            from diffusers import DiffusionPipeline
            self.pipe_distilled = DiffusionPipeline.from_pretrained(
                MODEL_DISTILLED,
                torch_dtype=torch.bfloat16,
                cache_dir="/cache/hf",
            ).to("cuda")

        print("Loading FLUX 3 Image Klein Base...")
        try:
            self.pipe_base = ModularPipeline.from_pretrained(
                MODEL_BASE,
                torch_dtype=torch.bfloat16,
                cache_dir="/cache/hf",
            )
            self.pipe_base.load_components(
                dtype={"vae": torch.float32, "default": torch.bfloat16}
            )
            self.pipe_base.to("cuda")
            print("✅ Base model loaded")
        except Exception as e:
            print(f"ModularPipeline failed for base, falling back: {e}")
            from diffusers import DiffusionPipeline
            self.pipe_base = DiffusionPipeline.from_pretrained(
                MODEL_BASE,
                torch_dtype=torch.bfloat16,
                cache_dir="/cache/hf",
            ).to("cuda")

        # Keep only one on GPU if VRAM is tight – for H100 we can keep both
        self._current = None

    def _select_pipe(self, mode: Mode):
        if mode == "free":
            return self.pipe_distilled
        return self.pipe_base

    @modal.method()
    def generate(
        self,
        prompt: str,
        mode: Mode = "paid",
        steps: Optional[int] = None,
        width: int = 1024,
        height: int = 1024,
        seed: Optional[int] = None,
        guidance_scale: Optional[float] = None,
        negative_prompt: Optional[str] = None,
        reference_images: Optional[List[bytes]] = None,
    ) -> bytes:
        """Run inference and return PNG bytes."""
        import torch
        from PIL import Image

        pipe = self._select_pipe(mode)

        if steps is None:
            steps = FREE_STEPS if mode == "free" else PAID_STEPS

        if guidance_scale is None:
            guidance_scale = FREE_GUIDANCE if mode == "free" else PAID_GUIDANCE

        generator = None
        if seed is not None:
            generator = torch.Generator(device="cuda").manual_seed(int(seed))

        # Basic call – extend later for multi-reference / editing
        kwargs = {
            "prompt": prompt,
            "num_inference_steps": steps,
            "width": width,
            "height": height,
            "generator": generator,
            "output_type": "pil",
        }

        # Distilled often doesn't use guidance; base does
        if mode == "paid":
            kwargs["guidance_scale"] = guidance_scale

        if negative_prompt:
            kwargs["negative_prompt"] = negative_prompt

        # TODO: add reference image support for editing when needed
        # if reference_images:
        #     ...

        print(f"Generating [{mode}] steps={steps} size={width}x{height}")
        t0 = time.time()
        result = pipe(**kwargs)
        image: Image.Image = result.images[0]
        elapsed = time.time() - t0
        print(f"Done in {elapsed:.2f}s")

        buf = io.BytesIO()
        image.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


# ---------------------------------------------------------------------------
# Web endpoints
# ---------------------------------------------------------------------------

@app.function(
    image=cuda_image,
    secrets=[modal.Secret.from_name("huggingface")],
    timeout=5 * MINUTES,
)
@modal.fastapi_endpoint(method="POST")
def generate(item: Dict[str, Any]):
    """
    Main generation endpoint used by the Mini App.

    Body example:
    {
      "prompt": "...",
      "mode": "free" | "paid",
      "steps": 4,                     # optional
      "width": 1024,
      "height": 1024,
      "seed": 42,
      "telegram_user_id": 123456789,
      "ymid": "user123_free_abc",     # required when mode=free
      "job_id": "optional-client-id"
    }
    """
    from fastapi.responses import JSONResponse

    prompt = (item.get("prompt") or "").strip()
    if not prompt:
        return JSONResponse({"error": "prompt is required"}, status_code=400)

    mode: Mode = item.get("mode", "paid")
    if mode not in ("free", "paid"):
        return JSONResponse({"error": "mode must be 'free' or 'paid'"}, status_code=400)

    telegram_user_id = item.get("telegram_user_id")
    ymid = item.get("ymid")
    job_id = item.get("job_id") or str(uuid.uuid4())

    # ---------- Free-tier gate ----------
    if mode == "free":
        if not ymid:
            return JSONResponse(
                {"error": "ymid is required for free generation (ad verification)"},
                status_code=400,
            )
        allowed = rewarded_ymids.get(ymid)
        if not allowed:
            return JSONResponse(
                {
                    "error": "Ad not verified yet. Watch the rewarded ad first.",
                    "code": "AD_REQUIRED",
                },
                status_code=403,
            )
        # Optional: bind to telegram user
        if telegram_user_id and allowed.get("telegram_user_id") not in (None, telegram_user_id):
            return JSONResponse({"error": "ymid does not match this user"}, status_code=403)

        # Consume the reward so it can't be reused
        try:
            del rewarded_ymids[ymid]
        except KeyError:
            pass

    # Record job
    jobs[job_id] = {
        "status": "queued",
        "mode": mode,
        "prompt": prompt[:200],
        "created_at": time.time(),
        "telegram_user_id": telegram_user_id,
    }

    # Update pending counter carefully
    pending = stats.get("pending", 0)
    stats["pending"] = pending + 1

    try:
        steps = item.get("steps")
        if steps is None:
            steps = FREE_STEPS if mode == "free" else PAID_STEPS

        width = int(item.get("width", 1024))
        height = int(item.get("height", 1024))
        seed = item.get("seed")

        # Spawn the actual GPU work
        call = FluxKlein().generate.spawn(
            prompt=prompt,
            mode=mode,
            steps=steps,
            width=width,
            height=height,
            seed=seed,
        )

        jobs[job_id] = {
            **jobs[job_id],
            "status": "running",
            "modal_call_id": call.object_id,
        }

        # For simplicity we wait here (short jobs). For very high load you can
        # return job_id immediately and poll /status.
        png_bytes = call.get()  # blocks until done

        # Optionally upload to R2 / S3 / Telegram later
        # For now return base64 so Mini App can display immediately
        import base64

        b64 = base64.b64encode(png_bytes).decode("ascii")

        jobs[job_id] = {
            **jobs[job_id],
            "status": "completed",
            "finished_at": time.time(),
            "steps": steps,
        }

        return {
            "job_id": job_id,
            "status": "completed",
            "mode": mode,
            "steps": steps,
            "image_base64": b64,
            "mime": "image/png",
        }

    except Exception as e:
        jobs[job_id] = {
            **jobs.get(job_id, {}),
            "status": "failed",
            "error": str(e),
            "finished_at": time.time(),
        }
        return JSONResponse({"error": str(e), "job_id": job_id}, status_code=500)

    finally:
        # Always decrement pending
        try:
            current = stats.get("pending", 1)
            stats["pending"] = max(0, current - 1)
        except Exception:
            pass


@app.function(image=cuda_image)
@modal.fastapi_endpoint(method="GET")
def monetag_postback(
    secret: str = "",
    ymid: str = "",
    reward_event_type: str = "",
    event_type: str = "",
    telegram_id: str = "",
    request_var: str = "",
    estimated_price: str = "",
    zone_id: str = "",
):
    """
    Monetag Postback endpoint.
    Only grants a free generation when reward_event_type == "valued".
    Deduplicates on ymid.
    """
    from fastapi.responses import PlainTextResponse

    if secret != MONETAG_POSTBACK_SECRET:
        return PlainTextResponse("forbidden", status_code=403)

    if not ymid:
        return PlainTextResponse("missing ymid", status_code=400)

    # Only reward on valued events
    if reward_event_type != "valued":
        return PlainTextResponse("ignored (non_valued)", status_code=200)

    # Deduplicate
    if ymid in rewarded_ymids:
        return PlainTextResponse("already processed", status_code=200)

    # Grant the free generation token (expires in 10 minutes)
    rewarded_ymids[ymid] = {
        "telegram_user_id": int(telegram_id) if telegram_id.isdigit() else None,
        "request_var": request_var,
        "estimated_price": estimated_price,
        "granted_at": time.time(),
        "expires": time.time() + 600,
    }

    print(f"✅ Monetag reward granted for ymid={ymid} user={telegram_id}")
    return PlainTextResponse("ok", status_code=200)


@app.function(image=cuda_image)
@modal.fastapi_endpoint(method="GET")
def status(job_id: str = ""):
    """Simple job status lookup."""
    if not job_id:
        return {"error": "job_id required"}
    data = jobs.get(job_id)
    if not data:
        return {"error": "job not found"}
    return data


@app.function(image=cuda_image)
@modal.fastapi_endpoint(method="GET")
def health():
    """Health + basic stats."""
    return {
        "app": APP_NAME,
        "status": "ok",
        "pending": stats.get("pending", 0),
        "models": {
            "free": MODEL_DISTILLED,
            "paid": MODEL_BASE,
        },
        "default_steps": {
            "free": FREE_STEPS,
            "paid": PAID_STEPS,
        },
    }


# ---------------------------------------------------------------------------
# Local test entrypoint
# ---------------------------------------------------------------------------

@app.local_entrypoint()
def main(prompt: str = "a majestic fox sitting in deep snow, cinematic lighting"):
    """Quick local test: modal run src/app.py"""
    print("Testing paid (base) generation...")
    png = FluxKlein().generate.remote(
        prompt=prompt,
        mode="paid",
        steps=8,  # smaller for test
        width=768,
        height=768,
    )
    out = Path("test_output.png")
    out.write_bytes(png)
    print(f"Saved {out} ({len(png)} bytes)")
