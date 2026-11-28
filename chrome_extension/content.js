// OPERO busy mode, inside the user's WhatsApp Web tab.
// Asks the local OPERO bridge whether busy mode is on. While it is, a call screen with a
// Decline button is declined. The bridge sends the busy message after the call ends.
// Every line this script writes starts with [OPERO] so it is easy to find in the console.
(() => {
  const BUSY_URL = "http://127.0.0.1:8099/busy";
  // WhatsApp labels the button "Decline Decline" (text plus a hidden label), so match the word anywhere.
  const DECLINE = /(decline|reject|rechazar|recusar|ablehnen)/i;
  const ACCEPT = /accept/i;
  let busy = false;
  let lastState = "";
  
  console.log("[OPERO] call watcher started (version 1.2, Decline and Accept buttons)");

  async function refreshBusy() {
    try {
      const r = await fetch(BUSY_URL, { cache: "no-store" });
      const j = await r.json();
      busy = !!(j.busy && j.busy.enabled);
      const state = busy ? "busy mode ON" : "busy mode off";
      if (state !== lastState) {
        console.log(`[OPERO] ${state}`);
        lastState = state;
      }
    } catch (e) {
      busy = false;
      if (lastState !== "unreachable") {
        console.log("[OPERO] cannot reach the bridge at 127.0.0.1:8099:", e && e.message);
        lastState = "unreachable";
      }
    }
  }

  function labelOf(el) {
    return [el.getAttribute("aria-label"), el.getAttribute("title"), el.innerText]
      .filter(Boolean).join(" ").trim();
  }

  // The incoming-call banner has a Decline button and an Accept button next to each other.
  // The chat list can show "Ringing" too, so the text is not used; the two buttons are.
  function scan() {
    if (!busy || !document.body) return;
    const buttons = Array.from(document.querySelectorAll('button, [role="button"]'));
    const decline = buttons.find((el) => DECLINE.test(labelOf(el)));
    const accept = buttons.find((el) => ACCEPT.test(labelOf(el)));
    if (decline && accept) {
      decline.click();
      console.log("[OPERO] Declined an incoming WhatsApp call.");
    }
  }

  refreshBusy();
  setInterval(refreshBusy, 3000);
  setInterval(scan, 700);
})();
