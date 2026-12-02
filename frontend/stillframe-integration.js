/**
 * Stillframe Mini App – Frontend integration for Free (ad-gated) + Paid tiers
 *
 * Assumptions:
 * - You already have Monetag SDK loaded (show_XXXX function)
 * - Telegram WebApp is available
 * - Your Modal endpoints are known
 */

const MODAL_BASE = "https://YOUR_WORKSPACE--stillframe-flux-klein"; // ← change after deploy
const GENERATE_URL = `${MODAL_BASE}-generate.modal.run`;
const HEALTH_URL   = `${MODAL_BASE}-health.modal.run`;

// Your Monetag show function name, e.g. show_1234567
const MONETAG_SHOW = window.show_XXXX; // ← replace with real function

/**
 * Generate a unique ymid for this ad attempt
 */
function makeYmid(telegramUserId) {
  return `${telegramUserId}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

/**
 * Call Monetag rewarded ad and wait for both frontend callback + server postback.
 * Returns the ymid that was granted.
 */
async function watchRewardedAd(telegramUserId) {
  const ymid = makeYmid(telegramUserId);

  return new Promise((resolve, reject) => {
    // Optional: preload
    // MONETAG_SHOW({ type: "preload", ymid });

    MONETAG_SHOW({
      type: "end",                 // or omit for default rewarded
      ymid: ymid,
      requestVar: "free_gen",
    })
      .then((result) => {
        // Frontend callback – good signal but not enough alone
        console.log("Monetag frontend callback", result);
        // We still rely on the server-side postback for security.
        // Poll a tiny "is ymid ready?" endpoint or just proceed after short delay
        // and let the generate endpoint reject if postback hasn't arrived yet.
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
  steps = null,           // let backend choose defaults
}) {
  const tg = window.Telegram?.WebApp;
  const telegramUserId = tg?.initDataUnsafe?.user?.id;

  let ymid = null;

  if (mode === "free") {
    if (!telegramUserId) {
      throw new Error("Telegram user not available");
    }
    // 1. Force user to watch ad
    ymid = await watchRewardedAd(telegramUserId);

    // Small buffer so postback can arrive (usually < 1-2s)
    await new Promise((r) => setTimeout(r, 1500));
  }

  const body = {
    prompt,
    mode,
    width,
    height,
    seed,
    steps,
    telegram_user_id: telegramUserId,
    ymid,                     // only needed for free
  };

  const res = await fetch(GENERATE_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  const data = await res.json();

  if (!res.ok) {
    if (data.code === "AD_REQUIRED") {
      throw new Error("Please finish watching the ad first.");
    }
    throw new Error(data.error || "Generation failed");
  }

  // data.image_base64 is ready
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
    const prompt = promptEl.value.trim();
    if (!prompt) {
      statusEl.textContent = "Please enter a prompt";
      return;
    }

    freeBtn.disabled = true;
    paidBtn.disabled = true;
    statusEl.textContent = mode === "free"
      ? "Watch the ad to unlock free generation…"
      : "Generating high quality (50 steps)…";

    try {
      const data = await generateImage({ prompt, mode });

      // Show image
      resultEl.src = `data:image/png;base64,${data.image_base64}`;
      resultEl.style.display = "block";
      statusEl.textContent = `Done! (${data.mode} · ${data.steps} steps)`;
    } catch (err) {
      statusEl.textContent = err.message || "Something went wrong";
      console.error(err);
    } finally {
      freeBtn.disabled = false;
      paidBtn.disabled = false;
    }
  }

  freeBtn?.addEventListener("click", () => handle("free"));
  paidBtn?.addEventListener("click", () => handle("paid"));
}

// Auto-wire when DOM ready
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", wireStillframeUI);
} else {
  wireStillframeUI();
}

// Export for manual use
window.StillframeGenerate = generateImage;
