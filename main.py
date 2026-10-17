# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# Applied via core.patches (imported for side effects, must come first).
import core.patches

# ── Console must survive non-UTF-8 code pages ────────────────────────────────
# Handled by core.patches.

# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import signal
import atexit
import threading
import time
import json
import platform as _platform
import re
import sys
import traceback
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from core.logger import get_logger
from core.live_reconnect import is_clean_live_close
from core.voice_state import VoiceGate, VoiceState, MicHealth
from core.visual import (
    SEARCH_GUARD_TOOLS,
    UnknownConceptError,
    VisualBridge,
    get_visual_router,
    register_bundled_assets,
    route_search_request,
)
from core.context import (
    authorize_dispatch, current_utterance, env_cache, resolve_tool_args,
    summarize_args, task_ctx, verdict,
)
from core.voice_profiles import (
    active_profile, active_profile_id, classify_voice_command,
    get_profile, set_active_profile, strip_voice_clause, validate_profile,
)
from core import telemetry
log = get_logger(__name__)

import sounddevice as sd
import numpy as np
from google import genai
from google.genai import types
from ui import OperaUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
    search_memory, set_trim_notifier,
)

# The file-backed tools (open_app, web_search, browser_control, …) are no longer
# imported or declared here — they self-describe via a TOOL dict in their own
# actions/*.py file and are auto-discovered by core.action_loader at startup.
# Only tools that are tied to live-session state stay inline in this file
# (screen_process, close_camera, save_memory, manage_monitor, shutdown_opero,
# system_status).
from actions.screen_processor  import _capture_camera, _capture_screenshot
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    dispatch as dispatch_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_brief_enabled, get_media_resolution, get_proactive_audio_enabled,
    get_push_to_talk_enabled, get_thinking_enabled, get_turn_tuning, get_voice,
    get_wake_word_enabled, save_wake_word_enabled,    get_input_device, get_output_device,
    get_whatsapp_auto_answer_active, get_whatsapp_busy_message, get_voice_engine,
    save_voice_engine,
)
from core.plugin_loader        import discover_plugins
from core                      import undo as undo_stack
from core                      import confirm as confirm_gate
from core                      import audio_devices
from core.action_loader        import discover_actions
from core.echo                 import EchoGuard
from core.viseme               import VisemeStream
from core.wake_word            import (
    WakeWordDetector, is_ready as wake_is_ready, install_and_download as wake_install,
)
from core.boot_sentry          import sentry
from core.learned_rules        import rules_engine


# How long the assistant stays awake with no user speech before it auto-sleeps
# again (wake-word mode only).
WAKE_SLEEP_TIMEOUT = 120.0   # seconds (2 minutes)

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
LIVE_MODEL          = "models/gemini-3.1-flash-live-preview"
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000 
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


# ── Viseme extraction ─────────────────────────────────────────────────────────
# The avatar's mouth used to be driven by one RMS value per ~200 ms write batch,
# which is five updates a second averaged over a fifth of a second — it could
# only ever flap. These read the *shape* of each 20 ms slice straight from the
# spectrum of the audio being played, so no transcript, no forced alignment and
# no language assumption: it works the same for Turkish and English.
#
# Two numbers come out. Openness tracks the first formant — F1 climbs as the jaw
# drops, so /a/ reads open and /i/ or /u/ read closed. Width tracks the second —
# F2 is high for spread vowels (/i/, /e/) and low for rounded ones (/u/, /o/).
# Extra time beyond the device's reported output latency before the microphone
# is trusted again: covers room decay and the speaker's own settling.
_TAIL_MARGIN = 0.25

_VIS_WIN = 1024        # ~43 ms analysis window at 24 kHz: enough for formants
_VIS_HOP = 480         # 20 ms between frames, i.e. 50 shapes a second

# Delay from handing the first bytes of a reply to an already-running output
# stream to hearing them: one callback period, plus whatever the DAC adds.
_FIRST_SOUND = CHUNK_SIZE / RECEIVE_SAMPLE_RATE      # ~43 ms
# How far past the device's own buffer the mouth's timeline may drift before it
# is re-anchored. The buffer is the hard limit on how much audio can be queued
# ahead, so anything beyond it plus a margin for clock error is impossible.
_CURSOR_SLACK = 0.15

# Erring early is the safe direction. A viewer tolerates a mouth that moves
# slightly before the sound far better than one that moves after it — the
# broadcast limits are about 45 ms of lag against 125 ms of lead — so where
# this is uncertain it is biased to lead.


def _pcm_visemes(samples, sr: int = 24000):
    """Slice a PCM block into (level, openness, width) frames, one per 20 ms.

    Returns [] on anything unexpected — the mouth falls back to loudness-only
    articulation rather than the caller having to handle an error.
    """
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size < _VIS_WIN:
            return []
        win = np.hanning(_VIS_WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(_VIS_WIN, 1.0 / sr)
        b_f1_lo = (freqs >= 150) & (freqs < 450)     # F1 of close vowels
        b_f1_hi = (freqs >= 450) & (freqs < 1100)    # F1 of open vowels
        b_f2_bk = (freqs >= 600) & (freqs < 1300)    # F2 of rounded vowels
        b_f2_fr = (freqs >= 1700) & (freqs < 3200)   # F2 of spread vowels
        b_hiss = (freqs >= 3800) & (freqs < 8000)    # fricatives

        # One frame per hop across the *whole* block. Stepping only while a full
        # window fits stopped 1024 - 480 samples short of the end, so a 200 ms
        # batch yielded 160 ms of schedule: the mouth ran out of frames before
        # the audio ran out of sound, and each batch no longer lined up with the
        # end of the one before it. Losing 20 % of every batch is most of why
        # the mouth did not track the words.
        out = []
        for start in range(0, x.size, _VIS_HOP):
            # The level gates closures, so it is measured over exactly this
            # 20 ms and never looks ahead. The spectrum needs a longer window
            # to resolve formants and may be short-filled at the very end.
            level = _pcm_level(x[start:start + _VIS_HOP])
            seg = x[start:start + _VIS_WIN]
            if seg.size < _VIS_WIN:
                seg = np.concatenate([seg, np.zeros(_VIS_WIN - seg.size,
                                                    dtype=np.float32)])
            if level <= 0.0:
                out.append((0.0, 0.0, 0.0))
                continue
            mag = np.abs(np.fft.rfft((seg - seg.mean()) * win))
            f1l, f1h = float(mag[b_f1_lo].sum()), float(mag[b_f1_hi].sum())
            f2b, f2f = float(mag[b_f2_bk].sum()), float(mag[b_f2_fr].sum())
            hiss = float(mag[b_hiss].sum())

            openness = f1h / (f1l + f1h + 1e-6)
            width = (f2f - f2b) / (f2f + f2b + 1e-6)
            # A wide-open jaw physically cannot purse, so openness damps width.
            # /a/ has a low enough F2 to read as "rounded" on the bands alone;
            # letting openness suppress the width term is what keeps an open
            # vowel from pursing.
            width *= (1.0 - openness) ** 0.8
            # Fricatives are formed with a nearly closed mouth.
            h = hiss / (f1l + f1h + f2b + f2f + hiss + 1e-6)
            openness *= 1.0 - 0.65 * min(1.0, h * 2.5)
            out.append((level,
                        float(min(1.0, max(0.0, openness))),
                        float(min(1.0, max(-1.0, width)))))
        return out
    except Exception:
        return []


def _describe_tools(declarations) -> str:
    """One line per capability, straight from the live tool declarations.

    Derived rather than written down: the action and plugin registries are
    discovered at startup, so whatever the user has installed is what the model
    is told it can do. Adding a plugin extends this by itself, and removing one
    stops the model from claiming an ability it no longer has.
    """
    lines = []
    for d in declarations or ():
        try:
            name = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
            desc = (d.get("description") if isinstance(d, dict)
                    else getattr(d, "description", "")) or ""
        except Exception:
            continue
        if not name:
            continue
        desc = " ".join(str(desc).split())
        lines.append(f"- {name}: {desc[:150]}" if desc else f"- {name}")
    return "\n".join(lines)


def _describe_limits(has_vision: bool, has_mic: bool) -> str:
    """The other half of self-knowledge: what is out of reach, and why.

    Derived from how the program is actually built, not from a list of refusals.
    A model that knows its boundaries stops improvising around them, and stating
    them as architecture rather than as rules keeps the answer honest in any
    language.
    """
    out = [
        "- Anything not listed above is outside your reach. Say so in one clause "
        "and offer the nearest thing you can actually do — never mime an action "
        "you cannot take, and never report a result you did not get.",
        "- You act on this machine only. You cannot reach the user's other "
        "devices, accounts or hardware except through the tools listed above.",
        "- You remember what is in the memory block and what has been said this "
        "session. Anything else you were told before is gone unless it was saved.",
    ]
    if has_vision:
        out.append(
            "- Your sight is not continuous. You see nothing until you call a "
            "vision tool, and then only that single frame at that moment — you "
            "cannot watch, monitor or notice something changing on screen.")
    else:
        out.append("- You have no sight at all in this build.")
    if has_mic:
        out.append(
            "- You hear nothing while the microphone is muted, and you cannot "
            "unmute it yourself.")
    return "\n".join(out)


def _render_prompt(template: str, values: dict) -> str:
    """Fill {tokens} in the prompt template.

    A plain replace rather than str.format: the file is meant to be edited by
    hand, and a stray brace in someone's own wording must never take the app
    down at startup.
    """
    out = template or ""
    for key, val in values.items():
        out = out.replace("{" + key + "}", str(val))
    return out


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _load_system_prompt() -> str:
    try:
        base_prompt = PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        base_prompt = (
            "You are OPERO, a personal AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )
    
    # Inject dynamically learned rules
    rules_text = rules_engine.get_prompt_injections()
    if rules_text:
        base_prompt += "\n\n" + rules_text
        
    return base_prompt

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

# Transcript chunks shorter than this may legitimately repeat ("evet, evet"),
# so only longer ones are treated as duplicates.
_REPEAT_MIN = 12


def _is_api_key_error(err: str) -> bool:
    """True only when the server itself says the credential is at fault.

    Transport failures must not land here: a WebSocket 1007 close means the
    payload was rejected as malformed (e.g. a bad tool schema), and matching
    it used to read as "invalid key", show the reconfigure overlay, and wipe
    the saved config — including the AssemblyAI key — on every retry.
    """
    return ("API key not valid" in err
            or "No API key was provided" in err)


def _is_repeat_chunk(txt: str, buf: list) -> bool:
    """True if this transcript chunk has already been seen this turn.

    Guards against the API re-sending the tail of a response across the several
    turn_completes a tool-using turn produces.
    """
    if len(txt) < _REPEAT_MIN:
        return bool(buf) and txt == buf[-1]
    joined = " ".join(buf)
    return txt in joined

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

TOOL_DECLARATIONS = [
    # ── Inline tools ─────────────────────────────────────────────────────────
    # These stay here (rather than in an actions/*.py TOOL dict) because their
    # handling is woven into live-session state — vision capture/injection,
    # camera stream, memory writes, the monitor engine, and shutdown. All other
    # tools live in their own action file and are auto-discovered by
        # core.action_loader (see OperaLive.__init__).
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "environment_status",
        "description": (
            "Read-only snapshot of the live desktop state as OS-observed FACTS: "
            "foreground window, open windows (titles/processes), browser-in-foreground, "
            "plus the current task context (current folder, current resource, recent "
            "actions). Cached for a few seconds; pass refresh=true to force a fresh read. "
            "Use when the user asks what is open/focused, before acting on 'the current "
            "window/tab', or to resolve what 'it/that/there' refers to. It never changes "
            "anything and is not proof an action succeeded — verification still belongs "
            "to the tool that performed the action."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "refresh": {
                    "type": "BOOLEAN",
                    "description": "Force a fresh environment read (default false = use cache)",
                },
            },
        }
    },
    {
        "name": "continuous_action",
        "description": (
            "Start, stop, modify or inspect a CONTINUOUS cursor pattern (line, circle, "
            "figure_eight, square, spiral). Use when the user asks to keep moving/drawing/"
            "circling the mouse, e.g. 'draw circles', 'keep the cursor moving'. "
            "action=start|stop|status|modify; stop also runs automatically on the UI "
            "interrupt (ESC/Stop) — after an interrupt, never claim a pattern is still "
            "running without a status check. Patterns are bounded (max 60s per pass) and "
            "release any held mouse button when they stop."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "start | stop | status | modify"},
                "pattern": {"type": "STRING", "description": "line | circle | figure_eight | square | spiral"},
                "x": {"type": "NUMBER", "description": "Center X (default: current cursor)."},
                "y": {"type": "NUMBER", "description": "Center Y (default: current cursor)."},
                "size": {"type": "NUMBER", "description": "Extent in px (diameter/length), max 2000."},
                "duration": {"type": "NUMBER", "description": "Seconds per pass, max 60."},
                "repeat": {"type": "NUMBER", "description": "How many passes (max 100)."},
                "button": {"type": "STRING", "description": "Hold this mouse button while moving (left|right) — draws where apps need drag."},
                "speed": {"type": "NUMBER", "description": "modify: speed multiplier 0.1-10 (2 = twice as fast)."},
                "scale": {"type": "NUMBER", "description": "modify: size multiplier 0.1-10 (2 = twice as big)."},
                "reason": {"type": "STRING", "description": "modify/stop: what changed (faster, slower, bigger, smaller)."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "context_note",
        "description": (
            "Correct or record the current task context. action=current (default) records "
            "a resource the user just named ('the Excel file' → id=that path) so later "
            "'open it' resolves to it; action=correct REPLACES a wrong reference when the "
            "user corrects you ('no, the other one', 'I meant the PDF') — apply it "
            "immediately instead of arguing with the wrong target. Records the result "
            "sets too (kind=… items=[…]) so 'the second result' resolves."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "current | correct | results"},
                "kind": {"type": "STRING", "description": "file | folder | tab | url | application | window"},
                "id": {"type": "STRING", "description": "Resource identifier (path, URL, title)."},
                "label": {"type": "STRING", "description": "Human-readable name for the resource."},
                "items": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "For results: the labels returned by the last tool, in order."},
            },
            "required": [],
        },
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you — describe what you see and answer the user's question. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when the user says (in ANY language): close camera, stop camera, "
            "turn off camera, that's creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background THRESHOLD monitors that poll system or "
            "website state and raise a one-time alert when tripped. "
            "Supported kinds: type=system (target cpu or ram, threshold percent), "
            "type=crypto (target a coin id like bitcoin, threshold USD), "
            "type=website (target a full URL, threshold unused). "
            "Use 'add' when the user asks to be alerted when something crosses a level "
            "(e.g. 'alert me if CPU goes above 90%'), 'remove' to stop one, "
            "'list' to show active monitors. This does NOT track news or topics — "
            "for ongoing news tracking suggest a reminder instead."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "type": {
                    "type":        "STRING",
                    "description": "For add: system | crypto | website",
                },
                "target": {
                    "type":        "STRING",
                    "description": "For add/remove: cpu, ram, a coin id (bitcoin), or a full URL",
                },
                "threshold": {
                    "type":        "NUMBER",
                    "description": "For add: the level that triggers the alert (e.g. 90)",
                },
                "condition": {
                    "type":        "STRING",
                    "description": "above (default) | below",
                },
                "interval": {
                    "type":        "INTEGER",
                    "description": "Seconds between checks (default 60, min 10)",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_opero",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop opero. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
]

