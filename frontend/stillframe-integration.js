/**
 * Stillframe Mini App – Free 4-step image after Monetag Rewarded Popup.
 *
 * Dashboard function (RhydamBeraBot):
 *   show_12397152('pop')
 *
 * Docs form (needed so the postback carries ymid):
 *   show_12397152({ type: 'pop', ymid, requestVar: 'free_gen' })
 *
 * The .then() only means the ad UI closed. The real unlock is the server
 * postback with reward_event_type=valued. Do not grant the image in .then().
 */

const MODAL_BASE = "https://YOUR_WORKSPACE--stillframe-flux-klein"; // ← change after deploy
const GENERATE_URL = `${MODAL_BASE}-generate.modal.run`;

// Optional paid-mode secret. Leave empty while you only ship the free ad path.
const STILLFRAME_API_SECRET = "";

function monetagShow() {
  return window.show_12397152;
}

function makeYmid(telegramUserId) {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${telegramUserId}_${Date.now()}_${rand}`;
}

/**
 * Open Rewarded Popup. Resolves with the ymid the backend will wait for.
 */
function watchRewardedAd(telegramUserId) {
  const ymid = makeYmid(telegramUserId);
  const show = monetagShow();

  if (typeof show !== "function") {
    return Promise.reject(new Error("Monetag SDK not loaded. Paste the SDK script in <head>."));
  }

  return show({
    type: "pop",
    ymid: ymid,
    requestVar: "free_gen",
  }).then(() => ymid);
}

/**
 * Free path: ad first, then 4-step generate.
 * Paid path: no ad (still rate-limited on the server).
 */
async function generateImage({
  prompt,
  mode = "free",
  width = 1024,
  height = 1024,
  seed = null,
  steps = null,
}) {
  const tg = window.Telegram?.WebApp;
  const telegramUserId = tg?.initDataUnsafe?.user?.id;

  prompt = String(prompt || "").trim().slice(0, 1200);
  if (!prompt) throw new Error("Please enter a prompt");

  let ymid = null;

  if (mode === "free") {
    if (!telegramUserId) throw new Error("Open this inside Telegram");
    ymid = await watchRewardedAd(telegramUserId);
    // Postback usually arrives in 1–2s. Backend rejects if it has not.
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
    if (data.code === "AD_REQUIRED") throw new Error("Please finish the ad first.");
    if (data.code === "AD_EXPIRED") throw new Error("Ad reward expired. Watch again.");
    if (data.code === "RATE_LIMIT") throw new Error("Too many requests. Wait a minute.");
    throw new Error(data.error || "Generation failed");
  }

  return data;
}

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
        ? "Watch the ad to unlock a free image…"
        : "Generating…";
    }

    try {
      const data = await generateImage({ prompt, mode });
      if (resultEl && data.image_base64) {
        resultEl.src = `data:image/png;base64,${data.image_base64}`;
        resultEl.style.display = "block";
      }
      if (statusEl) statusEl.textContent = `Done (${data.steps} steps)`;
    } catch (err) {
      if (statusEl) statusEl.textContent = err.message || "Something went wrong";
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
