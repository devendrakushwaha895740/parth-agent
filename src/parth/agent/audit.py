import json
import sqlite3
import time
from pathlib import Path
from typing import Any


class SQLiteAuditStore:
    def __init__(self, database_path: str):
        self.database_path = database_path
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(database_path) as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    args_summary TEXT NOT NULL,
                    result_status TEXT NOT NULL,
                    latency_ms INTEGER NOT NULL,
                    model_role TEXT NOT NULL,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    created_at REAL NOT NULL
                )"""
            )

    def record(
        self, tenant_id: str, user_id: str, session_id: str, tool: str,
        args: dict[str, Any], result_status: str, latency_ms: int,
        model_role: str, input_tokens: int | None = None, output_tokens: int | None = None,
    ) -> None:
        summary = json.dumps(
            {key: ("<redacted>" if key not in {"ref", "direction", "timeout"} else value) for key, value in args.items()},
            ensure_ascii=True,
        )[:500]
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """INSERT INTO audit
                (tenant_id,user_id,session_id,tool,args_summary,result_status,latency_ms,model_role,input_tokens,output_tokens,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (tenant_id, user_id, session_id, tool, summary, result_status, latency_ms, model_role, input_tokens, output_tokens, time.time()),
            )
