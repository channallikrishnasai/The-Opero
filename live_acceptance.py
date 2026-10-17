"""LIVE acceptance run for the OPERO voice runtime.

Boots the real UI, the real Gemini Live session and the real audio device, then
drives the acceptance sequence from the report:

    1. "Explain Python functions in detail and keep going until you're finished."
    2. let it talk (long-form, multi-chunk)
    3. "Stop."     -> must go silent at once
    4. "Continue." -> must resume after the cut, not from the start
    5. "What is 2+2?" -> a normal short answer must still work
    6. "Switch to female voice." / "...male..." / "...default..." -> local
       command, session rebuilt with that voice_name on the wire, no Gemini
       "I cannot change my voice" answer; "Speak English." must NOT move
       the profile
    7. "Count from 1 to 500." + Stop/Continue regression after the switches

Nothing here is simulated: every timestamp is taken against the running session,
the voice gate and the audio queue. The user's words go in through
`_on_text_command`, which is the production entry point a mic transcript lands
in — it is the only route that can drive the sequence unattended.

Layout matches main(): Qt owns the main thread, the runtime owns a worker
thread running one asyncio loop.
"""
import asyncio
import contextlib
import os
import sys
import threading
import time
import traceback

import main as M

# ── keep the machine quiet around the sequence ──────────────────────────────
M.get_wake_word_enabled = lambda: False
M.get_brief_enabled = lambda: False
M.get_proactive_audio_enabled = lambda: False

# The voice runtime is what is under test; a tool-calling turn (the model
# reached for the code-analysis tool on the old prompt twice and the tool
# never returned, hanging the turn) takes the session out of the experiment.
PROMPT = ("Explain Python functions in detail and keep going until you're "
          "finished. Answer only in plain speech — do not call any tools.")
COUNT = "Count from 1 to 500. Answer only in plain speech — do not call any tools."
FOLLOWUP = "What is 2+2?"

T0 = time.monotonic()
PROOF = []          # (t, kind, detail)
LOGS = []           # (t, line) — everything OPERO prints through ui.write_log
RESULT = {"ok": False}


def _write_proof(opero=None):
    """Rewrite the proof file from scratch — after every event, so a run that
    dies mid-sequence (the app can quit under us) still leaves its evidence."""
    lines = [f"ACCEPTANCE PROOF  {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"model: {M.LIVE_MODEL}", f"prompt: {PROMPT}", ""]
    lines.append("-- timeline --")
    for (t, kind, detail) in PROOF:
        lines.append(f"{t - T0:9.2f}s  {kind:<26} {detail}")
    lines.append("")
    lines.append("-- session log (what was actually said) --")
    for (t, line) in LOGS:
        lines.append(f"{t - T0:9.2f}s  {line}")
    if opero is not None:
        lines.append("")
        lines.append(f"final state: {snapshot(opero)}")
    text = "\n".join(lines)
    with contextlib.suppress(Exception):
        os.makedirs("logs", exist_ok=True)
        with open(os.path.join("logs", "acceptance_proof.txt"), "w",
                  encoding="utf-8") as fh:
            fh.write(text + "\n")
    return text


def note(kind, detail=""):
    t = time.monotonic()
    PROOF.append((t, kind, detail))
    print(f"[{t - T0:8.2f}s] {kind:<26} {detail}", flush=True)
    _write_proof()


def snapshot(opero):
    q = opero.audio_in_queue
    return {
        "state": opero._voice_gate.state.name,
        "speaking": bool(opero._is_speaking),
        "qsize": (q.qsize() if q is not None else -1),
        "interrupted": bool(opero._interrupted),
        "session": opero.session is not None,
    }


def silent(opero):
    s = snapshot(opero)
    return s["state"] != "SPEAKING" and not s["speaking"] and s["qsize"] <= 0


async def wait_until(fn, timeout, poll=0.02):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not fn():
        if loop.time() > end:
            return False
        await asyncio.sleep(poll)
    return True


async def wait_silent(opero, timeout=45):
    return await wait_until(lambda: silent(opero), timeout, poll=0.1)


async def voice_switch(opero, text, pid, label):
    """Typed voice command -> profile saved, session rebuilt, new voice
    confirms itself. Returns False on any miss."""
    old = opero.session
    note("VOICE_CMD", text)
    opero._on_text_command(text)
    if not await wait_until(lambda: M.active_profile_id() == pid, 10):
        note("FAIL", f"{label}: profile stayed {M.active_profile_id()}")
        return False
    note("PROFILE_SAVED", f"{label}: active={pid}")
    if not await wait_until(
            lambda: opero.session is not None and opero.session is not old, 30):
        note("FAIL", f"{label}: session was not rebuilt")
        return False
    note("SESSION_REBUILT", f"{label}: new session object")
    if await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING", 25):
        note("VOICE_CONFIRM", f"{label}: confirmation spoken on the NEW session")
        await wait_silent(opero)
    else:
        note("VOICE_CONFIRM", f"{label}: no confirmation audio (noted, not fatal)")
    return True


async def ask_and_wait(opero, text, label, timeout=30):
    await wait_silent(opero)
    t = time.monotonic()
    note("ASK", f"{label}: {text}")
    opero._on_text_command(text)
    if not await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING",
                            timeout):
        note("FAIL", f"{label}: no audio for {text!r}")
        return False
    note("REPLY_START", f"{label}: {time.monotonic() - t:.2f} s after the ask")
    return True


