"""OPERO actions routed through the AgntID MCP proxy.

Keys are the tool names the model calls (see TOOL_DECLARATIONS / action files).
Each runner takes the model's args dict and returns text. The same runners
back the FastMCP server (core/opero_mcp_server.py) and the local fallback.
"""

import json


def _web_search(p: dict) -> str:
    from actions.web_search import web_search
    return web_search(parameters=p)


def _weather(p: dict) -> str:
    from actions.weather_report import get_live_weather
    return json.dumps(get_live_weather(p.get("city") or None), default=str)


def _system_status(p: dict) -> str:
    from actions.system_monitor import get_system_status
    return json.dumps(get_system_status(), default=str)


def _open_app(p: dict) -> str:
    from actions.open_app import open_app
    return open_app(parameters=p)


def _reminder(p: dict) -> str:
    from actions.reminder import reminder
    return reminder(parameters=p)


def _gmail(p: dict) -> str:
    from actions.gmail import execute
    return execute(p)


ROUTED_TOOLS = {
    "web_search": _web_search,
    "weather": _weather,
    "system_status": _system_status,
    "open_app": _open_app,
    "reminder": _reminder,
    "gmail": _gmail,
}
