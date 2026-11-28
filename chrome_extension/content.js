// OPERO busy mode, inside the user's WhatsApp Web tab.
// Asks the local OPERO bridge whether busy mode is on. While it is, a call screen with a
// Decline button is declined. The bridge sends the busy message after the call ends.
(() => {
  const BUSY_URL = "http://127.0.0.1:8099/busy";
  const DECLINE = /^(decline|reject|rechazar|recusar|ablehnen)$/i;
  const INCOMING = /incoming (voice |video )?call|calling you|ringing|is calling/i;
  let busy = false;

  async function refreshBusy() {
    try {
      const r = await fetch(BUSY_URL, { cache: "no-store" });
      const j = await r.json();
      busy = !!(j.busy && j.busy.enabled);
    } catch (e) {
      busy = false;   // bridge not running: do nothing
    }
  }

  function labelOf(el) {
    return [el.getAttribute("aria-label"), el.getAttribute("title"), el.innerText]
      .filter(Boolean).join(" ").trim();
  }

  function scan() {
    if (!busy || !document.body) return;
    if (!INCOMING.test(document.body.innerText || "")) return;
    const buttons = Array.from(document.querySelectorAll('button, [role="button"]'));
    const decline = buttons.find((el) => DECLINE.test(labelOf(el)));
    if (decline) {
      decline.click();
      console.log("[OPERO] Declined an incoming WhatsApp call.");
    }
  }

  refreshBusy();
  setInterval(refreshBusy, 3000);
  setInterval(scan, 700);
})();
