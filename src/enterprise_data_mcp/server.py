from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable, Dict, List, Optional

from enterprise_data_mcp.models import AccessRole
from enterprise_data_mcp.security import ROLE_POLICIES
from enterprise_data_mcp.workflow import EnterpriseDataAgent

ENTERPRISE_MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "discover_schema",
        "description": (
            "Discover accessible enterprise database tables, columns, data types, primary keys, "
            "foreign keys, row counts, and masked PII columns for the caller's role."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "role": {
                    "type": "string",
                    "enum": [r.value for r in AccessRole],
                    "default": "analyst",
                    "description": "RBAC access role governing visible tables and columns.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "retrieve_structured_data",
        "description": (
            "Retrieve structured records from an authorized enterprise table using Pydantic-validated "
            "column projections, parameterized filters, sorting, and row limits."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "table": {"type": "string", "description": "Authorized table name."},
                "columns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional subset of non-sensitive columns to return.",
                },
                "filters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "column": {"type": "string"},
                            "operator": {
                                "type": "string",
                                "enum": ["eq", "neq", "gt", "gte", "lt", "lte", "in", "like"],
                            },
                            "value": {},
                        },
                        "required": ["column", "value"],
                    },
                },
                "order_by": {"type": "string"},
                "order_desc": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 50},
                "role": {"type": "string", "enum": [r.value for r in AccessRole], "default": "analyst"},
            },
            "required": ["table"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_parameterized_sql",
        "description": (
            "Execute a single read-only, parameterized SELECT (or WITH ... SELECT) query against PostgreSQL "
            "or local SQLite mirror. Rejects DDL/DML, comments, multi-statements, and restricted tables/columns."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "Parameterized SELECT SQL query using %s or %(name)s."},
                "params": {"description": "List or object of bound SQL parameter values.", "default": []},
                "limit": {"type": "integer", "default": 100},
                "role": {"type": "string", "enum": [r.value for r in AccessRole], "default": "analyst"},
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "summarize_business_data",
        "description": (
            "Aggregate and summarize business metrics (sum, avg, min, max) across a table, optionally grouped by a dimension."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "table": {"type": "string"},
                "group_by": {"type": "string"},
                "metric_columns": {"type": "array", "items": {"type": "string"}},
                "filters": {"type": "array", "items": {"type": "object"}, "default": []},
                "limit": {"type": "integer", "default": 25},
                "role": {"type": "string", "enum": [r.value for r in AccessRole], "default": "analyst"},
            },
            "required": ["table", "metric_columns"],
            "additionalProperties": False,
        },
    },
    {
        "name": "detect_data_anomalies",
        "description": (
            "Identify statistical anomalies (spikes, drops, IQR outliers, z-score deviations) in numeric enterprise "
            "metrics from a table or inline retrieved rows."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "table": {"type": "string"},
                "metric_column": {"type": "string"},
                "dimension_column": {"type": "string"},
                "rows": {"type": "array", "items": {"type": "object"}},
                "filters": {"type": "array", "items": {"type": "object"}, "default": []},
                "z_threshold": {"type": "number", "default": 1.8},
                "role": {"type": "string", "enum": [r.value for r in AccessRole], "default": "analyst"},
            },
            "required": ["metric_column", "dimension_column"],
            "additionalProperties": False,
        },
    },
    {
        "name": "answer_business_question",
        "description": (
            "End-to-end NL-to-SQL intelligence workflow: discovers schema, translates a natural-language business "
            "question into a parameterized SELECT query, executes it safely, runs anomaly detection, and returns "
            "AI-generated executive insights."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Plain-English business question."},
                "role": {"type": "string", "enum": [r.value for r in AccessRole], "default": "analyst"},
                "include_anomalies": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 100},
            },
            "required": ["question"],
            "additionalProperties": False,
        },
    },
]

