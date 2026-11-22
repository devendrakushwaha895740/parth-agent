import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from parth.training.models import AccessRequest, JobProfile, TenantUser, TrainingItem


class SQLiteTrainingStore:
    def __init__(self, database_path: str):
        self.database_path = database_path
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(database_path) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS job_profiles (
                    tenant_id TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, profile_id)
                );
                CREATE TABLE IF NOT EXISTS tenant_users (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    portal_role TEXT NOT NULL,
                    job_profiles TEXT NOT NULL,
                    team TEXT,
                    status TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS training_items (
                    tenant_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    app_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    scope_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    owner_user_id TEXT NOT NULL,
                    approved_by TEXT,
                    approved_at TEXT,
                    visibility TEXT NOT NULL,
                    rule_key TEXT,
                    hard_rule INTEGER NOT NULL,
                    rule_effect TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, item_id, version)
                );
                CREATE INDEX IF NOT EXISTS training_items_lookup
                    ON training_items (tenant_id, kind, status, scope_type, scope_id);
                CREATE TABLE IF NOT EXISTS training_audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    actor_user_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    item_id TEXT,
                    details TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS access_requests (
                    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    requester_user_id TEXT NOT NULL,
                    requested_scope_type TEXT NOT NULL,
                    requested_scope_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def get_user(self, tenant_id: str, user_id: str) -> TenantUser | None:
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM tenant_users WHERE tenant_id=? AND user_id=?",
                (tenant_id, user_id),
            ).fetchone()
        return self._user_from_row(row) if row else None

    def bootstrap_verified_user(
        self,
        user: TenantUser,
        seeded_profiles: list[JobProfile] | None = None,
    ) -> TenantUser:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT 1 FROM tenant_users WHERE tenant_id=? AND user_id=?",
                (user.tenant_id, user.user_id),
            ).fetchone()
            if row:
                connection.commit()
                existing = self.get_user(user.tenant_id, user.user_id)
                if existing is None:
                    raise RuntimeError("Verified user disappeared during lookup")
                return existing
            for profile in seeded_profiles or []:
                connection.execute(
                    """INSERT OR IGNORE INTO job_profiles
                    (tenant_id,profile_id,name,description) VALUES(?,?,?,?)""",
                    (profile.tenant_id, profile.id, profile.name, profile.description),
                )
            profiles = sorted(set(user.job_profiles))
            connection.execute(
                """INSERT INTO tenant_users
                (tenant_id,user_id,display_name,portal_role,job_profiles,team,status)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    user.tenant_id,
                    user.user_id,
                    user.display_name,
                    user.portal_role,
                    json.dumps(profiles),
                    user.team,
                    user.status,
                ),
            )
            connection.commit()
        return user.model_copy(update={"job_profiles": profiles})

    def save_user(self, user: TenantUser) -> None:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """INSERT INTO tenant_users
                (tenant_id,user_id,display_name,portal_role,job_profiles,team,status)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(tenant_id,user_id) DO UPDATE SET
                    display_name=excluded.display_name,
                    portal_role=excluded.portal_role,
                    job_profiles=excluded.job_profiles,
                    team=excluded.team,
                    status=excluded.status""",
                (
                    user.tenant_id,
                    user.user_id,
                    user.display_name,
                    user.portal_role,
                    json.dumps(sorted(set(user.job_profiles))),
                    user.team,
                    user.status,
                ),
            )

    def list_users(self, tenant_id: str) -> list[TenantUser]:
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM tenant_users WHERE tenant_id=? ORDER BY display_name",
                (tenant_id,),
            ).fetchall()
        return [self._user_from_row(row) for row in rows]

    def save_job_profile(self, profile: JobProfile) -> None:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """INSERT INTO job_profiles(tenant_id,profile_id,name,description)
                VALUES(?,?,?,?) ON CONFLICT(tenant_id,profile_id) DO UPDATE SET
                    name=excluded.name, description=excluded.description""",
                (profile.tenant_id, profile.id, profile.name, profile.description),
            )

    def get_job_profile(self, tenant_id: str, profile_id: str) -> JobProfile | None:
        with sqlite3.connect(self.database_path) as connection:
            row = connection.execute(
                "SELECT profile_id,name,description FROM job_profiles WHERE tenant_id=? AND profile_id=?",
                (tenant_id, profile_id),
            ).fetchone()
        return JobProfile(tenant_id=tenant_id, id=row[0], name=row[1], description=row[2]) if row else None

    def list_job_profiles(self, tenant_id: str) -> list[JobProfile]:
        with sqlite3.connect(self.database_path) as connection:
            rows = connection.execute(
                "SELECT profile_id,name,description FROM job_profiles WHERE tenant_id=? ORDER BY name",
                (tenant_id,),
            ).fetchall()
        return [JobProfile(tenant_id=tenant_id, id=row[0], name=row[1], description=row[2]) for row in rows]

    def create_item(self, item: TrainingItem) -> None:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """INSERT INTO training_items
                (tenant_id,item_id,version,kind,app_id,name,description,status,scope_type,scope_id,
                 owner_user_id,approved_by,approved_at,visibility,rule_key,hard_rule,rule_effect,payload,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                self._item_values(item),
            )

    def get_item(
        self, tenant_id: str, item_id: str, version: int | None = None, approved_only: bool = False
    ) -> TrainingItem | None:
        query = "SELECT * FROM training_items WHERE tenant_id=? AND item_id=?"
        values: list[Any] = [tenant_id, item_id]
        if version is not None:
            query += " AND version=?"
            values.append(version)
        if approved_only:
            query += " AND status='approved'"
        query += " ORDER BY version DESC LIMIT 1"
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(query, values).fetchone()
        return self._item_from_row(row) if row else None

    def list_items(
        self,
        tenant_id: str,
        *,
        kind: str | None = None,
        scope_type: str | None = None,
        scope_id: str | None = None,
        owner_user_id: str | None = None,
        status: str | None = None,
    ) -> list[TrainingItem]:
        query = "SELECT * FROM training_items WHERE tenant_id=?"
        values: list[Any] = [tenant_id]
        for column, value in (
            ("kind", kind),
            ("scope_type", scope_type),
            ("scope_id", scope_id),
            ("owner_user_id", owner_user_id),
            ("status", status),
        ):
            if value is not None:
                query += f" AND {column}=?"
                values.append(value)
        query += " ORDER BY item_id,version DESC"
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(query, values).fetchall()
        return [self._item_from_row(row) for row in rows]

    def save_item(self, item: TrainingItem) -> None:
        with sqlite3.connect(self.database_path) as connection:
            cursor = connection.execute(
                """UPDATE training_items SET kind=?,app_id=?,name=?,description=?,status=?,scope_type=?,scope_id=?,
                owner_user_id=?,approved_by=?,approved_at=?,visibility=?,rule_key=?,hard_rule=?,rule_effect=?,payload=?
                WHERE tenant_id=? AND item_id=? AND version=?""",
                (
                    item.kind,
                    item.app_id,
                    item.name,
                    item.description,
                    item.status,
                    item.scope_type,
                    item.scope_id,
                    item.owner_user_id,
                    item.approved_by,
                    item.approved_at,
                    item.visibility,
                    item.rule_key,
                    int(item.hard_rule),
                    item.rule_effect,
                    json.dumps(item.payload, ensure_ascii=True),
                    item.tenant_id,
                    item.item_id,
                    item.version,
                ),
            )
            if cursor.rowcount == 0:
                raise KeyError("Training item not found for tenant")

    def approve_item(self, tenant_id: str, item_id: str, approver_user_id: str) -> TrainingItem:
        approved_at = _now_iso()
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT * FROM training_items WHERE tenant_id=? AND item_id=?
                ORDER BY version DESC LIMIT 1""",
                (tenant_id, item_id),
            ).fetchone()
            if row is None:
                raise KeyError("Training item not found for tenant")
            if row[7] != "draft":
                raise ValueError("Only draft training items can be approved")
            connection.execute(
                "UPDATE training_items SET status='archived' WHERE tenant_id=? AND item_id=? AND status='approved'",
                (tenant_id, item_id),
            )
            connection.execute(
                """UPDATE training_items SET status='approved',approved_by=?,approved_at=?
                WHERE tenant_id=? AND item_id=? AND version=?""",
                (approver_user_id, approved_at, tenant_id, item_id, row[2]),
            )
            connection.commit()
        result = self.get_item(tenant_id, item_id, int(row[2]))
        if result is None:
            raise RuntimeError("Approved training item disappeared")
        return result

    def create_version(self, item: TrainingItem, *, status: str = "draft") -> TrainingItem:
        current = self.get_item(item.tenant_id, item.item_id)
        if current is None:
            raise KeyError("Training item not found for tenant")
        version = max(
            candidate.version
            for candidate in self.list_items(item.tenant_id)
            if candidate.item_id == item.item_id
        ) + 1
        new_item = item.model_copy(
            update={
                "version": version,
                "status": status,
                "approved_by": None,
                "approved_at": None,
                "created_at": _now_iso(),
            }
        )
        self.create_item(new_item)
        return new_item

    def record_access_request(self, item: TrainingItem, requester_user_id: str) -> AccessRequest:
        created_at = _now_iso()
        with sqlite3.connect(self.database_path) as connection:
            cursor = connection.execute(
                """INSERT INTO access_requests
                (tenant_id,item_id,requester_user_id,requested_scope_type,requested_scope_id,status,created_at)
                VALUES(?,?,?,?,?,'pending',?)""",
                (
                    item.tenant_id,
                    item.item_id,
                    requester_user_id,
                    item.scope_type,
                    item.scope_id,
                    created_at,
                ),
            )
            request_id = int(cursor.lastrowid)
        return AccessRequest(
            request_id=request_id,
            tenant_id=item.tenant_id,
            item_id=item.item_id,
            requester_user_id=requester_user_id,
            requested_scope_type=item.scope_type,
            requested_scope_id=item.scope_id,
            created_at=created_at,
        )

    def list_access_requests(self, tenant_id: str, status: str | None = None) -> list[AccessRequest]:
        query = "SELECT * FROM access_requests WHERE tenant_id=?"
        values: list[Any] = [tenant_id]
        if status is not None:
            query += " AND status=?"
            values.append(status)
        query += " ORDER BY request_id DESC"
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(query, values).fetchall()
        return [
            AccessRequest(
                request_id=row["request_id"],
                tenant_id=row["tenant_id"],
                item_id=row["item_id"],
                requester_user_id=row["requester_user_id"],
                requested_scope_type=row["requested_scope_type"],
                requested_scope_id=row["requested_scope_id"],
                status=row["status"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def set_access_request_status(self, tenant_id: str, request_id: int, status: str) -> None:
        with sqlite3.connect(self.database_path) as connection:
            cursor = connection.execute(
                "UPDATE access_requests SET status=? WHERE tenant_id=? AND request_id=?",
                (status, tenant_id, request_id),
            )
            if cursor.rowcount == 0:
                raise KeyError("Access request not found for tenant")

    def record_audit(
        self, tenant_id: str, actor_user_id: str, action: str,
        item_id: str | None = None, details: dict[str, Any] | None = None,
    ) -> None:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """INSERT INTO training_audit
                (tenant_id,actor_user_id,action,item_id,details,created_at) VALUES(?,?,?,?,?,?)""",
                (tenant_id, actor_user_id, action, item_id, json.dumps(details or {}, ensure_ascii=True), time.time()),
            )

    @staticmethod
    def _user_from_row(row: sqlite3.Row) -> TenantUser:
        return TenantUser(
            tenant_id=row["tenant_id"],
            user_id=row["user_id"],
            display_name=row["display_name"],
            portal_role=row["portal_role"],
            job_profiles=json.loads(row["job_profiles"]),
            team=row["team"],
            status=row["status"],
        )

    @staticmethod
    def _item_from_row(row: sqlite3.Row) -> TrainingItem:
        return TrainingItem(
            tenant_id=row["tenant_id"],
            item_id=row["item_id"],
            version=row["version"],
            kind=row["kind"],
            app_id=row["app_id"],
            name=row["name"],
            description=row["description"],
            status=row["status"],
            scope_type=row["scope_type"],
            scope_id=row["scope_id"],
            owner_user_id=row["owner_user_id"],
            approved_by=row["approved_by"],
            approved_at=row["approved_at"],
            visibility=row["visibility"],
            rule_key=row["rule_key"],
            hard_rule=bool(row["hard_rule"]),
            rule_effect=row["rule_effect"],
            payload=json.loads(row["payload"]),
            created_at=row["created_at"],
        )

    @staticmethod
    def _item_values(item: TrainingItem) -> tuple[Any, ...]:
        return (
            item.tenant_id,
            item.item_id,
            item.version,
            item.kind,
            item.app_id,
            item.name,
            item.description,
            item.status,
            item.scope_type,
            item.scope_id,
            item.owner_user_id,
            item.approved_by,
            item.approved_at,
            item.visibility,
            item.rule_key,
            int(item.hard_rule),
            item.rule_effect,
            json.dumps(item.payload, ensure_ascii=True),
            item.created_at,
        )


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
