import json
import sqlite3
from abc import ABC, abstractmethod
from pathlib import Path

from parth.playbooks.models import Playbook


class PlaybookStore(ABC):
    @abstractmethod
    def create(self, playbook: Playbook) -> None:
        raise NotImplementedError

    @abstractmethod
    def get(self, tenant_id: str, playbook_id: str, approved_only: bool = False) -> Playbook | None:
        raise NotImplementedError

    @abstractmethod
    def list(self, tenant_id: str, approved_only: bool = False) -> list[Playbook]:
        raise NotImplementedError

    @abstractmethod
    def update(self, playbook: Playbook) -> None:
        raise NotImplementedError

    @abstractmethod
    def delete(self, tenant_id: str, playbook_id: str) -> bool:
        raise NotImplementedError


class SQLitePlaybookStore(PlaybookStore):
    def __init__(self, database_path: str):
        self.database_path = database_path
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(database_path) as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS playbooks (
                    tenant_id TEXT NOT NULL,
                    playbook_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, playbook_id)
                )"""
            )

    def create(self, playbook: Playbook) -> None:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                "INSERT INTO playbooks(tenant_id,playbook_id,status,payload) VALUES(?,?,?,?)",
                (playbook.tenant_id, playbook.playbook_id, playbook.status, playbook.model_dump_json()),
            )

    def get(self, tenant_id: str, playbook_id: str, approved_only: bool = False) -> Playbook | None:
        query = "SELECT payload FROM playbooks WHERE tenant_id=? AND playbook_id=?"
        values: tuple[str, ...] = (tenant_id, playbook_id)
        if approved_only:
            query += " AND status='approved'"
        with sqlite3.connect(self.database_path) as connection:
            row = connection.execute(query, values).fetchone()
        return Playbook.model_validate_json(row[0]) if row else None

    def list(self, tenant_id: str, approved_only: bool = False) -> list[Playbook]:
        query = "SELECT payload FROM playbooks WHERE tenant_id=?"
        if approved_only:
            query += " AND status='approved'"
        with sqlite3.connect(self.database_path) as connection:
            rows = connection.execute(query, (tenant_id,)).fetchall()
        return [Playbook.model_validate_json(row[0]) for row in rows]

    def update(self, playbook: Playbook) -> None:
        with sqlite3.connect(self.database_path) as connection:
            cursor = connection.execute(
                "UPDATE playbooks SET status=?,payload=? WHERE tenant_id=? AND playbook_id=?",
                (playbook.status, playbook.model_dump_json(), playbook.tenant_id, playbook.playbook_id),
            )
            if cursor.rowcount == 0:
                raise KeyError("Playbook not found for tenant")

    def delete(self, tenant_id: str, playbook_id: str) -> bool:
        with sqlite3.connect(self.database_path) as connection:
            cursor = connection.execute(
                "DELETE FROM playbooks WHERE tenant_id=? AND playbook_id=?",
                (tenant_id, playbook_id),
            )
            return cursor.rowcount > 0