ENTERPRISE_MCP_RESOURCES: List[Dict[str, Any]] = [
    {
        "uri": "db://schema/catalog",
        "name": "Enterprise Database Schema Catalog",
        "description": "Live schema catalog of accessible PostgreSQL/SQLite tables, columns, and foreign keys.",
        "mimeType": "application/json",
    },
    {
        "uri": "db://policies/access-control",
        "name": "RBAC & SQL Guardrail Policies",
        "description": "Role-based table allowlists, blocked sensitive columns, row caps, and timeout limits.",
        "mimeType": "application/json",
    },
    {
        "uri": "db://audit/summary",
        "name": "Enterprise Audit Log Summary",
        "description": "Summary of recent database queries, denied access attempts, and latency metrics.",
        "mimeType": "application/json",
    },
]

ENTERPRISE_MCP_PROMPTS: List[Dict[str, Any]] = [
    {
        "name": "nl_to_sql_planner",
        "description": "Prompt template for converting a business question into a parameterized SELECT query.",
        "arguments": [
            {"name": "question", "description": "Business question", "required": True},
            {"name": "schema_json", "description": "Output of discover_schema", "required": True},
        ],
    },
    {
        "name": "executive_anomaly_brief",
        "description": "Prompt template for turning anomaly findings into an executive summary.",
        "arguments": [
            {"name": "anomaly_json", "description": "Output of detect_data_anomalies", "required": True},
        ],
    },
]


