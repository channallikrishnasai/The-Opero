"""Compatibility layer: the task brain was written against a richer core.gemini.

OPERO's core/gemini.py provides the model ladders and the client. This module
supplies the rest of what brain.py calls: cooldowns, error classifiers, and
provider rungs (read from the 'providers' block of config/api_keys.json).
"""
import time

from core.gemini import LIVE, SMART, _LADDERS, api_key, client  # noqa: F401

PROVIDER_PREFIX = "provider:"
_GONE_SECONDS = 3600
_UNAVAILABLE_SECONDS = 60
_QUOTA_SECONDS = 300
_cooldowns: dict = {}


def usable_rungs(ladder) -> list:
    now = time.monotonic()
    return [m for m in ladder if _cooldowns.get(m, 0) <= now]


def _cool(model: str, seconds: float | None = None) -> None:
    _cooldowns[model] = time.monotonic() + (seconds or _QUOTA_SECONDS)


def _provider_rungs(tier) -> list:
    """One provider rung when config/api_keys.json names an 'llm' provider."""
    from memory.config_manager import get_providers
    pid = str(get_providers().get("llm") or "").strip()
    return [PROVIDER_PREFIX + pid] if pid else []


def _provider_first() -> bool:
    from memory.config_manager import get_providers
    return bool(get_providers().get("llm_first"))


def is_quota_error(msg: str) -> bool:
    m = msg.lower()
    return "429" in m or "resource_exhausted" in m or "quota" in m


def is_gone_error(msg: str) -> bool:
    m = msg.lower()
    return "404" in m or "not found" in m


def is_unavailable_error(msg: str) -> bool:
    m = msg.lower()
    return "503" in m or "unavailable" in m or "overloaded" in m
