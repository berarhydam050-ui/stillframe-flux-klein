"""Configuration for Stillframe FLUX Klein Modal app."""

import os
from typing import Literal

# Modal app name – change this if you already have an old "sdxl-turbo" app
APP_NAME = os.getenv("APP_NAME", "stillframe-flux-klein")

# Hugging Face model IDs (gated – require HF_TOKEN secret)
MODEL_DISTILLED = "black-forest-labs/flux-3-image-klein"      # fast, ~4-16 steps recommended
MODEL_BASE = "black-forest-labs/flux-3-image-klein-base"     # full quality, 50 steps

# Default steps
FREE_STEPS = 4
PAID_STEPS = 50

# Guidance (CFG) – only meaningful on base model
FREE_GUIDANCE = 1.0          # distilled usually ignores / no CFG
PAID_GUIDANCE = 3.5

# GPU preference
GPU = "H100"                 # or "A100", "L40S", "H200" depending on your Modal plan

# Monetag postback secret – MUST be set via Modal secret, never leave empty in production
MONETAG_POSTBACK_SECRET = os.getenv("MONETAG_POSTBACK_SECRET", "")

# Optional shared secret that the Mini App must send for paid generations.
# Set via Modal secret: modal secret create stillframe-api STILLFRAME_API_SECRET=...
STILLFRAME_API_SECRET = os.getenv("STILLFRAME_API_SECRET", "")

# Volume for model cache + generated images (optional)
VOLUME_NAME = "stillframe-flux-cache"

# Safety limits
MAX_PROMPT_CHARS = 1200
MAX_WIDTH = 1536
MAX_HEIGHT = 1536
MIN_SIZE = 512
RATE_LIMIT_WINDOW_SEC = 60
RATE_LIMIT_MAX_FREE = 3          # free gens per user per window
RATE_LIMIT_MAX_PAID = 8          # paid gens per user per window
REWARD_TTL_SEC = 600             # 10 minutes

Mode = Literal["free", "paid"]
