from __future__ import annotations

import json
import pathlib
import re

from core.logger import get_logger

log = get_logger(__name__)

DEFAULT_PROFILES: dict[str, dict] = {
  "default": {
    "display_name": "Default",
    "provider": "gemini",
    "voice_name": "Charon",
    "language": "en-US",
    "style": "neutral"
  },
  "female": {
    "display_name": "Female",
    "provider": "gemini",
    "voice_name": "Kore",
    "language": "en-US",
    "style": "neutral"
  },
  "male": {
    "display_name": "Male",
    "provider": "gemini",
    "voice_name": "Puck",
    "language": "en-US",
    "style": "neutral"
  }
}

REGISTRY_PATH = pathlib.Path('core/voice_profiles.json')

# ── Local voice-command classifier ──────────────────────────────────────────
#
# "Switch to a female voice" is a command for THIS machine, not a question for
# the model: the model cannot change its own voice, so anything routed to it
# comes back as "I cannot change my voice" while the profile never moves.
#
# A profile phrase needs an action verb so ordinary prose that merely mentions
# a female voice is left alone — except the reset/default family, which is only
# ever an utterance when it is the whole sentence.
# ponytail: phrase matching, not intent parsing. Known ceiling: an utterance
# such as "don't use a female voice" still classifies as USE (earliest verb
# wins); upgrade path is a real intent model if that ever shows up in practice.

_ACTION = (r"(?:switch|change|set|use|speak|speaking|talk|talking|tell|give|"
           r"want|prefer|try|keep|put|make)")
_FILL = r"(?:\s+\w+){0,6}?"
# Words that are part of the voice phrase itself, not a leftover clause.
_VOICE_STOPWORDS = frozenset({
    "to", "in", "like", "with", "up", "a", "an", "the", "my", "our",
    "please", "now", "different", "another", "softer", "louder",
})

_VOICE_MATCHES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("female", re.compile(
        rf"\b(?P<action>{_ACTION})\b(?P<mid>{_FILL})\s+(?:a\s+)?"
        r"(?:female|woman'?s?)\s+voice\b"
        r"|\bspeak(?:ing)?\s+like\s+a\s+(?:woman|lady)\b",
        re.IGNORECASE)),
    ("male", re.compile(
        rf"\b(?P<action>{_ACTION})\b(?P<mid>{_FILL})\s+(?:a\s+)?"
        r"(?:male|man'?s?)\s+voice\b"
        r"|\bspeak(?:ing)?\s+like\s+a\s+(?:man|gentleman)\b",
        re.IGNORECASE)),
    ("default", re.compile(
        rf"\b(?P<action>{_ACTION})\b(?P<mid>{_FILL})\s+(?:the\s+)?"
        r"(?:default|normal|original|standard)\s+voice\b"
        r"|\b(?:default|normal|original|standard)\s+voice\b"
        r"|\breset\s+(?:the\s+|your\s+)?voice\b",
        re.IGNORECASE)),
)


def _voice_match(text: str) -> tuple[str, re.Match[str]] | None:
    """Earliest profile phrase in *text*: (profile_id, match), or None."""
    best: tuple[str, re.Match[str]] | None = None
    for pid, pat in _VOICE_MATCHES:
        m = pat.search(text or "")
        if m and (best is None or m.start() < best[1].start()):
            best = (pid, m)
    return best


def classify_voice_command(text: str) -> str | None:
    """Profile id for a spoken/typed voice command, else None.

    Language commands are NOT voice commands: "Speak Tamil" / "Speak English"
    match nothing here and stay with the model. "Speak English in a female
    voice" matches the voice half — see strip_voice_clause for the rest.
    """
    hit = _voice_match(text)
    return hit[0] if hit else None


def strip_voice_clause(text: str) -> str:
    """What is left of *text* once the voice-profile phrase is removed.

    "Speak English in a female voice" -> "Speak English": only the voice half
    is ours; the language half still belongs to the model.
    """
    hit = _voice_match(text)
    if not hit:
        return " ".join((text or "").split())
    m = hit[1]
    prefix, after = (text or "")[:m.start()], (text or "")[m.end():]
    mid = m.groupdict().get("mid")
    if mid is None:            # "speak like a woman" / bare "reset voice"
        return " ".join((prefix + " " + after).split())
    kept = [w for w in (t.strip(",.;:!?") for t in mid.split())
            if w and w.lower() not in _VOICE_STOPWORDS]
    if kept:
        parts = [prefix, m.group("action"), *kept, after]
    elif after.strip():
        parts = [prefix, after]
    else:
        return ""
    return " ".join(" ".join(parts).split())

def _load_registry() -> dict[str, dict]:
    base = dict(DEFAULT_PROFILES)
    if REGISTRY_PATH.is_file():
        try:
            with open(REGISTRY_PATH, encoding='utf-8') as f:
                data = json.load(f)
            base.update(data)
        except Exception as exc:
            log.debug('Failed to load voice profile registry: %s', exc)
    return base

def _save_registry(registry: dict[str, dict]) -> None:
    try:
        with open(REGISTRY_PATH, 'w', encoding='utf-8') as f:
            json.dump(registry, f, indent=2, sort_keys=True)
    except Exception as exc:
        log.debug('Failed to save voice profile registry: %s', exc)

_REGISTRY = None

def _get_registry() -> dict[str, dict]:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = _load_registry()
    return _REGISTRY

def list_profiles() -> list[str]:
    reg = _get_registry()
    return [
        p['display_name']
        for pid, p in reg.items()
        if isinstance(p, dict) and 'display_name' in p
    ]

def get_profile(id: str) -> dict | None:
    reg = _get_registry()
    return reg.get(id)

def get_default_profile() -> dict:
    return DEFAULT_PROFILES['default']

def set_active_profile(id: str) -> bool:
    reg = _get_registry()
    # `_active` lives in the same dict as the profiles — it must never be
    # selectable as one.
    if id == '_active' or not isinstance(reg.get(id), dict):
        return False
    reg['_active'] = id
    _save_registry(reg)
    return True


def active_profile_id() -> str:
    reg = _get_registry()
    pid = reg.get('_active', 'default')
    return pid if isinstance(reg.get(pid), dict) else 'default'


def active_profile() -> dict:
    reg = _get_registry()
    active_id = reg.get('_active', 'default')
    profile = reg.get(active_id)
    if profile is None:
        profile = DEFAULT_PROFILES['default']
        reg['_active'] = 'default'
        _save_registry(reg)
    return profile

def validate_profile(id: str, *, provider: str | None = None) -> bool:
    if id == '_active':
        return False
    profile = get_profile(id)
    if not isinstance(profile, dict):
        return False
    return provider is None or profile.get('provider') == provider

__all__ = [
    'list_profiles',
    'get_profile',
    'get_default_profile',
    'set_active_profile',
    'active_profile_id',
    'active_profile',
    'validate_profile',
    'classify_voice_command',
    'strip_voice_clause',
]

def _initialise() -> None:
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    registry = _load_registry()
    for pid, pdata in DEFAULT_PROFILES.items():
        cur = registry.get(pid)
        # A stale entry (voice_name=None, half-written file) must not survive:
        # the session would silently fall back to the picker voice and the
        # profile would claim a voice the wire is not using.
        if not isinstance(cur, dict) or not cur.get('voice_name'):
            registry[pid] = pdata
    if '_active' not in registry:
        registry['_active'] = 'default'
    _save_registry(registry)

_initialise()
