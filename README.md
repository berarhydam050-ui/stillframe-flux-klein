# Stillframe – FLUX 3 Image Klein on Modal (Free + Paid Tiers)

Two-tier image generation for Telegram Mini App (Stillframe):

| Tier | Model | Steps | Access |
|------|-------|-------|--------|
| **Free** | `flux-3-image-klein` (distilled) | 4–8 | Must watch Monetag rewarded ad first |
| **Paid** | `flux-3-image-klein-base` | 50 | Credits / Telegram Stars |

Both modes live in the **same Modal app**. Users choose the quality/model in the Mini App UI.

## Features

- Single Modal app, two quality levels
- Strict ad-gating for free tier via Monetag Postbacks (`ymid` + `reward_event_type=valued`)
- Reference images, aspect ratios, styles supported on paid tier
- Clean stats + pending job tracking
- Ready for GitHub + `modal deploy`

## Quick Start

### 1. Prerequisites

```bash
pip install modal
modal setup          # login to your Modal account
```

Create a Hugging Face secret (the models are gated):

```bash
modal secret create huggingface HF_TOKEN=hf_xxxxxxxx
```

### 2. Configure

Edit `src/config.py` or set environment variables / Modal secrets:

- `MONETAG_POSTBACK_SECRET` – secret you put in Monetag postback URL
- `APP_NAME` – change if you want (default: `stillframe-flux-klein`)

### 3. Deploy

```bash
cd stillframe-flux-klein
modal deploy src/app.py
```

After deploy you get URLs like:

- Generation endpoint: `https://YOUR_WORKSPACE--stillframe-flux-klein-generate.modal.run`
- Monetag Postback:   `https://YOUR_WORKSPACE--stillframe-flux-klein-monetag-postback.modal.run`

### 4. Monetag Setup

In Monetag dashboard → your zone → Postback URL:

```
https://YOUR_WORKSPACE--stillframe-flux-klein-monetag-postback.modal.run?secret=YOUR_SECRET&ymid={ymid}&reward_event_type={reward_event_type}&event_type={event_type}&telegram_id={telegram_id}&request_var={request_var}&estimated_price={estimated_price}
```

Use **Rewarded Interstitial** or **Rewarded Popup**.

### 5. Frontend (Mini App)

See `frontend/stillframe-integration.js` for the exact calls.

---

## API Overview

### Generate (POST)

```json
{
  "prompt": "a cinematic portrait of a fox in snow",
  "mode": "free",          // "free" | "paid"
  "steps": 4,              // optional override
  "width": 1024,
  "height": 1024,
  "seed": 42,
  "telegram_user_id": 123456789,
  "ymid": "user123_ad_abc", // required for free
  "reference_images": []    // paid only
}
```

### Response

```json
{
  "job_id": "uuid",
  "status": "queued" | "running" | "completed" | "failed",
  "image_url": "...",      // when completed
  "mode": "free",
  "steps": 4
}
```

---

## Cost Notes

- Free (4-step distilled) is very cheap → good for ad-gated volume.
- Paid (50-step base) is higher quality and higher cost → protect with Stars/credits.

## File Structure

```
stillframe-flux-klein/
├── README.md
├── src/
│   ├── app.py              # Main Modal app
│   ├── config.py
│   └── models.py           # Pipeline loading helpers
├── frontend/
│   └── stillframe-integration.js
└── .gitignore
```

---

Made for RhydamBeraBot / Stillframe Mini App.