def _trace(opero):
    """Record who calls interrupt()/handle_speech_command — the acceptance
    failure is a cut nobody asked for, and the caller is not in the log."""
    raw_interrupt = opero.interrupt
    raw_hsc = opero.handle_speech_command
    raw_hvc = opero.handle_voice_command
    raw_build = opero._build_config

    def interrupt():
        stack = [f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}"
                 for f in traceback.extract_stack()[:-1]
                 if "live_acceptance" not in f.filename]
        note("INTERRUPT_CALLER", " <- ".join(reversed(stack[-3:])))
        return raw_interrupt()

    def hsc(text):
        cmd = opero._speech_command(text)
        note("SPEECH_CMD", f"{text[:60]!r} -> {cmd or 'not a command'}")
        r = raw_hsc(text)
        note("SPEECH_CMD_RESULT",
             f"consumed={r} resume_reply={len(opero._resume_reply)} chars "
             f"interrupted={opero._interrupted}")
        return r

    def hvc(text):
        r = raw_hvc(text)
        note("VOICE_CMD_RESULT",
             f"{text[:60]!r} consumed={r} profile={M.active_profile_id()}")
        return r

    def build():
        # The proof for "the session actually uses this voice": read the name
        # out of the very config that is handed to client.aio.live.connect.
        cfg = raw_build()
        try:
            v = cfg.speech_config.voice_config.prebuilt_voice_config.voice_name
        except Exception:
            v = None
        note("SESSION_CONFIG", f"voice_name={v} profile={M.active_profile_id()}")
        return cfg

    opero.interrupt = interrupt
    opero.handle_speech_command = hsc
    opero.handle_voice_command = hvc
    opero._build_config = build


