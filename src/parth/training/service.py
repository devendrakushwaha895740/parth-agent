import re
import time
import uuid
from collections.abc import Iterable
from typing import Any

from parth.tenants.config import TenantConfig
from parth.training.models import (
    JobProfile,
    RuleEffect,
    ScopeType,
    TenantUser,
    TrainingItem,
    TrainingKind,
)
from parth.training.privacy import contains_resume_data
from parth.training.store import SQLiteTrainingStore

_EFFECT_STRENGTH = {"allow": 1, "require_confirmation": 2, "deny": 3}
_SCOPE_STRENGTH = {"tenant": 1, "job_profile": 2, "user": 3}
_PLAYBOOK_WORDS = {"a", "an", "the", "playbook", "workflow", "run", "use", "execute"}


class TrainingService:
    def __init__(self, store: SQLiteTrainingStore, tenant: TenantConfig):
        self.store = store
        self.tenant = tenant

    def can_teach(self, user: TenantUser, permissions: Iterable[str] = ()) -> bool:
        return (
            "teach" in set(permissions)
            or user.portal_role in self.tenant.teach_portal_roles
            or bool(set(user.job_profiles) & set(self.tenant.teach_job_profiles))
        )

    def can_approve(self, user: TenantUser, item: TrainingItem) -> bool:
        if user.status != "active":
            return False
        if item.scope_type == "tenant":
            return user.portal_role in self.tenant.tenant_approver_roles
        if item.scope_type == "job_profile":
            profile_ids = set(self.tenant.job_profile_approver_profiles)
            return (
                user.portal_role in self.tenant.job_profile_approver_roles
                or bool(set(user.job_profiles) & profile_ids)
            )
        return item.scope_type == "user" and item.scope_id == user.user_id

    def validate_scope(self, user: TenantUser, scope_type: str, scope_id: str) -> None:
        if scope_type == "tenant":
            if scope_id != user.tenant_id:
                raise ValueError("Tenant-scoped items must use the current tenant ID as scope_id.")
        elif scope_type == "job_profile":
            if self.store.get_job_profile(user.tenant_id, scope_id) is None:
                raise ValueError("Unknown job profile for this tenant.")
        elif scope_type == "user":
            if scope_id != user.user_id:
                raise ValueError("Personal items can only be scoped to their owner.")
        else:
            raise ValueError("Unsupported training scope.")

    def visible_to(self, item: TrainingItem, user: TenantUser) -> bool:
        if item.tenant_id != user.tenant_id or item.status != "approved" or user.status != "active":
            return False
        if item.visibility == "private" and item.owner_user_id != user.user_id:
            return False
        if item.scope_type == "tenant":
            return item.scope_id == user.tenant_id
        if item.scope_type == "job_profile":
            return item.scope_id in user.job_profiles
        return item.scope_type == "user" and item.scope_id == user.user_id

    def retrieve(self, user: TenantUser, kind: str | None = None) -> list[TrainingItem]:
        candidates = [
            item
            for item in self.store.list_items(user.tenant_id, kind=kind, status="approved")
            if self.visible_to(item, user)
        ]
        rules = [item for item in candidates if item.kind == "rule"]
        selected_rules = self._resolve_rules(rules)
        other_items = [item for item in candidates if item.kind != "rule"]
        selected = self._most_specific(other_items)
        return sorted(selected + selected_rules, key=lambda item: (item.kind, item.name.casefold()))

    def resolve_playbook(self, user: TenantUser, item_id: str) -> TrainingItem | None:
        item = self.store.get_item(user.tenant_id, item_id, approved_only=True)
        return item if item and item.kind == "playbook" and self.visible_to(item, user) else None

    def find_inaccessible_playbook(self, user: TenantUser, request_text: str) -> TrainingItem | None:
        requested = _tokens(request_text)
        if not requested:
            return None
        matches = []
        for item in self.store.list_items(user.tenant_id, kind="playbook", status="approved"):
            if item.scope_type != "job_profile" or self.visible_to(item, user):
                continue
            item_tokens = _tokens(item.name)
            overlap = item_tokens & requested
            if item_tokens and overlap and (item_tokens <= requested or len(overlap) >= 1):
                matches.append((len(overlap), item))
        return max(matches, key=lambda match: match[0])[1] if matches else None

    def request_access(
        self, user: TenantUser, item: TrainingItem, *, locale: str = "en"
    ) -> tuple[int, str]:
        request = self.store.record_access_request(item, user.user_id)
        profile = self.store.get_job_profile(item.tenant_id, item.scope_id)
        role_name = profile.name if profile else item.scope_id
        approver = self._approver_name(item.tenant_id)
        self.store.record_audit(
            user.tenant_id,
            user.user_id,
            "access_requested",
            item.item_id,
            {"request_id": request.request_id, "scope_type": item.scope_type, "scope_id": item.scope_id},
        )
        if locale.casefold().startswith("hi"):
            message = (
                f"Yeh playbook {role_name} role ke liye hai. Maine {approver} ke review ke liye "
                f"access request log ki hai. Access ke liye {approver} se maangiye."
            )
        else:
            message = (
                f"This playbook belongs to the {role_name} role. I logged an access request "
                f"for {approver} to review; please contact them if you need access."
            )
        return request.request_id, message

    def prompt_context(self, user: TenantUser, *, allow_resume_data: bool = False) -> str:
        items = self.retrieve(user)
        blocks = [
            f"Current verified user portal role: {user.portal_role}; "
            f"job profiles: {', '.join(user.job_profiles) or 'none'}."
        ]
        for item in items:
            if not allow_resume_data and contains_resume_data(
                {"name": item.name, "description": item.description, "payload": item.payload}
            ):
                continue
            if item.kind == "rule":
                text = str(item.payload.get("text", item.description))
                prefix = "HARD RULE" if item.hard_rule else "Soft rule"
                blocks.append(f"{prefix} [{item.scope_type}:{item.scope_id}]: {text}")
            elif item.kind == "knowledge":
                blocks.append(f"Approved knowledge [{item.scope_type}:{item.scope_id}]: {item.payload}")
            elif item.kind == "demo_script":
                blocks.append(f"Approved demo script [{item.scope_type}:{item.scope_id}]: {item.payload}")
            elif item.kind == "playbook":
                blocks.append(
                    f"Approved playbook {item.item_id} ({item.name}): "
                    f"{item.description}. Steps: {item.payload}"
                )
        return "\n".join(blocks)

    def _most_specific(self, items: list[TrainingItem]) -> list[TrainingItem]:
        selected: dict[tuple[str, str], TrainingItem] = {}
        for item in items:
            key = (item.kind, item.rule_key or item.name.casefold())
            previous = selected.get(key)
            if previous is None or _SCOPE_STRENGTH[item.scope_type] > _SCOPE_STRENGTH[previous.scope_type]:
                selected[key] = item
        return list(selected.values())

    @staticmethod
    def _resolve_rules(items: list[TrainingItem]) -> list[TrainingItem]:
        groups: dict[str, list[TrainingItem]] = {}
        for item in items:
            groups.setdefault(item.rule_key or f"item:{item.item_id}", []).append(item)
        selected = []
        for group in groups.values():
            if any(item.hard_rule for item in group):
                strictest = max(_EFFECT_STRENGTH[item.rule_effect] for item in group)
                selected.extend(
                    item.model_copy(update={"hard_rule": True})
                    for item in group
                    if _EFFECT_STRENGTH[item.rule_effect] == strictest
                )
            else:
                selected.extend(TrainingService._most_specific(group))
        return selected

    def _approver_name(self, tenant_id: str) -> str:
        admin_roles = set(self.tenant.tenant_approver_roles) | set(self.tenant.job_profile_approver_roles)
        approver_profiles = set(self.tenant.job_profile_approver_profiles)
        for user in self.store.list_users(tenant_id):
            if user.status == "active" and (
                user.portal_role in admin_roles or set(user.job_profiles) & approver_profiles
            ):
                return user.display_name
        return "the HR Manager"


def new_item(
    *,
    user: TenantUser,
    kind: TrainingKind,
    name: str,
    description: str,
    scope_type: ScopeType,
    scope_id: str,
    payload: dict[str, Any],
    rule_key: str | None = None,
    hard_rule: bool = False,
    rule_effect: RuleEffect = "allow",
    visibility: str = "scope",
) -> TrainingItem:
    return TrainingItem(
        tenant_id=user.tenant_id,
        item_id=str(uuid.uuid4()),
        kind=kind,
        name=name,
        description=description,
        scope_type=scope_type,
        scope_id=scope_id,
        owner_user_id=user.user_id,
        visibility="private" if scope_type == "user" else visibility,
        payload=payload,
        rule_key=rule_key,
        hard_rule=hard_rule,
        rule_effect=rule_effect,
        status="approved" if scope_type == "user" else "draft",
        approved_by=user.user_id if scope_type == "user" else None,
        approved_at=_now_iso() if scope_type == "user" else None,
        created_at=_now_iso(),
    )


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.casefold())
        if token not in _PLAYBOOK_WORDS and len(token) > 2
    }


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
