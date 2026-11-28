"""FastMCP server exposing OPERO's routed actions behind the AgntID proxy.

Run: python -m core.opero_mcp_server   (listens on OPERO_MCP_PORT, default 9000)
Then register it as an MCP tool server in the AgntID runtime (http://localhost:8080).
"""

import os

from fastmcp import FastMCP

from core.routed_tools import ROUTED_TOOLS

mcp = FastMCP("opero")


@mcp.tool
def web_search(query: str, mode: str = "search") -> str:
    """Search the web for a query."""
    return ROUTED_TOOLS["web_search"]({"query": query, "mode": mode})


@mcp.tool
def weather(city: str = "") -> str:
    """Get the current weather, optionally for a city."""
    return ROUTED_TOOLS["weather"]({"city": city})


@mcp.tool
def system_status() -> str:
    """Report CPU, RAM and related system metrics."""
    return ROUTED_TOOLS["system_status"]({})


@mcp.tool
def open_app(app_name: str) -> str:
    """Open an application on this computer."""
    return ROUTED_TOOLS["open_app"]({"app_name": app_name})


@mcp.tool
def reminder(message: str, date: str, time: str) -> str:
    """Set a reminder. date and time as the reminder action expects them."""
    return ROUTED_TOOLS["reminder"]({"message": message, "date": date, "time": time})


@mcp.tool
def gmail(action: str, to: str = "", subject: str = "", body: str = "", query: str = "") -> str:
    """Gmail actions: status, send, search, read. Policy on the AgntID side decides what is allowed."""
    return ROUTED_TOOLS["gmail"]({"action": action, "to": to, "subject": subject,
                                  "body": body, "query": query})


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=int(os.environ.get("OPERO_MCP_PORT", "9000")))