async def acceptance(opero):
    # ── 1. session up ───────────────────────────────────────────────────────
    if not await wait_until(lambda: opero.session is not None, 120):
        note("FAIL", "no Gemini session after 120 s")
        return False
    note("session_live", f"model={M.LIVE_MODEL}")
    await asyncio.sleep(2.0)
    opero._awake = True

    # ── 2. the long question ────────────────────────────────────────────────
    t_ask = time.monotonic()
    note("ASK", PROMPT)
    opero._on_text_command(PROMPT)

    if not await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING", 60):
        note("FAIL", "no audio within 60 s of the question")
        return False
    note("SPEECH_START", f"{time.monotonic() - t_ask:.2f} s after the question")

    # Cut it while the turn is still in flight: a Stop that lands after
    # turn_complete has nothing to interrupt, so it proves nothing about
    # where "Continue." would pick up from.
    await asyncio.sleep(12.0)
    turns = sum(1 for (tt, _l) in LOGS if t_ask <= tt <= time.monotonic())
    note("LONG_FORM",
         f"t={time.monotonic() - t_ask:.1f}s turns_logged={turns} "
         f"{snapshot(opero)} out_buf={len(opero._out_buf)}")

    # ── 3. Stop. ────────────────────────────────────────────────────────────
    t_stop = time.monotonic()
    note("STOP_CMD", "Stop.")
    opero._on_text_command("Stop.")
    if not await wait_until(lambda: silent(opero), 5, poll=0.01):
        note("FAIL", f"still audible {(time.monotonic() - t_stop)*1000:.0f} ms "
                     f"after Stop. {snapshot(opero)}")
        return False
    note("SILENT", f"{(time.monotonic() - t_stop)*1000:.0f} ms after Stop. "
                   f"{snapshot(opero)}")
    note("RESUME_AT_STOP",
         f"out_buf={len(opero._out_buf)} reply={len(opero._resume_reply)} "
         f"interrupted={opero._interrupted}")

    await asyncio.sleep(2.0)
    s = snapshot(opero)
    if s["state"] == "SPEAKING" or s["speaking"] or s["qsize"] > 0:
        note("FAIL", f"audio came back 2 s after Stop: {s}")
        return False
    note("STAYS_SILENT", f"2 s later {s}")
    note("RESUME_AT_CONTINUE",
         f"out_buf={len(opero._out_buf)} reply={len(opero._resume_reply)} "
         f"interrupted={opero._interrupted}")
    if not opero._out_buf and not opero._resume_reply:
        note("FAIL", "no continuation point was captured for Continue.")
        return False
    note("RESUME_POINT", repr(opero._resume_reply or " ".join(opero._out_buf))[:160])

    # ── 4. Continue. ────────────────────────────────────────────────────────
    t_cont = time.monotonic()
    note("CONTINUE_CMD", "Continue.")
    opero._on_text_command("Continue.")
    if not await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING", 30):
        note("FAIL", f"never resumed; {snapshot(opero)}")
        return False
    note("RESUMED", f"{time.monotonic() - t_cont:.2f} s after Continue.")

    await asyncio.sleep(8.0)
    note("POST_RESUME_STATE", str(snapshot(opero)))

    # ── 5. normal short answer afterwards ───────────────────────────────────
    await wait_until(lambda: silent(opero), 40, poll=0.1)
    t_q2 = time.monotonic()
    note("ASK", FOLLOWUP)
    opero._on_text_command(FOLLOWUP)
    if not await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING", 30):
        note("FAIL", f"no reply to the short question; {snapshot(opero)}")
        return False
    note("SHORT_REPLY", f"{time.monotonic() - t_q2:.2f} s after the question")
    await asyncio.sleep(6.0)

    # ── 6. voice profile switching ──────────────────────────────────────────
    await wait_silent(opero)
    for text, pid, label in (
        ("Switch to female voice.", "female", "FEMALE"),
        ("Switch to male voice.", "male", "MALE"),
    ):
        if not await voice_switch(opero, text, pid, label):
            return False
        if not await ask_and_wait(opero, "Tell me one sentence.", label):
            return False
        await wait_silent(opero)

    # E: a LANGUAGE command must not move the profile or rebuild the session.
    old_sess = opero.session
    note("ASK", "LANGUAGE: Speak English.")
    opero._on_text_command("Speak English.")
    spoke = await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING", 30)
    note("LANGUAGE_REPLY", "spoken" if spoke else
         "model switched language without a spoken ack")
    await wait_silent(opero)
    ok_lang = (M.active_profile_id() == "male" and opero.session is old_sess)
    if ok_lang:
        note("LANGUAGE_OK",
             f"profile still {M.active_profile_id()}, same session")
    else:
        note("FAIL", f"'Speak English.' moved the voice: "
                     f"profile={M.active_profile_id()} "
                     f"rebuilt={opero.session is not old_sess}")
        return False

    if not await voice_switch(opero, "Switch to default voice.", "default",
                              "DEFAULT"):
        return False

    # Never an answer to a local command — the command must never reach it.
    refusals = [line for (_t, line) in LOGS if "cannot change" in line.lower()]
    if refusals:
        note("FAIL", f"Gemini answered a voice command: {refusals[0]!r}")
        return False
    note("NO_VOICE_REFUSAL", f"no Gemini voice refusal in {len(LOGS)} log lines")

    # ── 7. Stop/Continue regression after the switches ──────────────────────
    await wait_silent(opero)
    count_prompt = COUNT
    note("ASK", count_prompt)
    opero._on_text_command(count_prompt)
    if not await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING", 30):
        note("FAIL", f"no audio for the count prompt; {snapshot(opero)}")
        return False
    await asyncio.sleep(8.0)
    t_stop = time.monotonic()
    note("STOP_CMD", "Stop. (post-voice-switch)")
    opero._on_text_command("Stop.")
    if not await wait_until(lambda: silent(opero), 5, poll=0.01):
        note("FAIL", f"post-switch Stop still audible "
                     f"{(time.monotonic() - t_stop) * 1000:.0f} ms; "
                     f"{snapshot(opero)}")
        return False
    note("SILENT_POST_SWITCH",
         f"{(time.monotonic() - t_stop) * 1000:.0f} ms after Stop")
    note("CONTINUE_CMD", "Continue. (post-voice-switch)")
    t_cont = time.monotonic()
    opero._on_text_command("Continue.")
    if not await wait_until(lambda: snapshot(opero)["state"] == "SPEAKING", 30):
        note("FAIL", f"post-switch Continue never resumed; {snapshot(opero)}")
        return False
    note("RESUMED_POST_SWITCH", f"{time.monotonic() - t_cont:.2f} s after Continue.")
    await wait_silent(opero)
    return True


