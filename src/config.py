"""Configuration for Stillframe FLUX Klein Modal app."""

import os
from typing import Literal

# Modal app name – change this if you already have an old "sdxl-turbo" app
APP_NAME = os.getenv("APP_NAME", "stillframe-flux-klein")

# Hugging Face model IDs
MODEL_DISTILLED = "black-forest-labs/flux-3-image-klein"      # fast, ~16 steps recommended
MODEL_BASE = "black-forest-labs/flux-3-image-klein-base"     # full quality, 50 steps

# Default steps
FREE_STEPS = 4
PAID_STEPS = 50

# Guidance (CFG) – only meaningful on base model
FREE_GUIDANCE = 1.0          # distilled usually ignores / no CFG
PAID_GUIDANCE = 3.5

# GPU preference
GPU = "H100"                 # or "A100", "L40S", "H200" depending on your Modal plan

# Monetag
MONETAG_POSTBACK_SECRET = os.getenv("MONETAG_POSTBACK_SECRET", "change-me-to-a-strong-secret")

# Volume for model cache + generated images (optional)
VOLUME_NAME = "stillframe-flux-cache"

Mode = Literal["free", "paid"]