class EnterpriseDataMCPServer:
    def __init__(self, agent: Optional[EnterpriseDataAgent] = None) -> None:
        self.agent = agent or EnterpriseDataAgent()
        self.tool_suite = self.agent.tools
        self._dispatch_map: Dict[str, Callable[..., Dict[str, Any]]] = {
            "discover_schema": self.tool_suite.discover_schema,
            "retrieve_structured_data": self.tool_suite.retrieve_structured_data,
            "run_parameterized_sql": self.tool_suite.run_parameterized_sql,
            "summarize_business_data": self.tool_suite.summarize_business_data,
            "detect_data_anomalies": self.tool_suite.detect_data_anomalies,
            "answer_business_question": self.agent.answer_business_question,
        }

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if name not in self._dispatch_map:
            return {
                "status": "error",
                "error_code": "UNKNOWN_TOOL",
                "message": f"Unknown tool '{name}'.",
                "suggestion": f"Available tools: {', '.join(self._dispatch_map.keys())}.",
            }
        args = dict(arguments or {})
        try:
            return self._dispatch_map[name](**args)
        except TypeError as exc:
            return {
                "status": "error",
                "error_code": "INVALID_TOOL_ARGUMENTS",
                "message": f"Invalid arguments for '{name}': {exc}",
            }
        except Exception as exc:
            return {
                "status": "error",
                "error_code": "INTERNAL_TOOL_ERROR",
                "message": str(exc),
            }

    def read_resource(self, uri: str) -> Dict[str, Any]:
        if uri == "db://schema/catalog":
            return self.tool_suite.discover_schema(role="analyst")
        if uri == "db://policies/access-control":
            return {
                "roles": {role.value: policy.model_dump() for role, policy in ROLE_POLICIES.items()},
                "sql_policy": "Single read-only SELECT / WITH statements only; DDL/DML and comments rejected.",
            }
        if uri == "db://audit/summary":
            return self.agent.audit.get_summary()
        raise ValueError(f"Unknown enterprise MCP resource URI: '{uri}'")

    @staticmethod
    def get_prompt(name: str, arguments: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        args = arguments or {}
        if name == "nl_to_sql_planner":
            return {
                "description": "Translate a business question into a parameterized SELECT query.",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                f"Question: {args.get('question', '')}\n"
                                f"Schema: {args.get('schema_json', '{}')}\n\n"
                                "Rules: Use only SELECT queries with %s parameters, never access blocked PII columns."
                            ),
                        },
                    }
                ],
            }
        if name == "executive_anomaly_brief":
            return {
                "description": "Summarize detected statistical anomalies into executive insights.",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": f"Write a concise executive summary for these anomalies:\n{args.get('anomaly_json', '{}')}",
                        },
                    }
                ],
            }
        raise ValueError(f"Unknown enterprise MCP prompt: '{name}'")

    def handle_jsonrpc_message(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        req_id = request.get("id")
        method = str(request.get("method", ""))
        params = request.get("params") or {}

        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"subscribe": False, "listChanged": False},
                            "prompts": {"listChanged": False},
                        },
                        "serverInfo": {
                            "name": "enterprise-data-mcp",
                            "version": "0.2.0",
                        },
                    },
                }

            if method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": ENTERPRISE_MCP_TOOLS}}

            if method == "tools/call":
                tool_name = str(params.get("name", ""))
                tool_args = params.get("arguments") or {}
                res = self.call_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "structuredContent": res,
                        "isError": res.get("status") == "error",
                    },
                }

            if method == "resources/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": ENTERPRISE_MCP_RESOURCES}}

            if method == "resources/read":
                uri = str(params.get("uri", ""))
                payload = self.read_resource(uri)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "application/json",
                                "text": json.dumps(payload, ensure_ascii=False, indent=2),
                            }
                        ]
                    },
                }

            if method == "prompts/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": ENTERPRISE_MCP_PROMPTS}}

            if method == "prompts/get":
                p_name = str(params.get("name", ""))
                p_args = params.get("arguments") or {}
                return {"jsonrpc": "2.0", "id": req_id, "result": self.get_prompt(p_name, p_args)}

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: '{method}'"},
            }
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}

    def run_stdio(self) -> None:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
                continue
            resp = self.handle_jsonrpc_message(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

    def handle_http_request(
        self,
        method: str,
        path: str,
        headers: Dict[str, str],
        body: str = "",
        expected_token: Optional[str] = None,
    ) -> tuple[int, Dict[str, str], bytes]:
        if expected_token:
            auth_val = headers.get("Authorization") or headers.get("authorization") or ""
            if auth_val != f"Bearer {expected_token}":
                return 401, {"Content-Type": "application/json"}, b'{"error": "Unauthorized"}'

        if method.upper() == "GET":
            if path in ("/health", "/mcp"):
                info = {"status": "ok", "server": "enterprise-data-mcp", "backend": self.agent.backend.backend_name}
                return 200, {"Content-Type": "application/json"}, json.dumps(info).encode("utf-8")
            return 404, {"Content-Type": "application/json"}, b'{"error": "Not found"}'

        if method.upper() == "POST":
            try:
                req_obj = json.loads(body)
                resp_obj = self.handle_jsonrpc_message(req_obj)
                if resp_obj is None:
                    return 202, {}, b""
                data = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")
                return 200, {"Content-Type": "application/json", "Content-Length": str(len(data))}, data
            except Exception as exc:
                err = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}).encode("utf-8")
                return 400, {"Content-Type": "application/json"}, err

        return 405, {"Content-Type": "application/json"}, b'{"error": "Method not allowed"}'

    def run_http(self, host: str = "127.0.0.1", port: int = 8001, auth_token: Optional[str] = None) -> None:
        server_ref = self
        expected_token = auth_token or os.environ.get("ENTERPRISE_MCP_AUTH_TOKEN")

        class EnterpriseHTTPHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                hdrs = {k: v for k, v in self.headers.items()}
                code, resp_hdrs, data = server_ref.handle_http_request("GET", self.path, hdrs, expected_token=expected_token)
                self.send_response(code)
                for hk, hv in resp_hdrs.items():
                    self.send_header(hk, hv)
                self.end_headers()
                if data:
                    self.wfile.write(data)

            def do_POST(self) -> None:
                hdrs = {k: v for k, v in self.headers.items()}
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length).decode("utf-8")
                code, resp_hdrs, data = server_ref.handle_http_request(
                    "POST", self.path, hdrs, body=raw_body, expected_token=expected_token
                )
                self.send_response(code)
                for hk, hv in resp_hdrs.items():
                    self.send_header(hk, hv)
                self.end_headers()
                if data:
                    self.wfile.write(data)

        httpd = HTTPServer((host, port), EnterpriseHTTPHandler)
        print(f"Listening on http://{host}:{port}", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
