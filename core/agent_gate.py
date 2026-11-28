"""Run routed OPERO tools through the AgntID MCP proxy.

One tool call = one AgntID task. AgntID decides allow/deny in the proxy; a
DenialResult stops the tool and its reason goes back to the model and the HUD.

OPERO_LOCAL_RULES controls what happens when the proxy is unreachable:
  fallback (default) -> run only tools in FALLBACK_ALLOW, locally; deny the rest
  off                -> deny every routed tool (fail closed)
Local rules never decide while the proxy is up.

Env: AGNTID_MCP_URL (default http://localhost:8082/mcp), AGNTID_ACCESS_TOKEN,
AGNTID_AGENT_ID (default "opero"), AGNTID_USER_ID (default "local-user").
"""

import asyncio
import json
import os
from dataclasses import dataclass

from core.logger import get_logger
from core.routed_tools import ROUTED_TOOLS

log = get_logger(__name__)

# Read-only tools that may run locally when the proxy is down.
FALLBACK_ALLOW = frozenset({"web_search", "weather", "system_status"})


@dataclass
class Outcome:
    ok: bool
    text: str
    source: str  # "agntid" | "fallback" | "denied" | "error"


def is_routed(name: str) -> bool:
    return name in ROUTED_TOOLS


def _local_rules_mode() -> str:
    return os.environ.get("OPERO_LOCAL_RULES", "fallback").strip().lower()


async def _fallback(name: str, args: dict) -> Outcome:
    """Proxy is down: run only read-only tools in fallback mode; deny the rest."""
    if _local_rules_mode() != "fallback" or name not in FALLBACK_ALLOW:
        return Outcome(False, f"AgntID is unreachable, so {name} is blocked.", "denied")
    try:
        out = await asyncio.to_thread(ROUTED_TOOLS[name], args)
    except Exception as exc:
        return Outcome(False, str(exc), "error")
    return Outcome(True, out if isinstance(out, str) else json.dumps(out, default=str), "fallback")


async def run_routed(name: str, args: dict, prompt: str) -> Outcome:
    """Execute a routed tool through AgntID. Returns an Outcome; never raises."""
    import agntid

    agent_id = os.environ.get("AGNTID_AGENT_ID", "opero")
    user_id = os.environ.get("AGNTID_USER_ID", "local-user")
    client = agntid.AgntidMCPClient(
        os.environ.get("AGNTID_MCP_URL", "http://localhost:8082/mcp"),
        access_token=os.environ.get("AGNTID_ACCESS_TOKEN") or None,
    )

    # Phase 1: proxy connection and task open. Any failure here means the proxy
    # is unavailable, so use the fallback path.
    try:
        await client.__aenter__()
    except Exception as exc:
        log.warning("[AgntID] proxy unreachable: %s", exc)
        return await _fallback(name, args)
    try:
        task_id = agntid.create_task(agent_id=agent_id, user_id=user_id, prompt=prompt)
        ok, msg = await agntid.send_task_open_checked(client, task_id, agent_id, user_id, prompt)
        if not ok:
            return Outcome(False, f"AgntID rejected the task: {msg}", "denied")
    except Exception as exc:
        log.warning("[AgntID] task open failed: %s", exc)
        await client.__aexit__(None, None, None)
        return await _fallback(name, args)

    # Phase 2: the tool call. task_context closes the task on exit, even on error.
    try:
        async with agntid.task_context(client, task_id):
            wrapped = agntid.wrap_client(client)
            wrapped.set_task_id(task_id)
            result = await wrapped.call_tool_async(name, args)
            if isinstance(result, agntid.DenialResult):
                return Outcome(False, result.message, "denied")
            text = result if isinstance(result, str) else json.dumps(result, default=str)
            return Outcome(True, text, "agntid")
    except Exception as exc:
        return Outcome(False, str(exc), "error")
    finally:
        await client.__aexit__(None, None, None)