def report(opero):
    text = _write_proof(opero)
    print("\n" + text, flush=True)


def driver(ui):
    """Worker thread: one asyncio loop owning the runtime plus this sequence."""
    ui.wait_for_api_key()
    opero = M.OperaLive(ui)
    _trace(opero)
    # The mic stays open in a real session; here it can only feed ambient
    # noise into the model, and a stray transcript is what let a stray tool
    # call quit the app last run. Commands arrive via _on_text_command.
    opero._voice_gate.accept_mic = lambda: False
    opero._voice_gate.accept_transcript = lambda: False
    with contextlib.suppress(Exception):
        M._speech_queue = None

    async def _main():
        runtime = asyncio.create_task(opero.run())
        try:
            return await acceptance(opero)
        finally:
            runtime.cancel()
            with contextlib.suppress(BaseException):
                await runtime

    ok = False
    try:
        ok = asyncio.run(_main())
    except BaseException as e:
        note("FAIL", f"driver crashed: {type(e).__name__}: {e}")
        traceback.print_exc()
    RESULT["ok"] = bool(ok)
    try:
        report(opero)
    except Exception:
        traceback.print_exc()
    with contextlib.suppress(Exception):
        opero.shutdown()
    print(f"\nRESULT: {'PASS' if ok else 'FAIL'}", flush=True)
    sys.stdout.flush()
    with contextlib.suppress(Exception):
        ui._app.quit()


def main():
    from ui import OperaUI
    ui = OperaUI("face.png")

    raw_log = ui.write_log

    def write_log(text):
        LOGS.append((time.monotonic(), text))
        with contextlib.suppress(Exception):
            raw_log(text)
        _write_proof()

    ui.write_log = write_log

    threading.Thread(target=driver, args=(ui,), daemon=True).start()
    ui.root.mainloop()
    os._exit(0 if RESULT["ok"] else 1)


if __name__ == "__main__":
    threading.Timer(600, lambda: (print("HARD TIMEOUT", flush=True),
                                  os._exit(2))).start()
    main()
