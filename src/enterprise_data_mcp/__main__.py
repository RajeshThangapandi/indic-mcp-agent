from __future__ import annotations

import argparse
from pathlib import Path

from enterprise_data_mcp.audit import AuditLogger
from enterprise_data_mcp.db import create_default_backend
from enterprise_data_mcp.server import EnterpriseDataMCPServer
from enterprise_data_mcp.workflow import EnterpriseDataAgent


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="enterprise_data_mcp",
        description="Enterprise Data Intelligence MCP Server (PostgreSQL + SQLite mirror, Pydantic, NL-to-SQL, Anomaly Detection).",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "streamable-http"],
        default="stdio",
        help="MCP transport mode: 'stdio' (default) or 'http'/'streamable-http'.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--auth-token", default=None)
    parser.add_argument("--database-url", default=None, help="PostgreSQL DSN (falls back to DATABASE_URL or local SQLite demo).")
    parser.add_argument("--audit-log", default="./out/enterprise_audit.jsonl")
    args = parser.parse_args()

    backend = create_default_backend(dsn=args.database_url)
    audit = AuditLogger(Path(args.audit_log))
    agent = EnterpriseDataAgent(backend=backend, audit_logger=audit)
    server = EnterpriseDataMCPServer(agent=agent)

    if args.transport in ("http", "streamable-http"):
        server.run_http(host=args.host, port=args.port, auth_token=args.auth_token)
    else:
        server.run_stdio()


if __name__ == "__main__":
    main()
