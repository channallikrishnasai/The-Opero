"""Gmail inbox: list and sort the inbox, and alert on new important mail.

Works on the OAuth Gmail service from actions/gmail.py (scope gmail.readonly).
Gmail's own labels drive the sorting: IMPORTANT, STARRED and UNREAD. Nothing is
changed in the mailbox; this module only reads.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Callable, Iterable

from core.logger import get_logger

log = get_logger(__name__)

_BASE = Path(__file__).resolve().parent.parent
SEEN_FILE = _BASE / "data" / "gmail_seen.json"
GROUPS = ("Important", "Starred", "Unread", "Other")


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    return {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in payload.get("headers", [])}


def _summary(service, message_id: str) -> dict[str, Any]:
    msg = service.users().messages().get(
        userId="me", id=message_id, format="metadata",
        metadataHeaders=["From", "Subject", "Date"]).execute()
    h = _headers(msg.get("payload", {}))
    return {
        "id": message_id,
        "from": h.get("from", ""),
        "subject": h.get("subject", "(no subject)"),
        "date": h.get("date", ""),
        "labels": set(msg.get("labelIds", [])),
        "snippet": msg.get("snippet", ""),
    }


def list_inbox(service, limit: int = 20) -> list[dict[str, Any]]:
    """The newest inbox messages, with their labels."""
    found = service.users().messages().list(userId="me", labelIds=["INBOX"], maxResults=limit).execute()
    return [_summary(service, item["id"]) for item in found.get("messages", [])]


def group(messages: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Sort messages into groups. A message appears once: the first group that fits wins."""
    out: dict[str, list[dict[str, Any]]] = {g: [] for g in GROUPS}
    for m in messages:
        labels = m["labels"]
        if "IMPORTANT" in labels:
            out["Important"].append(m)
        elif "STARRED" in labels:
            out["Starred"].append(m)
        elif "UNREAD" in labels:
            out["Unread"].append(m)
        else:
            out["Other"].append(m)
    return out


def format_groups(grouped: dict[str, list[dict[str, Any]]]) -> str:
    lines = []
    for name in GROUPS:
        items = grouped.get(name, [])
        if not items:
            continue
        lines.append(f"{name} ({len(items)}):")
        for m in items:
            lines.append(f"  {m['from']} | {m['subject']} | {m['date']}")
    return "\n".join(lines) if lines else "Your inbox is empty."


def important_unread(service, limit: int = 20) -> list[dict[str, Any]]:
    found = service.users().messages().list(
        userId="me", labelIds=["INBOX", "IMPORTANT", "UNREAD"], maxResults=limit).execute()
    return [_summary(service, item["id"]) for item in found.get("messages", [])]


def _load_seen() -> set[str]:
    try:
        return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _save_seen(ids: set[str]) -> None:
    SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    SEEN_FILE.write_text(json.dumps(sorted(ids)[-500:]), encoding="utf-8")


def new_important(service, seen: set[str]) -> list[dict[str, Any]]:
    """Important unread mail whose id has not been announced yet."""
    return [m for m in important_unread(service) if m["id"] not in seen]


class ImportantWatch:
    """Checks for new important mail every few minutes and tells the user once per message."""

    def __init__(self, service_factory: Callable[[], Any], notify: Callable[[str], None],
                 interval: float = 300.0):
        self._service_factory = service_factory
        self._notify = notify
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check_once(self) -> int:
        service = self._service_factory()
        if not SEEN_FILE.exists():
            # First run: remember the mail that is already there, so nothing old is announced.
            _save_seen({m["id"] for m in important_unread(service)})
            return 0
        seen = _load_seen()
        fresh = new_important(service, seen)
        for m in fresh:
            self._notify(f"Important email from {m['from']}: {m['subject']}")
            seen.add(m["id"])
        _save_seen(seen)
        return len(fresh)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check_once()
            except Exception as e:
                log.warning("[Gmail] important-mail check failed: %s", e)
            self._stop.wait(self._interval)

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="gmail-watch")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
