"""Voice-profile commands: local classification, persistence, wire config.

No API key, no microphone, no Gemini connection — the point is that these
utterances never reach the model, and that the config handed to the Live
session carries the selected profile's voice_name.
"""
import pytest

import main
from core.voice_profiles import (
    active_profile, active_profile_id, classify_voice_command,
    set_active_profile, strip_voice_clause,
)

FEMALE = [
    "switch to female voice",
    "use female voice",
    "speak in a female voice",
    "talk in a female voice",
    "change to female voice",
    "use a woman's voice",
    "speak like a woman",
    "Speaking in female voice.",
]
MALE = [
    "switch to male voice",
    "use male voice",
    "speak in a male voice",
    "talk in a male voice",
    "change to male voice",
    "use a man's voice",
    "speak like a man",
]
DEFAULT = [
    "use default voice",
    "switch to default voice",
    "reset voice",
    "normal voice",
]
LANGUAGE = [
    "Speak Tamil",
    "Speak English",
    "Talk in Hindi",
    "What is 2+2?",
    "Count from 1 to 500.",
]


@pytest.fixture(autouse=True)
def _restore_profile():
    prev = active_profile_id()
    yield
    set_active_profile(prev)


@pytest.mark.parametrize("text", FEMALE)
def test_female_voice_commands(text):
    assert classify_voice_command(text) == "female"


@pytest.mark.parametrize("text", MALE)
def test_male_voice_commands(text):
    assert classify_voice_command(text) == "male"


@pytest.mark.parametrize("text", DEFAULT)
def test_default_voice_commands(text):
    assert classify_voice_command(text) == "default"


@pytest.mark.parametrize("text", LANGUAGE)
def test_language_commands_are_not_voice_commands(text):
    assert classify_voice_command(text) is None


def test_language_plus_voice_is_both_not_either_alone():
    assert classify_voice_command("Speak English in a female voice") == "female"
    assert strip_voice_clause("Speak English in a female voice") == "Speak English"
    # A pure voice command leaves nothing behind for the model.
    assert strip_voice_clause("speak in a male voice") == ""


def test_stale_null_voice_names_are_repaired_on_import():
    # A registry file written with voice_name=None must not survive: the
    # session would silently use the server default while claiming Kore.
    from core import voice_profiles as vp
    vp._REGISTRY = {
        "_active": "female",
        "female": {"display_name": "Female", "voice_name": None},
        "male": {"display_name": "Male", "voice_name": None},
        "default": dict(vp.DEFAULT_PROFILES["default"]),
    }
    try:
        vp._initialise()                  # repairs the on-disk registry
        vp._REGISTRY = None               # reload the repaired file
        assert vp.get_profile("female")["voice_name"] == "Kore"
        assert vp.get_profile("male")["voice_name"] == "Puck"
    finally:
        vp._REGISTRY = None      # reload the real registry from disk


def test_set_active_profile_rejects_the_internal_key():
    assert set_active_profile("_active") is False
    assert set_active_profile("nope") is False


class _Reg:
    def get_tool_declarations(self):
        return []


class _BuildStub:
    """The minimum self _build_config() actually touches."""
    _action_registry = _Reg()
    _plugin_registry = _Reg()
    _resume_handle = None
    _enhanced_live = False
    _tuned_live = False
    _profile_voice_name = staticmethod(main.OperaLive._profile_voice_name)

    def _tuning_config(self):
        return {}


@pytest.mark.parametrize("pid,voice", [
    ("default", "Charon"),
    ("female", "Kore"),
    ("male", "Puck"),
])
def test_live_connect_config_carries_the_profile_voice(pid, voice):
    """The exact object handed to client.aio.live.connect must carry the name."""
    assert set_active_profile(pid)
    cfg = main.OperaLive._build_config(_BuildStub())
    got = cfg.speech_config.voice_config.prebuilt_voice_config.voice_name
    assert got == voice, f"{pid}: wire voice_name={got!r}, expected {voice!r}"
    assert got is not None


class _CmdStub:
    """Enough of OperaLive for handle_voice_command, with side effects recorded."""
    def __init__(self):
        self._is_speaking = False
        self.audio_in_queue = None
        self.session = None
        self._loop = None
        self.logs = []
        self.reconnects = []
        self.interrupts = 0
        self.spoken = []
        self.ui = type("UI", (), {"write_log": lambda _s, m: self.logs.append(m)})()

    def interrupt(self):
        self.interrupts += 1

    def request_reconnect(self, keep_context=True, reason=""):
        self.reconnects.append((keep_context, reason))

    def speak(self, text):
        self.spoken.append(text)
        return True


def test_voice_command_switches_profile_and_requests_reconnect():
    assert set_active_profile("default")
    stub = _CmdStub()
    assert main.OperaLive.handle_voice_command(stub, "switch to female voice") is True
    assert active_profile_id() == "female"
    assert active_profile()["voice_name"] == "Kore"
    # Voice is baked in at connect time — a rebuild is the only real switch.
    assert stub.reconnects == [(False, "voice profile")]
    assert 'Switched to the female voice.' in stub._pending_voice_first
    assert stub.interrupts == 0          # idle: nothing to cut


def test_language_clause_rides_to_the_new_session():
    assert set_active_profile("default")
    stub = _CmdStub()
    assert main.OperaLive.handle_voice_command(
        stub, "Speak Tamil in a female voice") is True
    # The language half must reach the NEW session, not the dying one.
    assert stub.spoken == []
    assert stub._pending_voice_first.startswith("Speak Tamil")


def test_voice_command_interrupts_live_speech_first():
    assert set_active_profile("default")
    stub = _CmdStub()
    stub._is_speaking = True
    assert main.OperaLive.handle_voice_command(stub, "use a man's voice") is True
    assert stub.interrupts == 1
    assert active_profile_id() == "male"


def test_same_profile_is_consumed_without_reconnecting():
    assert set_active_profile("female")
    stub = _CmdStub()
    assert main.OperaLive.handle_voice_command(stub, "use female voice") is True
    assert stub.reconnects == []


def test_non_voice_text_is_not_consumed():
    stub = _CmdStub()
    assert main.OperaLive.handle_voice_command(stub, "Speak Tamil") is False
    assert main.OperaLive.handle_voice_command(stub, "What is 2+2?") is False
    assert stub.reconnects == []