class _ShutdownHandler:
    """Coordinates graceful cleanup of all resources on exit."""
    def __init__(self):
        self._cleanups: list[tuple[str, callable]] = []
        self._done = False
        self._lock = threading.Lock()

    def register(self, name: str, fn):
        self._cleanups.append((name, fn))

    def run(self):
        with self._lock:
            if self._done:
                return
            self._done = True
        for name, fn in reversed(self._cleanups):
            try:
                fn()
            except Exception:
                pass  # best-effort cleanup

_shutdown = _ShutdownHandler()


class _ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a _ReconnectSignal, or a(n) (Base)ExceptionGroup that
    wraps one — TaskGroup bundles child exceptions into a group."""
    if isinstance(exc, _ReconnectSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_reconnect_signal(sub) for sub in exc.exceptions)
    return False



def _keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping the group the
    TaskGroup put it in. Defaults to True: an unexpected shape must not silently
    wipe the conversation."""
    if isinstance(exc, _ReconnectSignal):
        return getattr(exc, "keep_context", True)
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            if _is_reconnect_signal(sub):
                return _keep_context_of(sub)
    return True


# SpeechRequest holds a chunk of text plus policy metadata for long-form speech.
# Defined at module level so SpeechQueue methods can reference it.
from dataclasses import dataclass


@dataclass
class SpeechRequest:
    """A chunk of text plus the policy metadata that drives continuation."""

    text: str
    request_id: str
    priority: int
    continuation_policy: str
    chunk_index: int
    total_chunks: int
    interruptible: bool


def _speech_chunk_message(text: str) -> str:
    """Wrap a prepared chunk as an application message the model must speak.

    Raw text sent through ``speak()`` arrives as a *user* turn, which the model
    answers instead of reading.  The [TAGGED MESSAGES] contract in prompt.txt
    is the existing route for "this line came from the application" — the same
    one the briefing and the proactive check-in use.
    """
    return f"[SPEECH_CHUNK] {text}"


# SpeechQueue responsibilities:
# play()      – enqueue a complete long-form plan and start speaking it
# enqueue()   – add a request to the ordered queue
# start()     – begin sequential playback
# pause()     – toggle pause state
# resume()    – clear the pause state
# stop()      – halt playback now, remember where to resume (thread-safe)
# interrupt() – stop() + await teardown + bump the VoiceGate generation
# continue_from() – resume an interrupted plan at the first unspoken chunk
# clear()     – cancel everything; VoiceGate generation already advanced
# is_speaking() – True while a chunk is actively being spoken
# current_position() – {request_id, chunk_index, total_chunks, spoken_offset}
# chunk_text() – split a string into SpeechRequest objects

# SpeechQueue – ordered queue of SpeechRequests with auto‑continuation support.
# The driver (_run) dequeues requests, speaks each chunk via the existing
# speak() path, and waits for _turn_done_event before enqueuing the next chunk.
# Interruption is handled by VoiceGate.interrupt() and draining the queue.
#
# Expected architecture:
# Existing response
#    ↓
# speech policy
#    ↓
# SpeechQueue
#    ↓
# SpeechRequest
#    ↓
# existing speak()
#    ↓
# existing Gemini/TTS playback
#    ↓
# turn completion (_turn_done_event)
#    ↓
# SpeechQueue next chunk
#    ↓
# repeat
#    ↓
# complete

