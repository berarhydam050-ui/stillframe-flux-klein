# Stillframe – FLUX 3 Image Klein on Modal (Free + Paid Tiers)

Two-tier image generation for Telegram Mini App (Stillframe):

| Tier | Model | Steps | Access |
|------|-------|-------|--------|
| **Free** | `flux-3-image-klein` (distilled) | 4 | Must watch Monetag rewarded ad first |
| **Paid** | `flux-3-image-klein-base` | 50 | Protected by optional API secret + rate limit |

Both modes live in the **same Modal app**.

## Security highlights (already in code)

- Monetag postback uses **constant-time** secret comparison
- Free tier requires a real Monetag `valued` postback + one-time `ymid` (expires in 10 min)
- Per-user **rate limits** (free 3 / paid 8 per minute)
- Prompt length + image size clamps
- Job status endpoint returns only safe fields
- Error responses are generic (no stack traces / internal paths)
- `MONETAG_POSTBACK_SECRET` has **no usable default** – postbacks are rejected until you set it
- Optional `STILLFRAME_API_SECRET` for paid generation

## Quick Start

### 1. Prerequisites

```bash
pip install modal
modal setup
```

Create Hugging Face secret (models are gated):

```bash
modal secret create huggingface HF_TOKEN=hf_xxxxxxxx
```

### 2. Required secrets (do not skip)

```bash
# Strong random string – put the same value in Monetag postback URL
modal secret create monetag MONETAG_POSTBACK_SECRET=$(openssl rand -hex 32)

# Optional but recommended – protects paid generations from open abuse
modal secret create stillframe-api STILLFRAME_API_SECRET=$(openssl rand -hex 24)
```

### 3. Deploy

```bash
cd stillframe-flux-klein
modal deploy src/app.py
```

You will get URLs like:

- `https://YOUR_WORKSPACE--stillframe-flux-klein-generate.modal.run`
- `https://YOUR_WORKSPACE--stillframe-flux-klein-monetag-postback.modal.run`
- `https://YOUR_WORKSPACE--stillframe-flux-klein-health.modal.run`

### 4. Monetag Postback

In Monetag → Zone → Postback URL:

```
https://YOUR_WORKSPACE--stillframe-flux-klein-monetag-postback.modal.run?secret=YOUR_SECRET&ymid={ymid}&reward_event_type={reward_event_type}&event_type={event_type}&telegram_id={telegram_id}&request_var={request_var}&estimated_price={estimated_price}
```

Use **Rewarded Interstitial** or **Rewarded Popup**. Only `reward_event_type=valued` grants a free generation.

### 5. Frontend

Edit `frontend/stillframe-integration.js`:

1. Set `MODAL_BASE` to your real workspace URL
2. Set `MONETAG_SHOW` to your real Monetag function
3. If you created `STILLFRAME_API_SECRET`, either:
   - Put a short-lived proxy in front of `/generate` that adds the secret, **or**
   - Temporarily set `STILLFRAME_API_SECRET` in the JS (visible to users – only acceptable while testing)

Then wire Free / Paid buttons as shown in the file.

## API

### POST generate

```json
{
  "prompt": "a cinematic portrait of a fox in snow",
  "mode": "free",
  "width": 1024,
  "height": 1024,
  "telegram_user_id": 123456789,
  "ymid": "user123_ad_abc"
}
```

Paid mode additionally expects `api_secret` when `STILLFRAME_API_SECRET` is configured.

### GET monetag_postback

Query params from Monetag. Requires correct `secret`.

### GET status?job_id=...

Returns only: status, mode, steps, timestamps.

### GET health

App name, pending count, model names, default steps.

## File structure

```
stillframe-flux-klein/
├── README.md
├── src/
│   ├── app.py
│   ├── config.py
│   └── __init__.py
├── frontend/
│   └── stillframe-integration.js
└── .gitignore
```

## Cost notes

- Free (4-step distilled) is cheap → good for ad-gated volume.
- Paid (50-step base on H100) is expensive → keep rate limits + API secret on.

Made for RhydamBeraBot / Stillframe Mini App.
