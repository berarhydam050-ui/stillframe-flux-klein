"""
Stillframe – FLUX 3 Image Klein on Modal
Supports Free (4-step distilled, ad-gated) and Paid (50-step base) in one app.

Security notes (2026-12):
- Monetag postback uses constant-time secret compare
- Paid mode requires STILLFRAME_API_SECRET when configured
- Per-user rate limiting via Modal Dict
- Prompt length / image size limits
- Job status does not leak full prompt or internal errors
- Error responses are generic
"""

from __future__ import annotations

import base64
import hmac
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
        MAX_HEIGHT,
        MAX_PROMPT_CHARS,
        MAX_WIDTH,
        MIN_SIZE,
        MODEL_BASE,
        MODEL_DISTILLED,
        MONETAG_POSTBACK_SECRET,
        PAID_GUIDANCE,
        PAID_STEPS,
        RATE_LIMIT_MAX_FREE,
        RATE_LIMIT_MAX_PAID,
        RATE_LIMIT_WINDOW_SEC,
        REWARD_TTL_SEC,
        STILLFRAME_API_SECRET,
        VOLUME_NAME,
        Mode,
    )
except ImportError:
    from config import (
        APP_NAME,
        FREE_GUIDANCE,
        FREE_STEPS,
        GPU,
        MAX_HEIGHT,
        MAX_PROMPT_CHARS,
        MAX_WIDTH,
        MIN_SIZE,
        MODEL_BASE,
        MODEL_DISTILLED,
        MONETAG_POSTBACK_SECRET,
        PAID_GUIDANCE,
        PAID_STEPS,
        RATE_LIMIT_MAX_FREE,
        RATE_LIMIT_MAX_PAID,
        RATE_LIMIT_WINDOW_SEC,
        REWARD_TTL_SEC,
        STILLFRAME_API_SECRET,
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

# Persistent volume for model weights
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Shared state
stats = modal.Dict.from_name(f"{APP_NAME}-stats", create_if_missing=True)
# ymid -> {telegram_user_id, expires, ...}
rewarded_ymids = modal.Dict.from_name(f"{APP_NAME}-rewarded", create_if_missing=True)
# job_id -> limited status dict (no full prompt / no exception text)
jobs = modal.Dict.from_name(f"{APP_NAME}-jobs", create_if_missing=True)
# rate limit buckets: key -> list of timestamps
rate_buckets = modal.Dict.from_name(f"{APP_NAME}-ratelimit", create_if_missing=True)


def _safe_compare(a: str, b: str) -> bool:
    """Constant-time string compare."""
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _rate_limit_key(user_id: Any, mode: str) -> str:
    return f"{mode}:{user_id or 'anon'}"


def _check_rate_limit(user_id: Any, mode: str) -> bool:
    """Return True if the request is allowed."""
    key = _rate_limit_key(user_id, mode)
    now = time.time()
    window = RATE_LIMIT_WINDOW_SEC
    limit = RATE_LIMIT_MAX_FREE if mode == "free" else RATE_LIMIT_MAX_PAID

    try:
        timestamps: List[float] = list(rate_buckets.get(key) or [])
    except Exception:
        timestamps = []

    # Drop expired
    timestamps = [t for t in timestamps if now - t < window]
    if len(timestamps) >= limit:
        rate_buckets[key] = timestamps
        return False

    timestamps.append(now)
    rate_buckets[key] = timestamps
    return True


def _clamp_size(w: int, h: int) -> tuple[int, int]:
    w = max(MIN_SIZE, min(MAX_WIDTH, int(w or 1024)))
    h = max(MIN_SIZE, min(MAX_HEIGHT, int(h or 1024)))
    # Keep multiples of 16 for most diffusion models
    w = (w // 16) * 16
    h = (h // 16) * 16
    return w, h


# ---------------------------------------------------------------------------
# Model class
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
        from huggingface_hub import login

        hf_token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN")
        if hf_token:
            login(token=hf_token)

        print("Loading FLUX 3 Image Klein (distilled)...")
        try:
            from diffusers import ModularPipeline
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
            from diffusers import ModularPipeline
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
        # Hard caps so clients cannot force extreme step counts
        if mode == "free":
            steps = max(1, min(int(steps), 16))
        else:
            steps = max(1, min(int(steps), 60))

        if guidance_scale is None:
            guidance_scale = FREE_GUIDANCE if mode == "free" else PAID_GUIDANCE

        generator = None
        if seed is not None:
            generator = torch.Generator(device="cuda").manual_seed(int(seed) % (2**32))

        width, height = _clamp_size(width, height)

        kwargs = {
            "prompt": prompt,
            "num_inference_steps": steps,
            "width": width,
            "height": height,
            "generator": generator,
            "output_type": "pil",
        }

        if mode == "paid":
            kwargs["guidance_scale"] = guidance_scale

        if negative_prompt:
            kwargs["negative_prompt"] = str(negative_prompt)[:500]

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
    secrets=[
        modal.Secret.from_name("huggingface"),
        # Create with:
        # modal secret create monetag MONETAG_POSTBACK_SECRET=...
        # modal secret create stillframe-api STILLFRAME_API_SECRET=...
        modal.Secret.from_name("monetag", required=False),
        modal.Secret.from_name("stillframe-api", required=False),
    ],
    timeout=5 * MINUTES,
)
@modal.fastapi_endpoint(method="POST")
def generate(item: Dict[str, Any]):
    """
    Main generation endpoint used by the Mini App.

    Security:
    - Free mode requires a valid, unconsumed ymid from Monetag postback
    - Paid mode requires api_secret when STILLFRAME_API_SECRET is set
    - Per-user rate limits
    - Prompt length and size clamps
    """
    from fastapi.responses import JSONResponse

    # Re-read secrets that may come from Modal secrets
    monetag_secret = os.environ.get("MONETAG_POSTBACK_SECRET") or MONETAG_POSTBACK_SECRET
    api_secret = os.environ.get("STILLFRAME_API_SECRET") or STILLFRAME_API_SECRET

    prompt = (item.get("prompt") or "").strip()
    if not prompt:
        return JSONResponse({"error": "prompt is required"}, status_code=400)
    if len(prompt) > MAX_PROMPT_CHARS:
        return JSONResponse({"error": "prompt too long"}, status_code=400)

    mode: Mode = item.get("mode", "paid")
    if mode not in ("free", "paid"):
        return JSONResponse({"error": "mode must be 'free' or 'paid'"}, status_code=400)

    telegram_user_id = item.get("telegram_user_id")
    ymid = item.get("ymid")
    job_id = item.get("job_id") or str(uuid.uuid4())

    # ---------- Paid mode protection ----------
    if mode == "paid" and api_secret:
        provided = str(item.get("api_secret") or item.get("_api_secret") or "")
        if not _safe_compare(provided, api_secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)

    # ---------- Rate limit ----------
    if not _check_rate_limit(telegram_user_id, mode):
        return JSONResponse(
            {"error": "rate limit exceeded, try again later", "code": "RATE_LIMIT"},
            status_code=429,
        )

    # ---------- Free-tier gate ----------
    if mode == "free":
        if not ymid or not isinstance(ymid, str) or len(ymid) > 128:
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
        # Expiry check
        if allowed.get("expires", 0) < time.time():
            try:
                del rewarded_ymids[ymid]
            except KeyError:
                pass
            return JSONResponse(
                {"error": "Ad reward expired. Please watch again.", "code": "AD_EXPIRED"},
                status_code=403,
            )
        # Bind to telegram user when both sides have an id
        stored_uid = allowed.get("telegram_user_id")
        if telegram_user_id is not None and stored_uid is not None:
            try:
                if int(telegram_user_id) != int(stored_uid):
                    return JSONResponse({"error": "ymid does not match this user"}, status_code=403)
            except (TypeError, ValueError):
                return JSONResponse({"error": "ymid does not match this user"}, status_code=403)

        # Consume the reward so it can't be reused
        try:
            del rewarded_ymids[ymid]
        except KeyError:
            pass

    # Record limited job info (never store full prompt or secrets)
    jobs[job_id] = {
        "status": "queued",
        "mode": mode,
        "prompt_preview": prompt[:80],
        "created_at": time.time(),
        "telegram_user_id": telegram_user_id,
    }

    pending = stats.get("pending", 0)
    stats["pending"] = pending + 1

    try:
        steps = item.get("steps")
        if steps is None:
            steps = FREE_STEPS if mode == "free" else PAID_STEPS

        width = int(item.get("width", 1024))
        height = int(item.get("height", 1024))
        seed = item.get("seed")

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
            "modal_call_id": getattr(call, "object_id", None),
        }

        png_bytes = call.get()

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
        # Never return raw exception strings to the client
        print(f"Generation failed job={job_id}: {e}")
        jobs[job_id] = {
            **jobs.get(job_id, {}),
            "status": "failed",
            "finished_at": time.time(),
        }
        return JSONResponse(
            {"error": "generation failed", "job_id": job_id},
            status_code=500,
        )

    finally:
        try:
            current = stats.get("pending", 1)
            stats["pending"] = max(0, current - 1)
        except Exception:
            pass


@app.function(
    image=cuda_image,
    secrets=[
        modal.Secret.from_name("monetag", required=False),
    ],
)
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
    Deduplicates on ymid. Uses constant-time secret comparison.
    """
    from fastapi.responses import PlainTextResponse

    expected = os.environ.get("MONETAG_POSTBACK_SECRET") or MONETAG_POSTBACK_SECRET
    if not expected:
        # Misconfigured – refuse everything rather than accept open postbacks
        print("MONETAG_POSTBACK_SECRET is not set")
        return PlainTextResponse("misconfigured", status_code=503)

    if not _safe_compare(secret, expected):
        return PlainTextResponse("forbidden", status_code=403)

    if not ymid or len(ymid) > 128:
        return PlainTextResponse("missing ymid", status_code=400)

    # Only reward on valued events
    if reward_event_type != "valued":
        return PlainTextResponse("ignored (non_valued)", status_code=200)

    # Deduplicate
    if ymid in rewarded_ymids:
        return PlainTextResponse("already processed", status_code=200)

    # Grant the free generation token
    rewarded_ymids[ymid] = {
        "telegram_user_id": int(telegram_id) if telegram_id.isdigit() else None,
        "request_var": request_var[:64] if request_var else None,
        "estimated_price": estimated_price[:32] if estimated_price else None,
        "granted_at": time.time(),
        "expires": time.time() + REWARD_TTL_SEC,
    }

    print(f"✅ Monetag reward granted for ymid={ymid} user={telegram_id}")
    return PlainTextResponse("ok", status_code=200)


@app.function(image=cuda_image)
@modal.fastapi_endpoint(method="GET")
def status(job_id: str = ""):
    """Simple job status lookup – returns only safe fields."""
    if not job_id or len(job_id) > 64:
        return {"error": "job_id required"}
    data = jobs.get(job_id)
    if not data:
        return {"error": "job not found"}
    # Strip anything sensitive
    return {
        "job_id": job_id,
        "status": data.get("status"),
        "mode": data.get("mode"),
        "steps": data.get("steps"),
        "created_at": data.get("created_at"),
        "finished_at": data.get("finished_at"),
    }


@app.function(image=cuda_image)
@modal.fastapi_endpoint(method="GET")
def health():
    """Health + basic stats (no secrets)."""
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
        steps=8,
        width=768,
        height=768,
    )
    out = Path("test_output.png")
    out.write_bytes(png)
    print(f"Saved {out} ({len(png)} bytes)")