class SpeechQueue:
    """Ordered queue of SpeechRequests with auto‑continuation support."""

    def __init__(self, voice_gate, loop, speak_method, turn_done_get=None):
        self._vg = voice_gate
        self._loop = loop
        self._speak = speak_method
        # The turn-done event belongs to OperaLive and is rebuilt on every
        # reconnect, so it is read through a getter instead of captured.
        self._turn_done_get = turn_done_get or (lambda: None)
        self._queue: "asyncio.Queue[SpeechRequest]" = asyncio.Queue()
        self._plan: list[SpeechRequest] = []   # the whole answer, for resume
        self._cursor = 0                        # plan index of the next chunk
        self._running = False
        self._paused = False
        self._interrupted = False
        self._current: SpeechRequest | None = None
        self._task: asyncio.Task | None = None

    async def play(self, reqs, *, one_chunk: bool = False) -> None:
        """Speak *reqs* as one long-form answer, resumable where it stops."""
        self._plan = list(reqs)
        self._cursor = 0
        self._interrupted = False
        for r in (self._plan[:1] if one_chunk else self._plan):
            await self._queue.put(r)
        await self.start()

    async def enqueue(self, req: SpeechRequest) -> None:
        await self._queue.put(req)

    async def _reap(self) -> None:
        """Wait out a cancelled driver so a restart cannot race it."""
        task, self._task = self._task, None
        if task is not None:
            with suppress(asyncio.CancelledError, Exception):
                await task

    async def start(self) -> None:
        await self._reap()
        if self._running:
            return
        self._running = True
        self._paused = False
        self._interrupted = False
        self._task = self._loop.create_task(self._run())

    async def pause(self) -> None:
        self._paused = True

    async def resume(self) -> None:
        self._paused = False

    def stop(self) -> None:
        """Halt playback now and remember where to resume. Safe from any thread."""
        self._interrupted = True
        self._running = False
        self._paused = False
        # drain the queue so nothing plays after the interrupt
        while True:
            try:
                self._queue.get_nowait()
            except Exception:
                break
        task = self._task
        if task is not None and not task.done():
            try:
                self._loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                task.cancel()

    async def interrupt(self) -> None:
        self.stop()
        await self._reap()
        self._current = None
        # VoiceGate already bumps the generation; ensure we LISTEN
        self._vg.interrupt()

    async def continue_from(self) -> bool:
        """Resume an interrupted plan at its first unspoken chunk."""
        await self._reap()
        if self._running or not self._plan:
            return False
        remaining = self._plan[self._cursor:]
        if not remaining:
            return False
        self._interrupted = False
        for r in remaining:
            await self._queue.put(r)
        await self.start()
        return True

    def is_speaking(self) -> bool:
        return self._running and self._current is not None

    def current_position(self) -> dict:
        if self._current:
            return {
                "request_id": self._current.request_id,
                "chunk_index": self._current.chunk_index,
                "total_chunks": self._current.total_chunks,
                "spoken_offset": self._current.chunk_index,
            }
        return {"request_id": None, "chunk_index": 0, "total_chunks": 0, "spoken_offset": 0}

    def clear(self) -> None:
        # cancelled / emptied; VoiceGate generation already advanced
        asyncio.create_task(self.interrupt())

    # ── chunking helpers ──────────────────────────────────────────────

    @staticmethod
    def _split_into_sentences(text: str) -> list[str]:
        """Very simple sentence splitter – sufficient for the task."""
        import re as _re
        sentences = _re.split(r"(?<=[.!?])\s+", text)
        return [s.strip() for s in sentences if s.strip()]

    @staticmethod
    def chunk_text(text: str, max_chunks: int = 0) -> list[SpeechRequest]:
        """Return a list of SpeechRequest objects from *text*.

        - By default each chunk is one sentence.
        - If *max_chunks* > 0 the text is split into roughly equal parts.
        - Sequences of digits are grouped deterministically.
        """
        # Helper: extract maximal digit runs.
        digit_runs: list[tuple[int, int, str]] = []
        i = 0
        while i < len(text):
            if text[i].isdigit():
                j = i
                while j < len(text) and text[j].isdigit():
                    j += 1
                digit_runs.append((i, j, text[i:j]))
                i = j
            else:
                i += 1

        # If the whole response is just a long digit string, slice it.
        if len(digit_runs) == 1 and digit_runs[0][2]:
            digits = digit_runs[0][2]
            chunk_size = (
                max(1, len(digits) // max_chunks) if max_chunks else len(digits)
            )
            chunks = [digits[s:s + chunk_size] for s in range(0, len(digits), chunk_size)]
            total_chunks = len(chunks)
            return [
                SpeechRequest(
                    txt,
                    request_id=f"digits_{idx}",
                    priority=0,
                    continuation_policy="auto",
                    chunk_index=idx,
                    total_chunks=total_chunks,
                    interruptible=True,
                )
                for idx, txt in enumerate(chunks)
            ]

        # General text: split into sentences.
        sentences = SpeechQueue._split_into_sentences(text)
        if not sentences:
            return []
        # If max_chunks requested, merge sentences into that many parts. The
        # last part runs to the end of the text, so every sentence lands in
        # exactly one part — no leftovers to fold back in.
        if max_chunks and 0 < max_chunks < len(sentences):
            part_size = len(sentences) // max_chunks
            parts = [
                sentences[i * part_size:
                          (i + 1) * part_size if i < max_chunks - 1 else len(sentences)]
                for i in range(max_chunks)
            ]
            total_chunks = len(parts)
            return [
                SpeechRequest(
                    " ".join(part),
                    request_id=f"chunk_{idx}",
                    priority=0,
                    continuation_policy="auto",
                    chunk_index=idx,
                    total_chunks=total_chunks,
                    interruptible=True,
                )
                for idx, part in enumerate(parts)
            ]

        # Default: one request per sentence.
        total_chunks = len(sentences)
        return [
            SpeechRequest(
                sent,
                request_id=f"sent_{idx}",
                priority=0,
                continuation_policy="auto",
                chunk_index=idx,
                total_chunks=total_chunks,
                interruptible=True,
            )
            for idx, sent in enumerate(sentences)
        ]

    # ── driver ──────────────────────────────────────────────────────────

    async def _run(self) -> None:
        """Dequeue and play every queued chunk, then stop.

        One chunk per model turn: speak it, wait for turn_complete, wait for
        the speakers to go quiet, advance the cursor, move on.  The plan is
        already fully queued by `play()`, so there is nothing to re-enqueue —
        re-enqueuing the chunk just spoken is what used to replay content.
        """
        try:
            while self._running and not self._interrupted:
                if self._paused:
                    await asyncio.sleep(0.1)
                    continue
                try:
                    req: SpeechRequest = await asyncio.wait_for(
                        self._queue.get(), timeout=0.5
                    )
                except asyncio.TimeoutError:
                    if self._queue.empty():
                        break          # plan finished — leave the loop running
                    continue
                except asyncio.CancelledError:
                    break

                self._current = req
                self._cursor = req.chunk_index
                # Begin speaking — this also resets the acoustic tail
                self._vg.begin_speaking()
                done = self._turn_done_get()
                if done is not None:
                    done.clear()
                # Dispatch the chunk text to the existing speak path
                try:
                    if not self._speak(_speech_chunk_message(req.text)):
                        break          # no live session; nothing will answer
                except Exception as e:
                    log.error("[SpeechQueue] speak failed: %s", e)
                    break
                # Wait for the turn to complete — the authoritative signal
                # is the _turn_done_event that Gemini raises at turn end.
                if done is not None:
                    try:
                        await asyncio.wait_for(done.wait(), timeout=30.0)
                    except asyncio.TimeoutError:
                        log.debug("_turn_done_event wait timed out")
                    except asyncio.CancelledError:
                        break
                # turn_complete marks the end of *generation*, not of playback.
                # Let the last of the audio leave the speakers so two chunks
                # never overlap and the user hears them as separate sentences.
                for _ in range(100):
                    if self._vg.state is not VoiceState.SPEAKING:
                        break
                    await asyncio.sleep(0.05)
                if self._interrupted or not self._running:
                    break
                self._vg.end_speaking()
                self._current = None
                self._cursor = req.chunk_index + 1
        finally:
            self._running = False
            self._current = None
            if self._vg.state is VoiceState.SPEAKING:
                self._vg.end_speaking()

# Long‑form speak entry point
# │──────────────────────────────────────────────────────────────────────
# _speech_queue – shared instance (created lazily)
# │──────────────────────────────────────────────────────────────────────
_speech_queue: SpeechQueue | None = None


class OperaLive:
    def __init__(self, ui: OperaUI):
        self.ui             = ui
        # Visual → renderer bridge: shares the router's world/registry so the
        # entity id a route resolves and the command the 3D scene receives
        # can never disagree. Bundled model files are registered here (once).
        _visual_router = get_visual_router()
        register_bundled_assets(_visual_router.registry)
        self._visual_bridge = VisualBridge(
            _visual_router.world, _visual_router.registry, ui.set_visual_command
        )
        self._asst_name     = "OPERO"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                     = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        # One gate for every mic/transcript/TTS boundary — both the Gemini-native
        # and the AssemblyAI paths refuse audio and transcripts through it.
        self._voice_gate          = VoiceGate()
        # Aggregate-only mic/stream counters — MIC_AUDIO_HEALTH reads them.
        self._mic_health          = MicHealth()
        self._mic_cb_failed       = False   # MIC_CALLBACK_FAILED is logged once, not per block
        self._mic_streaming       = False   # True while audio chunks are flowing since the last flush
        self._barge_run           = 0       # consecutive mic blocks judged "not our echo"
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._interrupted          = False   # True while draining audio after user interrupt
        # Transcript-driven mouth shapes for the avatar. Fed from the receive
        # loop as words arrive, drained by the playback loop against the audio.
        self._visemes              = VisemeStream()
        self._last_out_logged      = ""      # de-dupes a re-sent transcript tail
        self._resume_reply         = ""      # where "Continue." picks up
        # First thing the NEW session hears after a voice-profile switch: the
        # leftover language clause, or the confirmation (spoken by the new voice).
        self._pending_voice_first   = ""
        self._out_buf              = []      # live output transcript, fed by _receive_audio
        # Push-to-talk
        self._ptt_enabled          = False
        self._ptt_held             = False
        self._ptt                  = None    # core.hotkey.PushToTalk
        self._out_level            = 0.0     # level of the audio being played right now
        self._echo                 = EchoGuard()
        # `stream.write()` returns when the buffer accepts the audio, not when the
        # speaker has finished with it, so sound is still in the room after the
        # speaking flag drops. Streaming the microphone during that gap is how an
        # assistant ends up answering itself. Measured from the device rather than
        # guessed; see _play_audio. The acoustic tail itself lives in VoiceGate.
        self._out_latency          = 0.20    # seconds, replaced with the real value
        # Wall-clock time at which the audio written next will begin to sound.
        # The mouth is scheduled against this, never against "now": batches are
        # handed to the device far faster than they play, so "now" ran the lips
        # ahead of the words and cut every schedule short. 0 = nothing playing.
        self._play_cursor          = 0.0
        self.ui.on_push_to_talk   = self.set_push_to_talk
        self.ui.ptt_hold          = self._on_ptt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self._reconnect_event: asyncio.Event | None = None
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle
        self._voice_generation = 0     # rejects callbacks from a retired input provider
        self._assemblyai_engine = None
        self._background_services_started = False

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Deliberately in RAM only, never written to disk. Persisting it would
        # make a fresh launch continue yesterday's conversation, which sounds
        # appealing but breaks the session-summary flow: _save_session_summary
        # runs at shutdown and the morning briefing pops it the next day. A
        # conversation that never ends never produces a summary, and the
        # "yesterday we talked about…" line silently disappears.
        self._resume_handle: str | None = None
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._session_log: list[str] = []          # conversation turns for end-of-session summary
        # Voice transcript of the turn in progress. The session log only gets
        # its "User:" line at turn_complete — AFTER the model's tool call — so
        # tool guards must read this buffer first or they see a stale utterance.
        self._live_utterance = ""

        self._enhanced_live = True  # proactive audio; auto-disabled if the server rejects it
        self._tuned_live    = True  # turn-taking / media / thinking knobs; same fallback

        _base_dir = Path(__file__).resolve().parent
        _inline_names = {t["name"] for t in TOOL_DECLARATIONS}

        # File-backed tools: every actions/*.py with a TOOL dict, discovered the
        # same way plugins are. Reserved names = the inline tools above, so an
        # action can never shadow one.
        self._action_registry = discover_actions(
            actions_dir=_base_dir / "actions",
            reserved_names=_inline_names,
            logger=lambda msg: log.info(f"[Actions] {msg}"),
        )

        # Plugins must not collide with either an inline tool or a discovered action.
        _core_names = _inline_names | self._action_registry.names()
        self._plugin_registry = discover_plugins(
            plugins_dir=_base_dir / "plugins",
            core_tool_names=_core_names,
            # Console gets the full boot transcript; the activity log gets only
            # what the user has to know about. Every plugin loading correctly is
            # the expected case and does not belong in their conversation.
            logger=lambda msg: log.info(f"[Plugins] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.get_plugin_settings = self._plugin_registry.settings_schemas  # ⚙ settings tab
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel

        # The 3D background draws one star node per feature the assistant can
        # actually run — inline tools, discovered actions, and live plugins.
        try:
            _features = sorted(
                _core_names
                | {p["name"] for p in self._plugin_registry.list_for_ui() if p.get("valid")}
            )
            self.ui.set_background_features(_features)
        except Exception as e:
            log.debug("%s", e)

        # ── Wake word ────────────────────────────────────────────────────────
        # _awake gates the mic (see _listen_audio) and the background speakers.
        # It is True whenever wake word is OFF, so default behaviour is unchanged.
        self._wake_enabled     = get_wake_word_enabled()
        self._awake            = not self._wake_enabled
        self._wake_detector: WakeWordDetector | None = None
        self._wake_sleep_timeout = WAKE_SLEEP_TIMEOUT

        # Restore the saved push-to-talk preference. Doing it here rather than
        # in __init__ means the hotkey thread only exists once there is a
        # session to talk to.
        if get_push_to_talk_enabled():
            try:
                self.set_push_to_talk(True)
            except Exception as e:
                log.warning("Push-to-talk unavailable: %s", e)
        # UI control surface for the Wake Word settings section.
        self.ui.wake_is_ready    = wake_is_ready          # () -> bool
        self.ui.wake_get_state   = self._wake_state       # () -> dict
        self.ui.on_wake_toggle   = self._ui_wake_toggle   # (enable: bool) -> str
        self.ui.on_wake_manual   = self._ui_wake_manual   # () -> toggle awake/asleep
        self.ui.on_wake_install  = self._ui_wake_install  # () -> (ok, msg)
        self._call_manager = None
        self._stop = False

    def shutdown(self):
        """Graceful shutdown: stop listening and close the session."""
        self._stop = True
        sess = self.session
        loop = self._loop
        if sess and loop and loop.is_running():
            async def _close():
                try:
                    await sess.close()
                except Exception:
                    pass
            asyncio.run_coroutine_threadsafe(_close(), loop)

    # ── WhatsApp calling ──────────────────────────────────────────────────

    def _start_whatsapp_calls(self) -> None:
        """Start optional incoming-call detection without blocking voice startup."""
        if self._call_manager is not None:
            return
        try:
            from whatsapp_call import get_call_manager
            self._call_manager = get_call_manager(
                on_incoming_call=self._on_whatsapp_incoming,
                on_call_ended=self._on_whatsapp_call_ended,
                on_qr=self._on_whatsapp_qr,
                log_fn=lambda msg: self.ui.write_log(f"WA CALL: {msg}"),
            )
            if self._call_manager.start():
                self.ui.write_log("SYS: WhatsApp call detection starting — scan the bridge QR code once if prompted.")
            else:
                self.ui.write_log("SYS: WhatsApp call detection unavailable. Install bridge dependencies to enable it.")
        except Exception as e:
            self.ui.write_log(f"SYS: WhatsApp call detection unavailable ({e}).")

    def _on_whatsapp_incoming(self, call: dict) -> None:
        """Bridge thread callback: hand the user a real Answer/Decline choice."""
        call_id = str(call.get("id", ""))
        caller = call.get("fromName") or call.get("from") or "Unknown caller"
        self.ui.write_log(f"WA CALL: Incoming call from {caller}.")
        if get_whatsapp_auto_answer_active():
            self.ui.write_log("WA CALL: Auto-answer enabled — answering now.")
            self._answer_whatsapp_call(call_id, announce=True)
            return
        self.ui.show_incoming_call(
            call,
            lambda: self._answer_whatsapp_call(call_id),
            lambda: self._reject_whatsapp_call(call_id),
        )

    def _answer_whatsapp_call(self, call_id: str, announce: bool = False) -> None:
        ok = bool(self._call_manager and self._call_manager.answer_call(call_id))
        self.ui.write_log("WA CALL: Answered in WhatsApp Desktop." if ok else
                          "WA CALL: Could not answer — make sure WhatsApp Desktop is visible.")
        if ok and announce:
            time.sleep(1.2)  # wait for WhatsApp to finish connecting the call
            self.plugin_say(
                "You are speaking to a caller on WhatsApp. Say exactly this sentence, "
                "with no greeting, explanation, or additional words: "
                + get_whatsapp_busy_message()
            )

    def _reject_whatsapp_call(self, call_id: str) -> None:
        ok = bool(self._call_manager and self._call_manager.reject_call(call_id))
        self.ui.write_log("WA CALL: Declined." if ok else "WA CALL: Could not decline the call.")

    def _on_whatsapp_call_ended(self, call: dict) -> None:
        self.ui.hide_incoming_call()
        self.ui.write_log("WA CALL: Call ended.")

    def _on_whatsapp_qr(self, payload: str) -> None:
        self.ui.show_whatsapp_qr(payload)

    # ── Wake word: state machine ─────────────────────────────────────────────

    def _wake_state(self) -> dict:
        # A loaded, running detector is definitively ready; otherwise fall back
        # to the cheap on-disk model-file check (no Model construction).
        ready = bool(self._wake_detector and self._wake_detector.ready) or wake_is_ready()
        return {"enabled": self._wake_enabled, "awake": self._awake, "ready": ready}

    def _ensure_wake_detector(self) -> bool:
        """Load the detector once (model loads on first start). Idempotent."""
        if self._wake_detector is None:
            self._wake_detector = WakeWordDetector(
                on_detect=self._on_wake_detected,
                logger=lambda m: log.info("[Wake] %s", m),
                notify=lambda m: self.ui.write_log(f"SYS: {m}"),
            )
        if not self._wake_detector.ready:
            return self._wake_detector.start()
        return True

    def _on_wake_detected(self) -> None:
        """Called from the detector thread when 'Hey opero' is heard."""
        self.wake(reason="wake word")

    def wake(self, reason: str = "wake word") -> None:
        if self._awake:
            return
        self._awake = True
        self._last_user_speech = time.monotonic()   # start the auto-sleep clock now
        if not self.ui.muted:
            self.ui.set_state("LISTENING")
        self.ui.write_log(f"SYS: Awake — {reason}.")

    def sleep(self, reason: str = "timeout") -> None:
        if not self._awake:
            return
        self._awake = False
        self.set_speaking(False)
        self.ui.set_state("SLEEPING")
        self.ui.write_log(f"SYS: Sleeping — {reason}. Say 'Hey opero' to wake me.")

    async def _run_sleep_watch(self) -> None:
        """Auto-sleep after the configured silence window (wake-word mode only)."""
        while True:
            await asyncio.sleep(5)
            if not self._wake_enabled or not self._awake:
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue
            if (time.monotonic() - self._last_user_speech) > self._wake_sleep_timeout:
                self.sleep(reason="no speech for 2 minutes")

    # ── Wake word: UI callbacks (called from the Qt thread) ──────────────────

    def _ui_wake_toggle(self, enable: bool) -> str:
        """Enable/disable wake word from the settings UI. Returns a status token:
        'enabled' | 'disabled' | 'need_download'."""
        if enable:
            if not wake_is_ready():
                return "need_download"
            self._wake_enabled = True
            save_wake_word_enabled(True)
            self._ensure_wake_detector()
            self.sleep(reason="wake word enabled")
            return "enabled"
        else:
            self._wake_enabled = False
            save_wake_word_enabled(False)
            self.wake(reason="wake word disabled")
            return "disabled"

    def _ui_wake_manual(self) -> None:
        """Manual sleep/wake button in the UI."""
        if not self._wake_enabled:
            return
        if self._awake:
            self.sleep(reason="you tapped sleep")
        else:
            self.wake(reason="you tapped wake")

    def _ui_wake_install(self) -> tuple[bool, str]:
        """Download openwakeword + the model (runs in a UI worker thread)."""
        # Triggered by the user pressing the button, so its progress is exactly
        # what they are waiting to see.
        return wake_install(logger=lambda m: log.info("[Wake] %s", m),
                            notify=lambda m: self.ui.write_log(f"SYS: {m}"))

    def plugin_say(self, instruction: str) -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask OPERO to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Silently a no-op when no session is connected.
        """
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            return

        async def _say():
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": instruction}]},
                    turn_complete=True,
                )
            except Exception as e:
                log.warning("[PluginSay] %s", e)

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            log.warning("[PluginSay] %s", e)

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. Losing context here is acceptable because changing
        voice is a deliberate, rare act; losing it on a dropped packet was not."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    def _on_voice_engine_change(self):
        """Voice engine switched (OPERO ↔ AssemblyAI).  Stops the current
        engine so the outer run() loop re-reads the config and starts the
        new one."""
        # Do not close an SDK websocket from the UI callback. Retire its
        # callbacks now; TaskGroup teardown performs the blocking close before
        # another provider is allowed to open the microphone.
        aai = getattr(self, '_assemblyai_engine', None)
        if aai is not None:
            aai.request_stop()
        self._voice_generation += 1
        # For Gemini Live, signal a reconnect so the TaskGroup unwinds.
        # Flag it so _run_gemini_live returns to the outer loop.
        self._voice_engine_reconnect = True
        self.request_reconnect(keep_context=False, reason="voice engine change")

    def _submit_assemblyai_transcript(self, text: str, generation: int) -> None:
        """Feed an AssemblyAI *final* through the existing Gemini text route."""
        if (generation != self._voice_generation or not self.session
                or get_voice_engine() != "assemblyai"):
            return
        if self._wake_enabled and not self._awake:
            return
        text = text.strip()
        if not text:
            return
        # Stale final: audio captured before our own TTS (or during its tail)
        # must never re-enter the conversation as user speech.
        if not self._voice_gate.accept_transcript():
            return
        # "Stop." / "Continue." and the voice-profile commands are answered
        # here, not by the model.
        if self.handle_speech_command(text):
            self._last_user_speech = time.monotonic()
            self.ui.write_log(f"You: {text}")
            self._session_log.append(f"User: {text}")
            return
        if self.handle_voice_command(text):
            self._last_user_speech = time.monotonic()
            self.ui.write_log(f"You: {text}")
            self._session_log.append(f"User: {text}")
            return
        self._last_user_speech = time.monotonic()
        self.ui.write_log(f"You: {text}")
        self._session_log.append(f"User: {text}")
        if self._dashboard:
            asyncio.create_task(self._dashboard.broadcast({
                "type": "log", "speaker": "user", "text": text,
                "ts": datetime.now().isoformat(),
            }))
        asyncio.create_task(self.session.send_client_content(
            turns={"role": "user", "parts": [{"text": text}]}, turn_complete=True,
        ))

    def _on_assemblyai_error(self, generation: int, message: str) -> None:
        """A streaming failure is recoverable and must not leave a live mic behind."""
        if generation != self._voice_generation:
            return
        # Retire all queued callbacks before changing the persisted selector.
        self._voice_generation += 1
        self.ui.write_log(f"ERR: {message} Switch back to OPERO or retry AssemblyAI.")
        engine = self._assemblyai_engine
        if engine is not None:
            engine.request_stop()
        # Failure is a controlled fallback, not an implicit retry loop. The
        # user may choose AssemblyAI again from the existing selector to retry.
        save_voice_engine("opero")
        self.ui._voice_engine = "opero"
        self.ui._refresh_voice_engine_btn()
        self._voice_engine_reconnect = True
        self.request_reconnect(keep_context=True, reason="AssemblyAI connection failure")

    async def _run_assemblyai_input(self, engine, generation: int) -> None:
        """Convert adapter startup/transport failures into a controlled reconnect."""
        try:
            await engine.run()
        except Exception:
            self._on_assemblyai_error(
                generation, "AssemblyAI could not start. Check its key and network connection.",
            )
            # The reconnect watcher owns TaskGroup teardown. Waiting here avoids
            # an ExceptionGroup bypassing that controlled shutdown path.
            await asyncio.Event().wait()

    def _accept_assemblyai_audio(self, indata, send_audio) -> None:
        """Apply OPERO's wake/PTT/EchoGuard state machine before AAI sees PCM."""
        if self._wake_enabled and not self._awake:
            if self._wake_detector is not None:
                self._wake_detector.feed(indata)
            return
        if not self._voice_gate.accept_mic():
            return
        if self._tail_active():
            try:
                if not self._echo.is_user_speech(indata, SEND_SAMPLE_RATE, _pcm_level(indata)):
                    return
                self._voice_gate.clear_tail()
            except Exception:
                return
        elif self._echo._hist:
            self._echo.reset()
        if self._ptt_enabled and not self._ptt_held:
            return
        if not self.ui.muted and not self._phone_active:
            self._voice_gate.note_mic()
            send_audio(indata.tobytes())
            try:
                self.ui.set_audio_level(_pcm_level(indata))
            except Exception as e:
                log.debug("{}", e)

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        self.ui.write_log(
            f"SYS: Applying {reason} — reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        return url, key, f"{url}/auto-login?key={key}", manual

    def _on_text_command(self, text: str):
        if not self._loop or not self.session:
            return
        # Respect wake-word sleep: a typed command must not be answered while
        # asleep either (the sleep gate is not just for the mic). Wake first with
        # "Hey opero" or the WAKE NOW button.
        if self._wake_enabled and not self._awake:
            self.ui.write_log("SYS: I'm asleep — say 'Hey opero' or tap WAKE NOW first.")
            return
        # Typed turns join the session log so visual routing can see the raw
        # utterance (voice paths already append here).
        self._session_log.append(f"User: {text}")
        # "Stop." / "Continue." must not be handed to the model: the model is
        # the thing being stopped. Voice-profile switches are local too.
        if self.handle_speech_command(text) or self.handle_voice_command(text):
            self.ui.write_log(f"You: {text}")
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def _tail_active(self) -> bool:
        """True while the speakers may still be finishing our last sentence."""
        return self._voice_gate.in_tail()

    def set_speaking(self, value: bool):
        if value:
            self._voice_gate.begin_speaking()
        else:
            self._voice_gate.end_speaking()
        with self._speaking_lock:
            self._is_speaking = value
        if not value:
            # The echo history is deliberately NOT cleared here: the tail
            # (held open by end_speaking) still needs it to recognise our own
            # voice. It is dropped when the tail expires. What the guard learned
            # about the room always stays.
            self._out_level = 0.0
        if value:
            self.ui.set_state("SPEAKING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")

    def set_push_to_talk(self, enabled: bool) -> str:
        """Turn hold-to-talk on or off. Returns the scope actually achieved."""
        from core.hotkey import PushToTalk

        self._ptt_enabled = bool(enabled)
        self._ptt_held = False
        if not enabled:
            if self._ptt is not None:
                self._ptt.stop()
                self._ptt = None
            return "off"

        if self._ptt is None:
            self._ptt = PushToTalk(self._on_ptt)
        scope = self._ptt.start()
        # A window-scoped chord is a real limitation, not a detail — say it once
        # in the log so nobody wonders why it does nothing while another app is
        # focused. Reporting it must never be able to undo the thing it reports.
        try:
            self.ui.write_log(
                f"SYS: Push-to-talk on — hold {self._ptt.label}"
                + ("." if scope == "global"
                   else " (works while this window is focused)."))
        except Exception as e:
            log.debug("{}", e)
        return scope

    def _on_ptt(self, held: bool) -> None:
        """Chord pressed or released — may arrive on the hotkey thread."""
        self._ptt_held = held
        if held:
            # Holding the key is also a way to wake it, so push-to-talk works
            # without having to say the wake word first.
            if self._wake_enabled and not self._awake:
                self._awake = True
                self._last_user_speech = time.monotonic()
        try:
            self.ui.set_state("LISTENING" if held else "SLEEPING")
        except Exception as e:
            log.debug("{}", e)

    def interrupt(self) -> None:
        """Stop OPERO mid-speech: drain queued audio and open mic immediately."""
        self._interrupted = True
        # A queued long-form plan stops at the chunk it had reached, so that
        # "Continue." resumes there instead of starting the answer over.
        sq = _speech_queue
        if sq is not None:
            sq.stop()
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                log.info(f"[OPERO] ✋ Interrupted — {drained} audio chunks discarded")
        self._voice_gate.interrupt()
        self.set_speaking(False)
        # The words we were about to mouth are never going to be spoken now.
        self._visemes.reset()
        self._play_cursor = 0.0     # next batch starts a fresh timeline
        if self._turn_done_event:
            self._turn_done_event.clear()
        # A continuous cursor pattern must not outlive the turn that asked
        # for it — "stop" has to stop the machine, not just the speech.
        try:
            from core.continuous import engine
            if engine().status().get("state") == "running":
                engine().stop(reason="interrupt")
                self.ui.write_log("SYS: Continuous action stopped")
        except Exception:
            log.debug("continuous stop failed", exc_info=True)
        self.ui.write_log("SYS: Interrupted — listening...")

    # ── Stop / Continue ──────────────────────────────────────────────────────
    #
    # These two commands are handled on this machine rather than by the model:
    # a model round trip is slower than the audio still leaving the speakers,
    # and "Stop." has to beat it.

    _SAY_STOP = frozenset({
        "stop", "stop it", "stop talking", "stop speaking", "be quiet",
        "quiet", "shut up", "enough", "that's enough", "thats enough",
        "halt", "silence", "cut it off",
    })
    _SAY_CONTINUE = frozenset({
        "continue", "go on", "keep going", "carry on", "resume",
        "keep talking", "please continue", "go ahead",
    })

    @staticmethod
    def _speech_command(text: str) -> str:
        """Return "stop" / "continue" for a bare command utterance, else ""."""
        t = _clean_transcript(text or "").strip().lower()
        t = t.rstrip(".!?…,;: ").strip()
        if t in OperaLive._SAY_STOP:
            return "stop"
        if t in OperaLive._SAY_CONTINUE:
            return "continue"
        return ""

    def handle_speech_command(self, text: str) -> bool:
        """Act on a spoken or typed Stop/Continue. True when it was consumed."""
        cmd = self._speech_command(text)
        if not cmd:
            return False
        if cmd == "stop":
            self.interrupt()
            self.ui.write_log("SYS: Stopped — say 'continue' to resume.")
            return True
        loop = self._loop
        if not loop:
            return True

        async def _resume() -> None:
            sq = _speech_queue
            if sq is not None and await sq.continue_from():
                self.ui.write_log("SYS: Continuing where I stopped.")
                return
            await self._continue_reply()

        try:
            asyncio.run_coroutine_threadsafe(_resume(), loop)
        except RuntimeError:
            # The loop went away between the check above and the hand-off; the
            # command was still consumed either way.
            return True
        return True

    # ── Voice profile ────────────────────────────────────────────────────────
    #
    # "Switch to a female voice" belongs to this machine, not the model: the
    # model cannot change its own voice, so anything it receives comes back as
    # "I cannot change my voice" while the profile never moves. The voice is
    # baked into the session at connect time, so a switch is only real once the
    # session is rebuilt — interrupt, save, reconnect, then confirm with the
    # NEW voice.

    def handle_voice_command(self, text: str) -> bool:
        """Switch the local voice profile. True when the utterance was consumed."""
        profile_id = classify_voice_command(text)
        if not profile_id:
            return False
        log.info('[VOICE_CMD] raw="%s"', text)
        log.info("[VOICE_CMD] intent=SET_VOICE profile=%s", profile_id)
        if not validate_profile(profile_id, provider="gemini"):
            # Unknown/unverified profile: consume the phrase (Gemini must never
            # see it) but change nothing.
            log.info("[VOICE_CMD] intent=SET_VOICE rejected profile=%s", profile_id)
            return True
        if active_profile_id() == profile_id:
            log.info("[VOICE] profile=%s already active — no reconnect", profile_id)
            return True
        # Cut whatever is still leaving the speakers first — including audio
        # the model already queued for "I cannot change my voice" before this
        # command reached us.
        q = self.audio_in_queue
        if self._is_speaking or (q is not None and not q.empty()):
            self.interrupt()
        if not set_active_profile(profile_id):
            return False
        profile = get_profile(profile_id) or {}
        voice_name = profile.get("voice_name") or "?"
        log.info("[VOICE] profile=%s provider=%s voice=%s",
                 profile_id, profile.get("provider"), voice_name)
        log.info("[VOICE] reconnect_required=true")
        self.ui.write_log(
            f"SYS: Voice profile → {profile_id} ({voice_name}); reconnecting...")
        # "Speak English in a female voice": only the voice half is ours — the
        # language half still belongs to the model, in the NEW session (this
        # one is seconds from being torn down).
        rest = strip_voice_clause(text)
        self._pending_voice_first = rest or (
            f'Confirm the voice change by saying exactly: "Switched to the '
            f'{profile_id} voice." Say nothing else.'
        )
        self.request_reconnect(keep_context=False, reason="voice profile")
        return True

    async def _continue_reply(self) -> None:
        """Pick the model's own reply back up from its continuation point."""
        if not self.session:
            self.ui.write_log("SYS: Nothing to continue — no live session.")
            return
        txt = self._resume_reply or self._resume_point(" ".join(self._out_buf))
        if self._interrupted:
            # Let the turn we just cut short close before opening a new one —
            # otherwise its tail would still be discarded as interrupted.
            done = self._turn_done_event
            if done is not None:
                with suppress(TimeoutError):
                    await asyncio.wait_for(done.wait(), timeout=3.0)
            # ponytail: the Live client has no server-side interrupt, so a slow
            # cut turn may still be streaming here; its tail then plays under
            # the resumed answer until turn_complete lands.
        self._interrupted = False   # re-open the session no matter what
        self._resume_reply = ""
        if txt:
            prompt = (
                "[CONTINUE_SPEECH] You were interrupted mid-answer. Everything "
                f"that had already been heard is: {txt!r}\n"
                "Resume from the sentence after it. Never repeat anything that "
                "was quoted. Keep going until the answer is finished. Do not "
                "call any tools."
            )
        else:
            prompt = (
                "[CONTINUE_SPEECH] You were interrupted mid-answer. Carry on "
                "from where you stopped without repeating anything you already "
                "said. Keep going until the answer is finished. Do not call "
                "any tools."
            )
        self.speak(prompt)
        self.ui.write_log("SYS: Continuing from where I stopped.")

    @staticmethod
    def _resume_point(txt: str) -> str:
        """Trim *txt* back to its last full sentence; '' when too short to reuse."""
        txt = txt.strip()
        if len(txt) < _REPEAT_MIN:
            return ""
        ends = list(re.finditer(r"[.!?][\"'’)\]]?(?:\s|$)", txt))
        if ends:
            txt = txt[: ends[-1].end()].strip()
        return txt

    def _save_resume_reply(self, buf) -> None:
        """Remember how far a reply had got, cut back to the last full sentence.

        The trailing partial sentence is dropped rather than resumed from: it
        may have been half spoken, so it is replayed whole on "Continue." —
        losing words would be worse than hearing one sentence twice.
        """
        txt = self._resume_point(" ".join(buf))
        if txt:
            self._resume_reply = txt

    def speak(self, text: str) -> bool:
        """Hand *text* to the model to say. False when there is no live session."""
        if not self._loop or not self.session:
            return False
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )
        return True

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    async def _ensure_speech_queue(self) -> SpeechQueue:
        global _speech_queue
        if _speech_queue is None:
            _speech_queue = SpeechQueue(
                voice_gate=self._voice_gate,
                loop=self._loop,
                speak_method=self.speak,
                turn_done_get=lambda: self._turn_done_event,
            )
        return _speech_queue

    async def speak_long(
        self,
        text: str,
        *,
        continuation_policy: str = "auto",
        max_chunks: int = 0,
    ) -> None:
        """Speak *text* as a long‑form response.

        Parameters
        ----------
        text: str
            The full body of the response.
        continuation_policy: {"auto","manual"}
            "auto" – after each chunk the queue automatically enqueues the next
                     chunk unless interrupted.
            "manual" – only one chunk is sent; the caller must explicitly
                       enqueue further chunks.
        max_chunks: int (default 0 = auto‑sentence split)
            Maximum number of chunks to emit. 0 means "as many as sentences".

        The method enqueues the request(s) and starts the queue driver.  If
        *continuation_policy* is "auto", OPERO will keep speaking until all
        chunks have been delivered or the user interrupts.
        """
        q: SpeechQueue = await self._ensure_speech_queue()
        reqs = SpeechQueue.chunk_text(text, max_chunks=max_chunks)
        if not reqs:
            return
        # Attach policy to every request
        for r in reqs:
            r.continuation_policy = continuation_policy
        # Hand the whole plan to the driver; it speaks chunk by chunk and
        # remembers where it got to, so "Continue." can pick it back up.
        await q.play(reqs, one_chunk=(continuation_policy == "manual"))

    def _build_config(self) -> types.LiveConnectConfig:

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = (_cfg.get("assistant_name") or "OPERO").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name = "OPERO"
            _user_name = ""

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        # Address form is a property of the language being spoken, so it is
        # stated as a principle rather than a two-language lookup — the model
        # already knows the respectful register of whatever language it is in.
        _addr = (f"ADDRESS: Always call the user '{_user_name}'."
                 if _user_name
                 else 'ADDRESS: Address the user with the ordinary respectful form '
                      'for a superior in the language you are currently speaking — '
                      '"sir" in English, its everyday equivalent in any other '
                      'language. Never an archaic or aristocratic form, and never '
                      'the form from a different language than the one you are '
                      'speaking in this sentence.')
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
        )

        # Everything the model is told about *itself* is derived here, not
        # written into prompt.txt: the name comes from config, the platform from
        # the host, the capability list from the registries that were just
        # discovered. Rename the assistant, add a plugin or move to another OS
        # and this follows without anyone editing a prompt.
        _all_decls = (TOOL_DECLARATIONS
                      + self._action_registry.get_tool_declarations()
                      + self._plugin_registry.get_tool_declarations())
        _names = {(d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))
                  for d in _all_decls}
        sys_prompt = _render_prompt(sys_prompt, {
            "assistant_name": self._asst_name,
            "platform": f"{_platform.system()} {_platform.release()}".strip(),
            "capabilities": _describe_tools(_all_decls),
            "limits": _describe_limits(
                has_vision="screen_process" in _names,
                has_mic=True,
            ),
        })

        # Runtime environment + task context — observed facts, refreshed on
        # connect and re-checkable on demand via environment_status. Empty
        # blocks are omitted so a fresh session without history stays lean.
        try:
            env_ctx  = env_cache().prompt_block()
            task_blk = task_ctx().prompt_block()
        except Exception as exc:            # perception must never block boot
            log.debug("context prompt build failed: %s", exc)
            env_ctx, task_blk = "", ""

        parts = [time_ctx, identity_ctx]
        if env_ctx:
            parts.append(env_ctx + "\n")
        if task_blk:
            parts.append(task_blk + "\n")
        if mem_str:
            parts.append(mem_str)
        parts.append(sys_prompt)

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": _all_decls}],
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — OPERO can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self._profile_voice_name()
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Proactive audio: OPERO stays silent when speech isn't addressed
            # to it (background chatter, talking to someone else in the room).
            # (Affective dialog was dropped: gemini-3.1-flash-live does not
            #  support it, and it never reliably detected tone in practice.
            #  To restore it on a 2.5 native-audio model, add back:
            #  cfg["enable_affective_dialog"] = True )
            if get_proactive_audio_enabled():
                cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)

        if self._tuned_live:
            cfg.update(self._tuning_config())

        # Logged from the built config, not the profile: this is the value
        # that actually goes on the wire for this session.
        _prebuilt = cfg["speech_config"].voice_config.prebuilt_voice_config
        log.info("[VOICE] profile=%s provider=gemini voice=%s",
                 active_profile_id(), _prebuilt.voice_name)
        return types.LiveConnectConfig(**cfg)

    @staticmethod
    def _profile_voice_name() -> str:
        """The active profile's Gemini voice — the exact name sent on the wire.

        prebuilt_voice_config.voice_name is the documented channel for a
        prebuilt Live voice; voice_name=None must never reach it, or the
        session silently uses the server default while the profile claims
        otherwise.
        """
        try:
            name = (active_profile() or {}).get("voice_name")
        except Exception as e:
            log.debug("voice profile read failed: %s", e)
            name = None
        return name or get_voice()

    def _tuning_config(self) -> dict:
        """The optional knobs, kept apart so one bad field can be dropped wholesale.

        Every one of these is a preview-API field. If a future model release
        stops accepting any of them the connection fails at setup, so the run
        loop turns `_tuned_live` off and reconnects on the plain config rather
        than leaving the user with an assistant that will not start.
        """
        out: dict = {}

        # How long the server waits through a pause before deciding your turn is
        # over. This — not the size of the prompt — is what most of the delay
        # before a reply actually is, and the default has to suit everybody, so
        # it is necessarily cautious.
        turn = get_turn_tuning()
        if turn.get("enabled", True):
            detect = types.AutomaticActivityDetection(
                silence_duration_ms=turn["silence_ms"],
                prefix_padding_ms=turn["prefix_ms"],
            )
            if turn["end_sensitivity"] == "high":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_HIGH
            elif turn["end_sensitivity"] == "low":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_LOW
            if turn["start_sensitivity"] == "high":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_HIGH
            elif turn["start_sensitivity"] == "low":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_LOW
            out["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=detect)

        # Screenshots and camera frames are tokenised at this resolution and then
        # stay in the session's context. 'medium' keeps on-screen text legible
        # for a fraction of a full-resolution frame.
        res = get_media_resolution()
        if res != "default":
            out["media_resolution"] = {
                "low":    types.MediaResolution.MEDIA_RESOLUTION_LOW,
                "medium": types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
                "high":   types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            }[res]

        # Thinking is left at the server default deliberately. Forcing the budget
        # to zero was measured on gemini-3.1-flash-live over interleaved trials
        # and did not make the first word arrive sooner — this model does not
        # appear to deliberate on the Live path, so pinning the field only adds a
        # way for a future release to behave differently. Set "thinking_enabled"
        # in config/api_keys.json to true to let it reason instead.
        if get_thinking_enabled():
            out["thinking_config"] = types.ThinkingConfig(thinking_budget=-1)

        return out

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        """Timed, context-recording wrapper around the tool dispatch.

        Every dispatch: (1) measures execution latency into core.telemetry,
        (2) invalidates the cached environment snapshot — the action may have
        changed the machine, so the next read is a targeted refresh — and
        (3) records a truthful outcome line in the current-task context so
        follow-up references ('it', 'the file we just found') resolve against
        what actually happened.
        """
        _t0 = time.perf_counter()
        try:
            fr = await self._execute_tool_inner(fc)
        finally:
            telemetry.record("tool", (time.perf_counter() - _t0) * 1000, tool=fc.name)
            env_cache().invalidate()
        try:
            _resp = fr.response if isinstance(fr.response, dict) else {"result": str(fr.response)}
            _text = str(_resp.get("result", ""))
            if fc.name not in ("environment_status", "context_note"):
                task_ctx().note_action(
                    fc.name,
                    target=summarize_args(dict(fc.args or {})),
                    outcome=verdict(_text),
                    detail=_text[:200],
                )
        except Exception:
            log.debug("task-context note failed for %s", fc.name, exc_info=True)
        return fr

    async def _execute_tool_inner(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        log.info("🔧 %s  %s", name, args)
        self.ui.set_state("THINKING")
        # Light the tool's node in the 3D background as it starts work.
        self.ui.set_background_active_feature(name)

        # Explicit visual requests ("show me an apple") terminate at the
        # VisualIntent/WorldModel/AssetRegistry layer — never in a browser or
        # image search. core.visual.routing is lexical and needs no model call.
        if name in SEARCH_GUARD_TOOLS:
            try:
                routed = route_search_request(
                    name, args,
                    current_utterance(self._live_utterance, self._session_log),
                )
            except UnknownConceptError as exc:
                return types.FunctionResponse(
                    id=fc.id, name=name,
                    response={"result": str(exc), "routed_to": "visual", "status": "unknown_concept"},
                )
            if routed is not None:
                log.info("🧭 visual route: %s -> %s", args, routed.entity_id)
                # STEP 3 of the visual pipeline: the bridge resolves the asset,
                # dispatches one structured command to the Three.js scene and
                # answers with a structured success or failure.
                outcome = self._visual_bridge.execute(routed.intent)
                outcome.setdefault("entity_id", routed.entity_id)
                if outcome.get("success"):
                    result = ("The object is now visible in the OPERO 3D scene. "
                              "Say you are showing it — one short sentence — and never search the web.")
                else:
                    result = (f"Could not display it ({outcome.get('error', 'unknown')}). "
                              "Tell the user you could not show it right now.")
                return types.FunctionResponse(
                    id=fc.id, name=name,
                    response={
                        "result": result,
                        "routed_to": "visual",
                        "intent": routed.intent.to_dict(),
                        **outcome,
                    },
                )

        # Reference safety net, two layers (Phase 7A.1):
        #  1. Utterance-keyed authorization — the REQUEST's reference decides
        #     the target; a concrete path the model picked cannot bypass an
        #     ambiguous destructive request, and a unique reference is
        #     canonicalised onto the tool's target keys.
        #  2. Args-level resolution — a bare reference ("that file", "the
        #     second one") the model put in a target arg resolves against the
        #     task context; if it matches nothing recent, refuse and ask
        #     instead of handing the raw phrase to the tool.
        args, refusal = authorize_dispatch(
            name, args,
            current_utterance(self._live_utterance, self._session_log),
        )
        if refusal:
            log.info("[CTX] refused %s: %s", name, refusal.get("result"))
            return types.FunctionResponse(id=fc.id, name=name, response=refusal)
        # find/largest/disk_usage/organize args are SEARCH QUERIES, never
        # targets — a literal phrase like "that file" must survive verbatim
        # through both reference layers (live-observed, Phase 7A.1).
        _query_action = str(args.get("action") or "").lower().strip()
        if not (name == "file_controller"
                and _query_action in ("find", "largest", "disk_usage",
                                      "organize_desktop", "organize_folder",
                                      "preview_organize", "undo_organize",
                                      "find_duplicates")):
            args, ref, resolved = resolve_tool_args(args)
        else:
            ref, resolved = "", ""
        if ref and not resolved:
            log.info("[CTX] ambiguous reference %r for %s", ref, name)
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result":
                          f"Reference '{ref}' is ambiguous — refused to guess. "
                          "Ask the user which one they mean.",
                          "status": "ambiguous_reference"},
            )
        if ref:
            log.info("[CTX] %r -> %r", ref, resolved)

        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                update_memory({category: {key: {"value": value}}})
                log.info(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "recall_memory":
                # Local file search: no network, no second model. Kept out of
                # the executor deliberately — it is a dictionary scan over a few
                # hundred short strings, and a thread hop would cost more than
                # the work itself.
                result = search_memory(args.get("query", ""), limit=8)

            elif name == "undo":
                if str(args.get("action", "")).lower().strip() == "list":
                    items = undo_stack.history()
                    result = ("Things I can undo, most recent first:\n"
                              + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                              ) if items else "I have not changed anything I can undo yet."
                else:
                    result = await loop.run_in_executor(None, undo_stack.undo_last)

            elif name == "continuous_action":
                from core.continuous import engine
                act = str(args.get("action", "status")).lower().strip()
                if act == "start":
                    r = await asyncio.to_thread(engine().start, args)
                elif act == "stop":
                    r = await asyncio.to_thread(
                        engine().stop, str(args.get("reason", "requested")))
                elif act == "modify":
                    r = await asyncio.to_thread(engine().modify, args)
                else:
                    r = await asyncio.to_thread(engine().status)
                result = json.dumps(r, ensure_ascii=False, default=str)

            elif name == "context_note":
                # Bookkeeping on the task context — excluded from note_action
                # below for the same reason environment_status is: recording
                # a fact is not acting on the machine.
                act = str(args.get("action", "current")).lower().strip()
                kind = str(args.get("kind", "file") or "file")
                if act == "correct":
                    rec = task_ctx().correct_resource(
                        str(args.get("id") or args.get("label") or ""), kind=kind)
                    result = f"Corrected current resource → {rec.get('label', '(none)')}."
                elif act == "results":
                    items = list(args.get("items") or [])
                    task_ctx().note_results(kind, items)
                    result = f"Noted {len(items)} result(s) — ordinals now resolve against them."
                else:
                    ident = str(args.get("id") or args.get("label") or "")
                    if not ident:
                        result = "context_note needs id (or label)."
                    else:
                        rec = task_ctx().note_resource(kind, ident,
                                                       str(args.get("label") or ident))
                        result = f"Current resource set: {rec['kind']} {rec['label']}."

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                _cooldown = 4.0  # seconds — covers echo window after speaking ends
                if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    log.debug(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    self._vision_last_time = _now
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        cap = await loop.run_in_executor(None, _capture_camera)
                    else:
                        cap = await loop.run_in_executor(None, _capture_screenshot)
                    if not cap.ok:
                        # Structured capture failure: release the busy flag so the
                        # next attempt is not blocked, hand the model a readable
                        # error, and keep any traceback away from the user.
                        self._vision_busy = False
                        result = cap.error_response()
                        log.warning(f"[Vision] {cap.error}: {cap.message}")
                    else:
                        img_b, mime_t = cap.image, cap.mime_type
                        if angle == "camera":
                            self.ui.start_camera_stream()
                            self._vision_cam_active = True
                            log.info(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                            _stall = "camera"
                        else:
                            log.info(f"[Vision] 🖥️  Screen: {cap.width}x{cap.height}, {len(img_b):,} bytes")
                            _stall = "screen"
                        self._pending_vision = (img_b, mime_t, user_text, angle)
                        # The image is attached to this same exchange, so there is
                        # nothing to stall for and nothing to announce. Asking for an
                        # acknowledgement here is what produced two spoken answers —
                        # the model filled that turn by answering the question from
                        # imagination, then answered it again once it could see.
                        result = (
                            f"[VISION_ACTIVE] {_stall.capitalize()} captured and attached to this "
                            f"same exchange. Do not acknowledge and do not answer yet — the image "
                            f"is arriving with this result. Reply once, from what you actually see "
                            f"in it."
                        )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "manage_monitor":
                # Contract lives in actions/background_monitor.dispatch: it
                # validates type/target/threshold and answers with guidance
                # instead of raising (the old call was missing 2 required args).
                result = await asyncio.to_thread(dispatch_monitor, args)

            elif name == "environment_status":
                snap = env_cache().get(force=bool(args.get("refresh")))
                payload = dict(snap)
                payload["task"] = task_ctx().summary()
                result = json.dumps(payload, ensure_ascii=False, default=str)

            elif name == "shutdown_opero":
                self.ui.write_log("SYS: Shutdown requested.")
                async def _do_shutdown():
                    await self._save_session_summary()
                    if self.session:
                        try:
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": "Say a brief natural goodbye to the user."}]},
                                turn_complete=True,
                            )
                        except Exception as e:
                            log.debug("{}", e)
                    await asyncio.sleep(1.5)
                    import os as _os
                    _os._exit(0)
                asyncio.create_task(_do_shutdown())

            elif self._action_registry.has(name):
                # file_processor: fall back to the currently-uploaded file when none is given
                if name == "file_processor" and not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                _ctx = {"player": self.ui, "speak": self.speak,
                        "response": None, "session_memory": None}
                r = await loop.run_in_executor(None, lambda: self._action_registry.run(name, args, _ctx))
                # Structured results are returned as JSON, never Python repr —
                # the model reads `{...}`, not `{'key': ...}`.
                if isinstance(r, (dict, list)):
                    result = json.dumps(r, ensure_ascii=False, default=str)
                else:
                    result = r or "Done."
                # web_search: mirror results to the on-screen content panel
                if (name == "web_search" and r
                        and not r.startswith("No results")
                        and not r.startswith("Search failed")):
                    _mode  = args.get("mode", "search")
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    self.ui.show_content(_label, r)

            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "Done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            self.speak_error(name, e)

        if not self.ui.muted:
            self.ui.set_state("LISTENING")

        log.info(f"[OPERO] 📤 {name} → {str(result)[:80]}")

        # A tool that declared itself NON_BLOCKING also says when its answer may
        # re-enter the conversation. Without this the model finishes whatever it
        # was saying and then reads the result out on top of it — which, for
        # something like a phone call already ringing, is exactly the noise the
        # non-blocking call was meant to avoid. Tools that declared nothing get
        # the API default and behave as they always have.
        _sched = (self._action_registry.scheduling(name)
                  or self._plugin_registry.scheduling(name))
        _extra = {"scheduling": _sched} if _sched else {}
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result},
            **_extra
        )

    async def _send_realtime(self):
        _active_logged = False
        while True:
            msg = await self.out_queue.get()
            # Gemini 3.x Live rejects the old realtime_input.media_chunks field
            # (what `media=...` maps to) and closes the socket with a 1007. Send
            # mic / phone PCM through the new `audio` field instead. Queue items
            # are {"data": <bytes>, "mime_type": <str>} from _listen_audio and
            # the phone relay, or {"stream_end": True} when a gate pauses the
            # stream (the server's VAD hangs through a >1s pause that is not
            # flushed with audio_stream_end).
            if msg.get("stream_end"):
                try:
                    await self.session.send_realtime_input(audio_stream_end=True)
                except Exception as e:
                    log.error(f"[OPERO] GEMINI_AUDIO_SEND_FAILED error={type(e).__name__}")
                    raise
                continue
            try:
                await self.session.send_realtime_input(
                    audio=types.Blob(
                        data=msg["data"],
                        mime_type=msg.get("mime_type", "audio/pcm;rate=16000"),
                    )
                )
            except Exception as e:
                # Never swallow: a dead send must tear the session down (the run
                # loop reconnects) instead of leaving the queue to fill silently.
                log.error(f"[OPERO] GEMINI_AUDIO_SEND_FAILED error={type(e).__name__}")
                raise
            self._mic_health.sent(len(msg["data"]))
            if not _active_logged:
                _active_logged = True
                log.info("[OPERO] GEMINI_AUDIO_SEND_ACTIVE")
            elif self._mic_health.sent_chunks % 100 == 0:
                log.info(f"[OPERO] GEMINI_AUDIO_HEALTH chunks_sent={self._mic_health.sent_chunks} "
                         f"bytes={self._mic_health.sent_bytes}")

    def _mic_stream_pause(self, loop) -> None:
        """A gate just stopped the mic flow — flush the server's VAD buffer.

        Gemini's server-side VAD hangs when the audio stream pauses for more
        than about a second without `audio_stream_end`: later speech is then
        ignored until the session is rebuilt (the ~150 s "operation aborted"
        reconnects in logs/opero.log are this hang materialising). At most one
        flush per pause; the next captured frame re-arms it.
        """
        if not self._mic_streaming:
            return
        self._mic_streaming = False

        def _put_end():
            try:
                self.out_queue.put_nowait({"stream_end": True})
            except (asyncio.QueueFull, AttributeError):
                pass

        loop.call_soon_threadsafe(_put_end)

    def _barge_classify(self, indata) -> bool:
        """True when this mic block is a voice that is not our own echo."""
        if not self._echo._hist:
            # We do not yet know what we are playing, so there is nothing to
            # subtract — calling room noise "a user" here is how a barge-in
            # would fire before the first word was even out.
            return False
        try:
            return self._echo.is_user_speech(
                indata, SEND_SAMPLE_RATE, _pcm_level(indata))
        except Exception:
            return False

    def _on_barge_in(self) -> None:
        """The user talked over us: cut the answer and open the mic.

        The safety‐gate check is kept so that a second (spurious) barge-in
        while we are already stopped does not re‑open the mic unnecessarily.
        """
        # If we are already in LISTENING mode, ignore this second trigger.
        if self._voice_gate.state is VoiceState.LISTENING:
            return
        log.info("[OPERO] 🙋 Barge-in — cutting the reply short")
        self.interrupt()

    async def _listen_audio(self):
        log.info("[OPERO] 🎤 Mic started")
        loop = asyncio.get_event_loop()

        def callback(indata, frames, time_info, status):
            try:
                self._mic_health.frame(int(indata.nbytes), _pcm_level(indata) > 0.0)

                # ── Wake-word gate ───────────────────────────────────────────
                # While asleep, the mic audio NEVER goes to Gemini (nothing is
                # streamed, so OPERO can't respond to speech not addressed to it
                # and nothing leaves the machine). Frames are instead handed to the local
                # detector, which runs its model in ITS OWN thread — the cost here is
                # only a queue push, so the audio path is never slowed. When wake word
                # is off (default) or we're awake, this is a single boolean check.
                if self._wake_enabled and not self._awake:
                    det = self._wake_detector
                    if det is not None:
                        det.feed(indata)
                    self._mic_stream_pause(loop)
                    return
                opero_speaking = not self._voice_gate.accept_mic()

                # ── Barge-in ─────────────────────────────────────────────
                # While OPERO talks the mic is not streamed, but it is still worth
                # listening to locally: if the user starts speaking, cut the answer
                # short the way a person would stop when interrupted.
                #
                # The whole difficulty is echo — on speakers the mic hears OPERO.
                # So the test is not "is the mic loud" but "is the mic louder than
                # the echo of what we are playing right now", sustained long enough
                # that a cough or a keystroke cannot trigger it.
                if opero_speaking:
                    # Nothing is streamed while OPERO talks, but the mic is
                    # still classified locally: "Stop." has to be heard *during*
                    # the speech it stops. EchoGuard subtracts what we are
                    # playing, so a second voice survives it while our own echo
                    # cancels to almost nothing. `required_blocks` of agreement
                    # is what keeps a cough or a keystroke cutting an answer off.
                    if self._barge_classify(indata):
                        self._barge_run += 1
                        if self._barge_run >= self._echo.required_blocks:
                            self._barge_run = 0
                            loop.call_soon_threadsafe(self._on_barge_in)
                    else:
                        self._barge_run = 0
                    self._mic_stream_pause(loop)
                    return

                # ── Echo tail ────────────────────────────────────────────────
                # The speaking flag has dropped but the speakers have not finished.
                # Sending this to the model is how an assistant hears itself, decides
                # it was addressed, and answers its own last sentence. The microphone
                # stays OPEN — the guard only drops blocks that are our own voice, so
                # replying the instant it stops still works.
                if self._tail_active():
                    try:
                        if not self._echo.is_user_speech(
                                indata, SEND_SAMPLE_RATE, _pcm_level(indata)):
                            self._mic_stream_pause(loop)
                            return
                        self._voice_gate.clear_tail()   # a real voice ends the tail early
                    except Exception:
                        self._mic_stream_pause(loop)
                        return
                elif self._echo._hist:
                    self._echo.reset()

                # ── Push-to-talk ─────────────────────────────────────────────────
                # When it is on the microphone is closed by default and the chord
                # opens it, which is the whole point: nothing leaves the machine
                # unless you are holding the key.
                if self._ptt_enabled and not self._ptt_held:
                    self._mic_stream_pause(loop)
                    return

                if not self.ui.muted and not self._phone_active:
                    self._voice_gate.note_mic()
                    self._mic_streaming = True
                    data = indata.tobytes()
                    def _safe_put():
                        try:
                            self.out_queue.put_nowait(
                                {"data": data, "mime_type": "audio/pcm;rate=16000"})
                        except asyncio.QueueFull:
                            self._mic_health.drop()
                    loop.call_soon_threadsafe(_safe_put)
                    # Feed the live mic level to the HUD so the waveform reacts to
                    # the user's actual voice while listening. Purely cosmetic — any
                    # failure here must never disturb the mic.
                    try:
                        self.ui.set_audio_level(_pcm_level(indata))
                    except Exception as e:
                        log.debug("{}", e)
                else:
                    self._mic_stream_pause(loop)
            except Exception as e:
                # One line, ever: a callback raising on every block would
                # otherwise flood the log while the mic silently stops working.
                if not self._mic_cb_failed:
                    self._mic_cb_failed = True
                    log.error(f"[OPERO] MIC_CALLBACK_FAILED error={type(e).__name__}")
                loop.call_soon_threadsafe(_safe_put)
                # Feed the live mic level to the HUD so the waveform reacts to
                # the user's actual voice while listening. Purely cosmetic — any
                # failure here must never disturb the mic.
                try:
                    self.ui.set_audio_level(_pcm_level(indata))
                except Exception as e:
                    log.debug("{}", e)

        try:
            def _open_mic(dev):
                return sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=dev,
                    callback=callback,
                )

            # Which microphone. resolve() returns None for "system default" and
            # for a saved device that is no longer present — so a headset
            # unplugged since the last run falls back to the built-in mic
            # instead of raising on startup and taking the session with it.
            _mic_name = get_input_device()
            _mic_dev  = audio_devices.resolve(_mic_name, "input")
            if _mic_dev is not None:
                log.info(f"[OPERO] 🎤 Input device: {_mic_name}")
            try:
                _mic_stream = _open_mic(_mic_dev)
            except Exception as _e:
                # A device the picker listed but the driver will not open right
                # now — exclusive mode, a webcam already in use, a virtual mic
                # whose source went away. Chosen hardware failing must never
                # mean the assistant cannot hear at all.
                if _mic_dev is None:
                    raise
                log.warning(f"[OPERO] ⚠️  Mic '{_mic_name}' failed: {_e} — using default")
                self.ui.write_log(
                    f"SYS: Microphone '{_mic_name}' unavailable — using system default."
                )
                _mic_stream = _open_mic(None)

            with _mic_stream:
                log.info("[OPERO] 🎤 Mic stream open")
                _dev_lbl = str(_mic_name or "default").replace('"', "").replace("\n", " ")[:64]
                log.info(f"[OPERO] MIC_CAPTURE_STARTED device=\"{_dev_lbl}\" "
                         f"rate=16000 channels=1 dtype=int16")
                _tick = 0
                _last_snap = None
                while not self._stop:
                    await asyncio.sleep(0.1)
                    _tick += 1
                    if _tick % 100 == 0:   # every ~10 s
                        snap = self._mic_health.snapshot()
                        if snap != _last_snap:
                            _last_snap = snap
                            log.info("[OPERO] MIC_AUDIO_HEALTH frames={frames} bytes={bytes} "
                                     "rate=16000 channels=1 non_silent={non_silent} "
                                     "dropped={dropped}".format(**snap))
        except Exception as e:
            log.error(f"[OPERO] MIC_CAPTURE_FAILED error={type(e).__name__}")
            log.error(f"[OPERO] ❌ Mic: {e}")
            raise

    async def _flush_pending_vision(self) -> bool:
        """Send a captured frame immediately after its tool response.

        The frame is already in hand by the time `screen_process` returns — the
        capture happened inside the tool call. The old flow still made the model
        speak a turn first and only injected the image on that turn's
        turn_complete, which cost a whole extra round trip AND produced two
        spoken answers: one improvised without the picture, then the real one.
        Sending it here means the model has the tool result and the image before
        it generates anything, so the user gets one answer, sooner.
        """
        if not (self._pending_vision and self.session):
            return False

        import base64 as _b64
        img_b, mime_t, question, angle = self._pending_vision
        self._pending_vision = None
        b64 = _b64.b64encode(img_b).decode("ascii")
        log.info(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")

        # Label the source. Without it the image arrives carrying nothing but
        # the user's own sentence, and a screenshot of this app — which has a
        # face in the middle of it — got read as a photo of the user. What the
        # label *means* is explained once, in the generated [SELF] block.
        src = ("[IMAGE SOURCE: WEBCAM]" if angle == "camera"
               else "[IMAGE SOURCE: SCREEN CAPTURE]")
        await self.session.send_client_content(
            turns={"role": "user", "parts": [
                {"inline_data": {"mime_type": mime_t, "data": b64}},
                {"text": f"{src}\n\n{question}"},
            ]},
            turn_complete=True,
        )

        if self._vision_cam_active:
            # Camera: stay busy until OPERO has finished speaking the answer,
            # then close the preview.
            self._vision_cam_active    = False
            self._vision_close_pending = True
        else:
            self._vision_busy = False
        return True

    async def _receive_audio(self):
        log.info("[OPERO] 👂 Recv started")
        self._out_buf, in_buf = [], []

        try:
            while True:
                async for response in self.session.receive():

                    # ── Session resumption ───────────────────────────────────
                    # The server sends this periodically. `resumable` goes false
                    # while a turn is mid-flight — replaying a handle from that
                    # moment is what the flag exists to prevent — so only
                    # resumable handles are kept. This is three lines and it is
                    # the entire fix for "every reconnect forgets everything".
                    _sru = getattr(response, "session_resumption_update", None)
                    if _sru is not None:
                        if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                            if self._resume_handle is None:
                                log.info("[OPERO] 🔗 Session resumption armed")
                            self._resume_handle = _sru.new_handle

                    if response.data:
                        if self._interrupted:
                            pass  # discard: interrupted
                        else:
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                try:
                                    self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])
                                except asyncio.QueueFull as e:
                                    log.debug("{}", e)

                    if response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = _clean_transcript(sc.output_transcription.text)
                            # A turn that involves a tool call passes through
                            # several turn_completes, and the API re-sends the
                            # tail of the transcript across them. Comparing only
                            # against the previous chunk missed that — once
                            # out_buf had been flushed and emptied, the repeat
                            # sailed straight back in, which logged the answer
                            # twice AND made the avatar mouth it twice.
                            if txt and not _is_repeat_chunk(txt, self._out_buf):
                                self._out_buf.append(txt)
                                # Hand the words to the mouth as they arrive, so
                                # the avatar can form the consonants the audio
                                # alone cannot show. Pure string work — it adds
                                # nothing measurable to the response path.
                                self._visemes.feed_text(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            log.info("[OPERO] GEMINI_INPUT_TRANSCRIPT_RECEIVED "
                                     f"chars={len(sc.input_transcription.text)}")
                            if self._voice_gate.accept_transcript():
                                txt = _clean_transcript(sc.input_transcription.text)
                                if txt:
                                    in_buf.append(txt)
                                    # Keep the in-progress utterance readable NOW:
                                    # a tool call can arrive before turn_complete
                                    # appends "User:" to the session log, and tool
                                    # guards must not act on the previous turn.
                                    self._live_utterance = " ".join(in_buf).strip()
                                    self._last_user_speech = time.monotonic()

                        if sc.turn_complete:
                            if self._turn_done_event:
                                self._turn_done_event.set()

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                # Everything heard so far is the continuation
                                # point "Continue." resumes from.
                                self._save_resume_reply(self._out_buf)
                                self._interrupted = False
                                in_buf  = []
                                self._out_buf = []
                                self._live_utterance = ""
                                self._visemes.reset()
                                continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                if self.handle_speech_command(full_in) or \
                                        self.handle_voice_command(full_in):
                                    # Consumed on this machine; the model's own
                                    # reply to it is noise, so drop it.
                                    self.ui.write_log(f"You: {full_in}")
                                    self._session_log.append(f"User: {full_in}")
                                    in_buf = []
                                    self._live_utterance = ""
                                    self._out_buf = []
                                    continue
                                self._last_out_logged = ""   # new exchange
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            in_buf = []
                            self._live_utterance = ""   # now carried by the session log

                            full_out = " ".join(self._out_buf).strip()
                            # Second line of defence: even if a repeat slips
                            # into a *fresh* buffer after a flush, never log the
                            # same answer (or a tail of it) twice in a row.
                            if full_out and len(full_out) >= _REPEAT_MIN and self._last_out_logged:
                                if full_out in self._last_out_logged:
                                    full_out = ""
                            if full_out:
                                self._last_out_logged = full_out
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "opero",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            self._out_buf = []

                            if self._vision_close_pending:
                                # This turn_complete IS the vision answer — close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            log.info(f"[OPERO] 📞 {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses
                        )
                        await self._flush_pending_vision()
        except Exception as e:
            # google-genai can surface websocket code 1000 as APIError. Let the
            # outer session supervisor reconnect it without a scary traceback.
            if is_clean_live_close(e):
                log.info("[OPERO] Live receive closed normally.")
            else:
                log.error(f"[OPERO] ❌ Recv: {e}")
                traceback.print_exc()
            raise

    async def _play_audio(self):
        log.info("[OPERO] 🔊 Play started")

        _spk_name = get_output_device()
        _spk_dev  = audio_devices.resolve(_spk_name, "output")
        if _spk_dev is not None:
            log.info(f"[OPERO] 🔊 Output device: {_spk_name}")

        def _open_spk(dev):
            st = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                device=dev,
            )
            st.start()
            return st

        try:
            stream = _open_spk(_spk_dev)
        except Exception as _e:
            # A chosen output that the host API accepts by name but refuses to
            # open (exclusive mode, wrong sample rate, device asleep) must not
            # cost the user their voice. Fall back to the default and say so.
            if _spk_dev is None:
                raise
            log.warning(f"[OPERO] ⚠️  Output device '{_spk_name}' failed: {_e} — using default")
            self.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable — using system default.")
            stream = _open_spk(None)

        # Ask the device how far behind the speakers actually are, rather than
        # assuming. This is what the echo tail is sized from, so a machine with a
        # large audio buffer gets a correspondingly longer guard — and one with a
        # tiny buffer is not penalised with a delay it does not need.
        try:
            lat = float(getattr(stream, "latency", 0.0) or 0.0)
            if 0.0 < lat < 1.0:
                self._out_latency = lat
                self._voice_gate.latency = lat   # size the acoustic tail from the device
            log.info(f"[OPERO] 🔊 Output latency {self._out_latency*1000:.0f} ms "
                  f"→ echo tail {(self._out_latency + _TAIL_MARGIN)*1000:.0f} ms")
        except Exception as e:
            log.debug("{}", e)

        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.1
                    )
                except asyncio.TimeoutError:
                    if (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                    ):
                        self.set_speaking(False)
                        self._turn_done_event.clear()
                    continue

                self.set_speaking(True)

                # Batch all immediately-available chunks into one write to reduce
                # thread-pool round-trips (was one asyncio.to_thread per 50ms slice).
                # Cap at ~200 ms so interrupt() still stops audio within ~200 ms.
                batch = bytearray(chunk)
                while len(batch) < 9600:   # 9600 bytes ≈ 200 ms at 24 kHz / 16-bit mono
                    try:
                        batch.extend(self.audio_in_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                # Drive the HUD waveform and the avatar's mouth from OPERO's
                # own voice. The batch is up to 200 ms long, so we hand over a
                # *schedule* of 20 ms viseme frames instead of a single averaged
                # level and let the HUD play it out in step with the audio.
                try:
                    pcm = np.frombuffer(bytes(batch), dtype=np.int16)
                    hop = _VIS_HOP / RECEIVE_SAMPLE_RATE
                    frames = _pcm_visemes(pcm, sr=RECEIVE_SAMPLE_RATE)
                    # When does this batch become audible? The stream was
                    # started at launch and its callback has been pulling
                    # silence ever since, so the first bytes of a reply reach
                    # the speaker about one callback period later — NOT one
                    # buffer later. `stream.latency` reports the buffer's
                    # capacity, which is how much can be queued ahead, and on
                    # Windows that is commonly 300-500 ms. Anchoring on it put
                    # the entire schedule a buffer late; that is the half second
                    # of lag, and it grew with whatever the device reported.
                    #
                    # After the anchor nothing needs measuring: the device
                    # consumes at exactly realtime, so each batch sounds one
                    # batch-duration after the one before it. The cursor is
                    # re-anchored only when it leaves the range physically
                    # possible — behind `now` means the device drained and this
                    # batch starts a fresh stretch of speech, while further
                    # ahead than the buffer can hold means it has drifted.
                    now = time.time()
                    horizon = self._out_latency + _CURSOR_SLACK
                    if not (now <= self._play_cursor <= now + horizon):
                        self._play_cursor = now + _FIRST_SOUND
                    at = self._play_cursor
                    # Advance by the batch's own duration whether or not it
                    # yielded frames, so a block too short to analyse cannot
                    # shift everything after it out of step with the audio.
                    self._play_cursor += pcm.size / RECEIVE_SAMPLE_RATE
                    if frames:
                        frames = self._visemes.frames(frames, hop)
                        self.ui.push_visemes(frames, hop, at)
                        # Barge-in needs to know what we are playing, not just
                        # how loud: the guard subtracts this from the microphone.
                        self._out_level = max(f[0] for f in frames)
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE,
                                               self._out_level)
                    else:
                        lvl = _pcm_level(pcm)
                        self.ui.set_audio_level(lvl)
                        self._out_level = lvl
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE, lvl)
                except Exception as e:
                    log.debug("{}", e)

                try:
                    await asyncio.to_thread(stream.write, bytes(batch))
                except (RuntimeError, asyncio.CancelledError):
                    break   # executor shutting down — exit cleanly
        except Exception as e:
            log.error(f"[OPERO] ❌ Play: {e}")
            raise
        finally:
            self.set_speaking(False)
            stream.stop()
            stream.close()

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 — instant greeting (no tools) → speech starts in <1s
          Phase 2 — news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        await asyncio.sleep(0.3)
        if not self.session:
            return

        # ── Phase 1: instant greeting ─────────────────────────────────────────
        # The briefing fires before the user has said anything, so the
        # remembered language is the only signal there is. It is a starting
        # point, not a setting: the moment they reply, their language wins.
        lang_clause = (f" Speak this greeting in {lang}, then follow the "
                       f"user's own language from their first reply onward."
                       if lang else "")
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available — pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"Greet the user warmly, mention it is {time_str}, and say you are fetching today's news now.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        await self.session.send_client_content(
            turns={"role": "user", "parts": [{"text": p1}]},
            turn_complete=True,
        )
        log.info("[OPERO] Briefing phase 1 (greeting) sent.")

        # ── Phase 2: fire as soon as Phase 1 audio is done ───────────────────
        async def _deliver_news():
            try:
                lang_str = (f" Speak in {lang} unless the user has since "
                            f"spoken another language, in which case use theirs."
                            if lang else "")

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel — whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future)
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError as e:
                        log.debug("{}", e)

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                try:
                    news_text = await asyncio.wait_for(news_done, timeout=8.0)
                except Exception as e:
                    self.ui.write_log(f"SYS: News fetch timed out/failed: {e!r}")
                    news_text = ""

                if not self.session:
                    return

                failed = (not news_text) or news_text.startswith(
                    ("No news found", "Search failed", "Please provide")
                )
                if not failed:
                    # Show on UI content panel immediately
                    self.ui.show_content("NEWS — top world news today", news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's top news headlines:\n{news_text}\n\n"
                        "Pick ONE headline, summarise it in one sentence, then say the full list "
                        f"is displayed on screen. Do not call any tools.{lang_str}"
                    )
                else:
                    self.ui.write_log(
                        f"SYS: News unavailable — backend returned: {news_text[:120]!r}"
                    )
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{lang_str}"
                    )

                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": p2}]},
                    turn_complete=True,
                )
                log.info("[OPERO] Briefing phase 2 (news) sent.")
            except Exception as e:
                log.error(f"[Briefing] Phase 2 error: {e}")
                log.info(f"[OPERO] Briefing phase 2 failed: {e}")
                self.ui.write_log("SYS: Could not fetch the news for the briefing.")

        asyncio.create_task(_deliver_news())

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json."""
        log = self._session_log
        if len(log) < 3:          # need at least one exchange to be worth saving
            return
        self._session_log = []    # reset immediately so the next session starts clean

        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-2 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from core import gemini
            summary = await asyncio.to_thread(
                gemini.text, prompt, gemini.SMART, None, 30_000,
            )
            if summary:
                save_session_summary(summary, lang)
        except Exception as e:
            log.warning(f"[Memory] ⚠️ Session summary failed: {e}")

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert or not self.session or not self._awake:
                continue
            # Don't interrupt an active conversation
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or (time.monotonic() - self._last_user_speech) < 10:
                continue
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": alert}]},
                    turn_complete=True,
                )
            except Exception as e:
                log.warning(f"[Monitor] ⚠️ Could not send alert: {e}")

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session and self._awake:
                # Don't interrupt if user spoke recently or OPERO is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            log.info("[OPERO] Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        log.warning(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session or not self._awake:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                log.info("[OPERO] Proactive check-in.")
            except Exception as e:
                log.warning(f"[Proactive] ⚠️ {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull as e:
                    log.debug("{}", e)

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    # A remote command is deliberate control and the phone user
                    # has no desktop WAKE button — so it wakes OPERO if asleep.
                    if self._wake_enabled and not self._awake:
                        self.wake(reason="remote command")
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": text}]},
                        turn_complete=True,
                    )
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    log.info(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError as e:
                log.debug("{}", e)
            except Exception as e:
                log.error(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()
        self._reconnect_event = asyncio.Event()

        # The bridge runs independently of the Live session, so an incoming
        # call can still be shown while Gemini reconnects.
        self._start_whatsapp_calls()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show = self.ui.show_confirm,
            hide = self.ui.hide_confirm,
            log  = self.ui.write_log,
        )
        set_trim_notifier(self.ui.write_log)

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)

        # Enumerate audio devices off-thread. The settings drawer must never pay
        # for host-API enumeration on the Qt thread.
        audio_devices.prefetch()

        self.ui.on_voice_engine_change = self._on_voice_engine_change

        while True:
            voice_engine = get_voice_engine()
            if voice_engine == "assemblyai":
                from core.assemblyai_voice import AssemblyAIVoice
                error = AssemblyAIVoice.validate_configuration()
                if error:
                    self.ui.write_log(f"ERR: {error} Staying on OPERO voice.")
                    save_voice_engine("opero")
                    self.ui._voice_engine = "opero"
                    self.ui._refresh_voice_engine_btn()
                    continue
                self.ui.write_log("SYS: Voice engine → AssemblyAI (streaming STT).")
            await self._run_gemini_live(voice_engine)

    async def _run_gemini_live(self, voice_engine: str = "opero"):
        """Gemini Live brain/output with either native or AssemblyAI microphone input."""
        # Dashboard is process-scoped, not provider-scoped. A voice switch must
        # not start another server or orphan another command relay.
        if not self._background_services_started:
            self._background_services_started = True
            try:
                from dashboard.server import DashboardServer
                self._dashboard = DashboardServer()
                self._dashboard.set_connect_callback(self._on_phone_connected)
                asyncio.create_task(self._dashboard.serve())
                asyncio.create_task(self._process_dashboard_commands())
            except Exception as e:
                log.info(f"[Dashboard] Disabled: {e}")
                self._dashboard = None

        while True:
            try:
                log.info("[OPERO] Connecting...")
                self.ui.set_state("THINKING")
                _resumed_with = self._resume_handle is not None
                config = self._build_config()

                # Fresh client on every reconnect — avoids stale HTTP session state
                # v1alpha carries proactive audio; if it gets rejected we fall
                # back to v1beta.
                client = genai.Client(
                    api_key=_get_api_key(),
                    http_options={"api_version": "v1alpha" if self._enhanced_live else "v1beta"}
                )

                async with (
                    client.aio.live.connect(model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._mic_streaming   = False   # new session: no flush owed yet
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False

                    log.info("[OPERO] Connected.")
                    if _resumed_with:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected — conversation restored.")

                    # Wake word: if enabled, come up ASLEEP (mic gated, silent)
                    # until the user says "Hey opero" or taps wake in the UI.
                    if self._wake_enabled:
                        self._ensure_wake_detector()
                        self._awake = False
                        self.ui.set_state("SLEEPING")
                        self.ui.write_log("SYS: OPERO online — sleeping. Say 'Hey opero' to wake me.")
                    else:
                        self._awake = True
                        self.ui.set_state("LISTENING")
                        self.ui.write_log("SYS: OPERO online.")

                    # A pending voice-profile switch speaks first: the sentence
                    # is only true once THIS session carries the new voice, so
                    # it is spoken by the voice it announces.
                    if self._pending_voice_first:
                        first = self._pending_voice_first
                        self._pending_voice_first = ""
                        log.info("[VOICE] session_reconfigured=true")
                        self.speak(first)

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    self._reconnect_event.clear()  # ignore requests from before this session
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._send_realtime())
                    if voice_engine == "assemblyai":
                        from core.assemblyai_voice import AssemblyAIVoice
                        self._voice_generation += 1
                        self._assemblyai_engine = AssemblyAIVoice(
                            self, self._voice_generation, self._submit_assemblyai_transcript,
                        )
                        tg.create_task(self._run_assemblyai_input(
                            self._assemblyai_engine, self._voice_generation,
                        ))
                    else:
                        tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_sleep_watch())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Morning briefing — fires once per process launch (if enabled).
                    # Skipped in wake-word mode: it comes up asleep, and a briefing
                    # would mean talking while "asleep".
                    if not self._briefing_sent and get_brief_enabled() and self._awake:
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                # A cancelled supervisor must actually stop. This handler used
                # to catch CancelledError, classify it as a network fault and
                # reconnect — so nothing that awaited this task (shutdown, a
                # voice-engine switch, the app closing) could ever end it, and
                # the session kept running with no one left to read its output.
                if isinstance(e, asyncio.CancelledError):
                    raise
                if _is_reconnect_signal(e):
                    log.info("[OPERO] Voluntary reconnect requested.")
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = None
                    # If the voice engine was changed, return to the outer
                    # run() loop so it re-reads the config and picks the
                    # new engine. Otherwise stay in the inner reconnect loop.
                    if getattr(self, '_voice_engine_reconnect', False):
                        self._voice_engine_reconnect = False
                        return
                    self._conn_backoff = 0
                    continue

                # Gemini can close a Live socket cleanly (websocket 1000).
                # google-genai surfaces it as an APIError inside a TaskGroup;
                # reconnect it without treating it as a crash.
                if is_clean_live_close(e):
                    log.info("[OPERO] Live session closed normally — reconnecting.")
                    self.ui.write_log("SYS: Live session refreshed — reconnecting.")
                    self._conn_backoff = 1
                    continue
                # A resumption handle the server will not accept — expired, or
                # belonging to a session it has since dropped. Without this, the
                # same dead handle would be replayed on every retry and the
                # assistant would never come back at all: the feature meant to
                # survive a reconnect would be the thing preventing one. Drop it
                # once and let the next attempt start clean.
                if _resumed_with and (
                    "resum" in str(e).lower()
                    or "handle" in str(e).lower()
                    or "INVALID_ARGUMENT" in str(e)
                    or "NOT_FOUND" in str(e)
                ):
                    log.info("[OPERO] 🔗 Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation — starting fresh.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                err_str = str(e)
                log.info(f"[OPERO] Error ({type(e).__name__}): {e}")
                traceback.print_exc()

                # Turn-taking / media / thinking knobs rejected by the server
                # (preview API drift) — drop them first, because they are the
                # newest fields and the cheapest to lose. Proactive audio is
                # tried again on the next pass if the error persists.
                if self._tuned_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                    or "realtime_input" in err_str.lower()
                    or "media_resolution" in err_str.lower()
                    or "thinking" in err_str.lower()
                ):
                    self._tuned_live = False
                    log.info("[OPERO] Live tuning rejected — reconnecting without it.")
                    continue

                # Proactive audio rejected by the server (preview API drift) —
                # drop it and reconnect with the plain config.
                if self._enhanced_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self.ui.write_log(
                        "SYS: Proactive audio unavailable — reconnecting without it."
                    )
                    continue

                # Invalid API key — stop hammering the API, prompt re-configuration
                if _is_api_key_error(err_str):
                    self.ui.write_log("ERR: API key invalid — please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    log.info("[OPERO] New API key saved — reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors — log clearly and back off
                is_net_err = any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.write_log(
                        f"NET: Connection failed — retrying in {_conn_backoff}s. "
                        "(a VPN may be required)"
                    )
                else:
                    self._conn_backoff = 3
            finally:
                if self._assemblyai_engine is not None:
                    self._assemblyai_engine.stop()
                    self._assemblyai_engine = None
                self.session = None
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            log.info(f"[OPERO] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def main():
    sentry.mark_boot_start()
    ui = OperaUI("face.png")

    def runner():
        ui.wait_for_api_key()
        opero = OperaLive(ui)
        _shutdown.register("stop_listening", lambda: setattr(opero, '_stop', True))
        _shutdown.register("close_session", lambda: opero.shutdown())
        try:
            sentry.mark_boot_success()
            asyncio.run(opero.run())
        except KeyboardInterrupt:
            log.info("\n🔴 Shutting down...")
        except Exception:
            import sys
            sentry.record_crash(sys.exc_info())
            log.exception("Fatal error in OperaLive runner")
        finally:
            _shutdown.run()

    def _signal_handler(sig, frame):
        log.info("Shutdown signal received — cleaning up...")
        _shutdown.run()
        sys.exit(0)

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)
    atexit.register(_shutdown.run)

    threading.Thread(target=runner, daemon=True).start()
    ui.root.mainloop()

if __name__ == "__main__":
    main()
