/**
 * Stillframe Mini App – Frontend integration for Free (ad-gated) + Paid tiers
 *
 * Assumptions:
 * - You already have Monetag SDK loaded (show_XXXX function)
 * - Telegram WebApp is available
 * - Your Modal endpoints are known
 *
 * Security:
 * - Never put long-lived secrets that should stay server-side into this file
 *   if the Mini App is publicly inspectable. Prefer a small proxy that holds
 *   STILLFRAME_API_SECRET when you protect paid mode.
 */

const MODAL_BASE = "https://YOUR_WORKSPACE--stillframe-flux-klein"; // ← change after deploy
const GENERATE_URL = `${MODAL_BASE}-generate.modal.run`;
const HEALTH_URL   = `${MODAL_BASE}-health.modal.run`;

// Your Monetag show function name, e.g. show_1234567
const MONETAG_SHOW = window.show_XXXX; // ← replace with real function

// Optional: only if you set STILLFRAME_API_SECRET on Modal.
// Prefer a backend proxy instead of hard-coding this value.
const STILLFRAME_API_SECRET = ""; // leave empty until you decide how to protect paid gens

/**
 * Generate a unique ymid for this ad attempt
 */
function makeYmid(telegramUserId) {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${telegramUserId}_${Date.now()}_${rand}`;
}

/**
 * Call Monetag rewarded ad and wait for frontend callback.
 * Server-side postback is the real source of truth for free generations.
 */
async function watchRewardedAd(telegramUserId) {
  const ymid = makeYmid(telegramUserId);

  return new Promise((resolve, reject) => {
    if (typeof MONETAG_SHOW !== "function") {
      reject(new Error("Monetag SDK not loaded"));
      return;
    }

    MONETAG_SHOW({
      type: "end",
      ymid: ymid,
      requestVar: "free_gen",
    })
      .then((result) => {
        console.log("Monetag frontend callback", result);
        resolve(ymid);
      })
      .catch((err) => {
        console.error("Ad failed / closed", err);
        reject(err);
      });
  });
}

/**
 * Main generate function used by the UI buttons
 */
async function generateImage({
  prompt,
  mode = "paid",          // "free" | "paid"
  width = 1024,
  height = 1024,
  seed = null,
  steps = null,
}) {
  const tg = window.Telegram?.WebApp;
  const telegramUserId = tg?.initDataUnsafe?.user?.id;

  // Basic client-side sanitization (server still enforces limits)
  prompt = String(prompt || "").trim().slice(0, 1200);
  if (!prompt) {
    throw new Error("Please enter a prompt");
  }

  let ymid = null;

  if (mode === "free") {
    if (!telegramUserId) {
      throw new Error("Telegram user not available");
    }
    ymid = await watchRewardedAd(telegramUserId);
    // Small buffer so postback can arrive
    await new Promise((r) => setTimeout(r, 1800));
  }

  const body = {
    prompt,
    mode,
    width,
    height,
    seed,
    steps,
    telegram_user_id: telegramUserId,
    ymid,
  };

  // Only attach if you configured the secret and accept the trade-off
  if (mode === "paid" && STILLFRAME_API_SECRET) {
    body.api_secret = STILLFRAME_API_SECRET;
  }

  const res = await fetch(GENERATE_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  let data;
  try {
    data = await res.json();
  } catch {
    throw new Error("Invalid response from server");
  }

  if (!res.ok) {
    if (data.code === "AD_REQUIRED") {
      throw new Error("Please finish watching the ad first.");
    }
    if (data.code === "AD_EXPIRED") {
      throw new Error("Ad reward expired. Please watch again.");
    }
    if (data.code === "RATE_LIMIT") {
      throw new Error("Too many requests. Please wait a minute.");
    }
    throw new Error(data.error || "Generation failed");
  }

  return data;
}

/**
 * Example UI wiring for Stillframe
 */
function wireStillframeUI() {
  const freeBtn = document.getElementById("btn-generate-free");
  const paidBtn = document.getElementById("btn-generate-paid");
  const promptEl = document.getElementById("prompt");
  const resultEl = document.getElementById("result-image");
  const statusEl = document.getElementById("status");

  async function handle(mode) {
    const prompt = (promptEl?.value || "").trim();
    if (!prompt) {
      if (statusEl) statusEl.textContent = "Please enter a prompt";
      return;
    }

    if (freeBtn) freeBtn.disabled = true;
    if (paidBtn) paidBtn.disabled = true;
    if (statusEl) {
      statusEl.textContent = mode === "free"
        ? "Watch the ad to unlock free generation…"
        : "Generating high quality (50 steps)…";
    }

    try {
      const data = await generateImage({ prompt, mode });

      if (resultEl && data.image_base64) {
        // Use data URL; never inject raw HTML
        resultEl.src = `data:image/png;base64,${data.image_base64}`;
        resultEl.style.display = "block";
      }
      if (statusEl) {
        statusEl.textContent = `Done! (${data.mode} · ${data.steps} steps)`;
      }
    } catch (err) {
      if (statusEl) statusEl.textContent = err.message || "Something went wrong";
      console.error(err);
    } finally {
      if (freeBtn) freeBtn.disabled = false;
      if (paidBtn) paidBtn.disabled = false;
    }
  }

  freeBtn?.addEventListener("click", () => handle("free"));
  paidBtn?.addEventListener("click", () => handle("paid"));
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", wireStillframeUI);
} else {
  wireStillframeUI();
}

window.StillframeGenerate = generateImage;
