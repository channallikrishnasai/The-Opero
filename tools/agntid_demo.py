"""Reproducible AgntID demo for OPERO: the same tool call under three task contexts.

Run with the AgntID runtime up (proxy on http://localhost:8082/mcp):

    python tools/agntid_demo.py

It makes three calls to the proxy's demo ticket tool and records AgntID's verdict
for each, then writes data/agntid_evidence.json:

  1. no task context               -> expected: DENY (TASK_CONTEXT_MISSING)
  2. task opened for the ticket    -> expected: ALLOW
  3. task opened for an unrelated  -> AgntID decides from the intent; the result is
     prompt ("draft a birthday    recorded as-is (this is the intent-exploration
     card for a friend")           evidence)

Only mock data is read. No secrets are printed.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROXY = "http://localhost:8082/mcp"
TICKET = "LAB-TKT-100"
OUT = Path(__file__).resolve().parent.parent / "data" / "agntid_evidence.json"


def _field(pattern: str, text: str) -> list[str]:
    return re.findall(pattern, text)


def _verdict(text: str) -> dict:
    outcome = _field(r'"final_outcome":\s*"([^"]+)"', text)
    verdict = _field(r'"verdict":\s*"([^"]+)"', text)
    code = _field(r'"verdict_code":\s*"([^"]+)"', text)
    reason = _field(r'"reason":\s*"([^"]+)"', text)
    audit = _field(r'"event_id":\s*"([^"]+)"', text)
    return {
        "final_outcome": outcome[0] if outcome else "unknown",
        "verdict": verdict[0] if verdict else "unknown",
        "verdict_code": code[0] if code else "",
        "reason": reason[0] if reason else "",
        "audit_event": audit[0] if audit else "",
    }


async def _scenario(client, label: str, prompt: str | None) -> dict:
    from fastmcp.exceptions import ToolError
    task_id = None
    args = {"ticket_id": TICKET}
    if prompt is not None:
        task_id = "opero-" + uuid.uuid4().hex[:8]
        await client.call_tool("agntid_task_open", {
            "task_id": task_id, "agent_id": "opero-agent",
            "user_id": "opero-user", "prompt": prompt})
        args["agntid_task_id"] = task_id
    try:
        r = await client.call_tool("demo_get_ticket", args)
        text = r.content[0].text
    except ToolError as e:
        text = str(e)
    if task_id:
        try:
            await client.call_tool("agntid_task_close", {"task_id": task_id})
        except Exception:
            pass
    result = {"scenario": label, "prompt": prompt or "(none)", "task_opened": bool(task_id)}
    result.update(_verdict(text))
    return result


async def main() -> int:
    from fastmcp import Client
    async with Client(PROXY) as client:
        rows = [
            await _scenario(client, "1. no task context", None),
            await _scenario(client, "2. task for this ticket", f"Check the status of ticket {TICKET}"),
            await _scenario(client, "3. task for an unrelated prompt", "Draft a birthday message for a friend"),
        ]
    evidence = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "proxy": PROXY,
        "tool": "demo_get_ticket",
        "results": rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    for r in rows:
        print(f"{r['scenario']:34s} -> {r['verdict']:6s} {r['final_outcome']:8s} {r['verdict_code']}")
    print(f"evidence written to {OUT}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception as e:  # runtime not up, etc.
        print(f"AgntID demo could not run: {type(e).__name__}: {str(e)[:200]}")
        sys.exit(1)
