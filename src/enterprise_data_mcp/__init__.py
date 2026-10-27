from __future__ import annotations

from typing import Any

__all__ = [
    "EnterpriseDataMCPServer",
    "EnterpriseDataToolSuite",
    "EnterpriseDataAgent",
]


def __getattr__(name: str) -> Any:
    if name == "EnterpriseDataMCPServer":
        from enterprise_data_mcp.server import EnterpriseDataMCPServer

        return EnterpriseDataMCPServer
    if name == "EnterpriseDataToolSuite":
        from enterprise_data_mcp.tools import EnterpriseDataToolSuite

        return EnterpriseDataToolSuite
    if name == "EnterpriseDataAgent":
        from enterprise_data_mcp.workflow import EnterpriseDataAgent

        return EnterpriseDataAgent
    raise AttributeError(f"module 'enterprise_data_mcp' has no attribute {name!r}")
