import re
import time
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from parth.identity import IdentityError, verify_hs256
from parth.tenants.config import TenantConfigLoader
from parth.training.models import JobProfile, TenantUser, TrainingItem
from parth.training.service import TrainingService, new_item
from parth.training.store import SQLiteTrainingStore


class JobProfileInput(BaseModel):
    id: str
    name: str
    description: str = ""


class TenantUserInput(BaseModel):
    display_name: str
    portal_role: str
    job_profiles: list[str] = Field(default_factory=list)
    team: str | None = None
    status: Literal["active", "inactive"] = "active"


class TrainingItemInput(BaseModel):
    kind: Literal["playbook", "rule", "knowledge", "demo_script"]
    app_id: str = "demo-hrms"
    name: str
    description: str = ""
    scope_type: Literal["tenant", "job_profile", "user"] | None = None
    scope_id: str | None = None
    visibility: Literal["scope", "private"] = "scope"
    payload: dict[str, Any] = Field(default_factory=dict)
    rule_key: str | None = None
    hard_rule: bool = False
    rule_effect: Literal["allow", "require_confirmation", "deny"] = "allow"
    dummy_data_confirmed: bool = False


class ScopeInput(BaseModel):
    scope_type: Literal["tenant", "job_profile", "user"]
    scope_id: str


class RollbackInput(BaseModel):
    version: int


class AccessRequestDecision(BaseModel):
    approved: bool


def create_training_router(
    store: SQLiteTrainingStore,
    tenant_loader: TenantConfigLoader,
    identity_jwt_secret: str,
) -> APIRouter:
    router = APIRouter(prefix="/admin", tags=["training-admin"])

    def current_user(authorization: str | None) -> tuple[TenantUser, Any, set[str]]:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="A verified bearer token is required.")
        try:
            claims = verify_hs256(authorization[7:].strip(), identity_jwt_secret)
            exp = claims.get("exp")
            if exp is not None and float(exp) <= time.time():
                raise IdentityError("Identity token has expired")
        except (IdentityError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        tenant_id = str(claims.get("tenant_id", ""))
        user_id = str(claims.get("sub", ""))
        tenant = tenant_loader.get(tenant_id)
        if not tenant_id or not user_id or tenant is None:
            raise HTTPException(status_code=403, detail="The token does not identify a configured tenant user.")
        user = store.get_user(tenant_id, user_id)
        if user is None:
            claimed_profiles = claims.get("job_profiles", [])
            if not isinstance(claimed_profiles, list) or not all(isinstance(item, str) for item in claimed_profiles):
                raise HTTPException(status_code=401, detail="Invalid job_profiles identity claim.")
            profiles = [
                JobProfile(tenant_id=tenant_id, id=profile_id, name=profile_id.replace("-", " ").title())
                for profile_id in claimed_profiles
            ]
            user = store.bootstrap_verified_user(
                TenantUser(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    display_name=str(claims.get("name", user_id)),
                    portal_role=str(claims.get("role", "")),
                    job_profiles=[profile.id for profile in profiles],
                    team=str(claims["team"]) if claims.get("team") is not None else None,
                ),
                profiles,
            )
        if user.status != "active":
            raise HTTPException(status_code=403, detail="This tenant user is inactive.")
        permissions = claims.get("permissions", [])
        if not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions):
            permissions = []
        return user, tenant, set(permissions)

    def require_tenant_admin(user: TenantUser, tenant: Any) -> None:
        if user.portal_role not in tenant.tenant_approver_roles:
            raise HTTPException(status_code=403, detail="Tenant approver permission is required.")

    @router.get("/me")
    async def get_current_user(authorization: str | None = Header(default=None)) -> TenantUser:
        user, _, _ = current_user(authorization)
        return user

    def authorize_item_review(user: TenantUser, tenant: Any, item: TrainingItem) -> TrainingService:
        service = TrainingService(store, tenant)
        if not service.can_approve(user, item):
            raise HTTPException(status_code=403, detail="You are not an approver for this item's scope.")
        return service

    @router.get("/job-profiles")
    async def get_job_profiles(authorization: str | None = Header(default=None)) -> list[JobProfile]:
        user, _, _ = current_user(authorization)
        return store.list_job_profiles(user.tenant_id)

    @router.post("/job-profiles", status_code=201)
    async def create_job_profile(
        body: JobProfileInput, authorization: str | None = Header(default=None)
    ) -> JobProfile:
        user, tenant, _ = current_user(authorization)
        require_tenant_admin(user, tenant)
        profile = JobProfile(tenant_id=user.tenant_id, **body.model_dump())
        store.save_job_profile(profile)
        store.record_audit(user.tenant_id, user.user_id, "job_profile_saved", details={"profile_id": profile.id})
        return profile

    @router.get("/users")
    async def get_users(authorization: str | None = Header(default=None)) -> list[TenantUser]:
        user, tenant, _ = current_user(authorization)
        require_tenant_admin(user, tenant)
        return store.list_users(user.tenant_id)

    @router.put("/users/{user_id}")
    async def update_user(
        user_id: str, body: TenantUserInput, authorization: str | None = Header(default=None)
    ) -> TenantUser:
        actor, tenant, _ = current_user(authorization)
        require_tenant_admin(actor, tenant)
        known_profiles = {profile.id for profile in store.list_job_profiles(actor.tenant_id)}
        if not set(body.job_profiles) <= known_profiles:
            raise HTTPException(status_code=422, detail="All job profiles must exist in this tenant.")
        user = TenantUser(tenant_id=actor.tenant_id, user_id=user_id, **body.model_dump())
        store.save_user(user)
        store.record_audit(actor.tenant_id, actor.user_id, "tenant_user_updated", details={"user_id": user_id})
        return user

    @router.post("/training", status_code=201)
    async def create_training_item(
        body: TrainingItemInput, authorization: str | None = Header(default=None)
    ) -> TrainingItem:
        user, tenant, permissions = current_user(authorization)
        service = TrainingService(store, tenant)
        if not service.can_teach(user, permissions):
            raise HTTPException(status_code=403, detail="Teach permission is required.")
        if not body.dummy_data_confirmed:
            raise HTTPException(status_code=422, detail="Confirm that training examples use dummy data.")
        scope_type = body.scope_type
        scope_id = body.scope_id
        if scope_type is None:
            if not user.job_profiles:
                raise HTTPException(status_code=422, detail="Choose a scope; your own job profile is not set.")
            scope_type, scope_id = "job_profile", user.job_profiles[0]
        elif scope_id is None:
            if scope_type == "tenant":
                scope_id = user.tenant_id
            elif scope_type == "user":
                scope_id = user.user_id
            else:
                raise HTTPException(status_code=422, detail="scope_id is required for job_profile scope.")
        service.validate_scope(user, scope_type, scope_id)
        if body.hard_rule and body.kind != "rule":
            raise HTTPException(status_code=422, detail="Only rule items can be marked as hard rules.")
        item = new_item(
            user=user,
            kind=body.kind,
            name=_mask_text(body.name),
            description=_mask_text(body.description),
            scope_type=scope_type,
            scope_id=scope_id,
            payload=_mask_payload(body.payload),
            rule_key=body.rule_key,
            hard_rule=body.hard_rule,
            rule_effect=body.rule_effect,
            visibility=body.visibility,
        )
        item = item.model_copy(update={"app_id": body.app_id})
        store.create_item(item)
        store.record_audit(
            user.tenant_id,
            user.user_id,
            "training_item_created",
            item.item_id,
            {"kind": item.kind, "scope_type": scope_type, "scope_id": scope_id, "status": item.status},
        )
        return item

    @router.get("/training")
    async def list_training_items(
        kind: str | None = None,
        scope_type: str | None = None,
        scope_id: str | None = None,
        taught_by: str | None = None,
        status: str | None = None,
        version: int | None = None,
        authorization: str | None = Header(default=None),
    ) -> list[TrainingItem]:
        user, tenant, _ = current_user(authorization)
        service = TrainingService(store, tenant)
        items = store.list_items(
            user.tenant_id,
            kind=kind,
            scope_type=scope_type,
            scope_id=scope_id,
            owner_user_id=taught_by,
            status=status,
        )
        visible = []
        for item in items:
            if version is not None and item.version != version:
                continue
            if service.visible_to(item, user) or item.owner_user_id == user.user_id or service.can_approve(user, item):
                visible.append(item)
        return visible

    @router.post("/training/{item_id}/approve")
    async def approve_training_item(
        item_id: str, authorization: str | None = Header(default=None)
    ) -> TrainingItem:
        user, tenant, _ = current_user(authorization)
        item = store.get_item(user.tenant_id, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Training item not found.")
        authorize_item_review(user, tenant, item)
        try:
            approved = store.approve_item(user.tenant_id, item_id, user.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        store.record_audit(user.tenant_id, user.user_id, "training_item_approved", item_id, {"version": approved.version})
        return approved

    @router.post("/training/{item_id}/reassign")
    async def reassign_training_item(
        item_id: str, body: ScopeInput, authorization: str | None = Header(default=None)
    ) -> TrainingItem:
        user, tenant, _ = current_user(authorization)
        item = store.get_item(user.tenant_id, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Training item not found.")
        authorize_item_review(user, tenant, item)
        try:
            service.validate_scope(user, body.scope_type, body.scope_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        candidate = item.model_copy(update={"scope_type": body.scope_type, "scope_id": body.scope_id})
        if not service.can_approve(user, candidate):
            raise HTTPException(status_code=403, detail="You cannot reassign to that scope.")
        updated = store.create_version(candidate)
        store.record_audit(
            user.tenant_id, user.user_id, "training_item_reassigned", item_id,
            {"version": updated.version, "scope_type": body.scope_type, "scope_id": body.scope_id},
        )
        return updated

    @router.post("/training/{item_id}/rollback")
    async def rollback_training_item(
        item_id: str, body: RollbackInput, authorization: str | None = Header(default=None)
    ) -> TrainingItem:
        user, tenant, _ = current_user(authorization)
        current = store.get_item(user.tenant_id, item_id)
        historical = store.get_item(user.tenant_id, item_id, body.version)
        if current is None or historical is None:
            raise HTTPException(status_code=404, detail="Training item version not found.")
        service = authorize_item_review(user, tenant, current)
        candidate = historical.model_copy(update={"owner_user_id": current.owner_user_id})
        if not service.can_approve(user, candidate):
            raise HTTPException(status_code=403, detail="You cannot roll back to that scope.")
        rolled_back = store.create_version(candidate)
        store.record_audit(
            user.tenant_id, user.user_id, "training_item_rollback_created", item_id,
            {"source_version": body.version, "new_version": rolled_back.version},
        )
        return rolled_back

    @router.get("/access-requests")
    async def get_access_requests(
        status: Literal["pending", "approved", "denied"] | None = None,
        authorization: str | None = Header(default=None),
    ) -> list[dict[str, Any]]:
        user, tenant, _ = current_user(authorization)
        service = TrainingService(store, tenant)
        results = []
        for request in store.list_access_requests(user.tenant_id, status):
            item = store.get_item(request.tenant_id, request.item_id, approved_only=True)
            if item and service.can_approve(user, item):
                results.append({**request.model_dump(), "item_name": item.name})
        return results

    @router.post("/access-requests/{request_id}/decision")
    async def decide_access_request(
        request_id: int,
        body: AccessRequestDecision,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        user, tenant, _ = current_user(authorization)
        request = next(
            (item for item in store.list_access_requests(user.tenant_id) if item.request_id == request_id),
            None,
        )
        item = store.get_item(user.tenant_id, request.item_id, approved_only=True) if request else None
        if request is None or item is None:
            raise HTTPException(status_code=404, detail="Access request not found.")
        if request.status != "pending":
            raise HTTPException(status_code=409, detail="This access request has already been reviewed.")
        if request.requested_scope_id != item.scope_id or request.requested_scope_type != item.scope_type:
            raise HTTPException(status_code=409, detail="The playbook scope changed after this request was created.")
        authorize_item_review(user, tenant, item)
        if body.approved and item.scope_type == "job_profile":
            requester = store.get_user(user.tenant_id, request.requester_user_id)
            if requester is None:
                raise HTTPException(status_code=404, detail="Requesting user no longer exists.")
            profiles = sorted(set(requester.job_profiles) | {item.scope_id})
            store.save_user(requester.model_copy(update={"job_profiles": profiles}))
        decision = "approved" if body.approved else "denied"
        store.set_access_request_status(user.tenant_id, request_id, decision)
        store.record_audit(
            user.tenant_id, user.user_id, f"access_request_{decision}", item.item_id,
            {"request_id": request_id, "requester_user_id": request.requester_user_id},
        )
        return {"status": decision}

    return router


def _mask_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[masked personal data]" if re.search(
                r"(candidate|employee|person|email|phone|mobile|ssn|national.?id|resume.?text)",
                key,
                re.I,
            ) else _mask_payload(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_mask_payload(item) for item in value]
    return _mask_text(value) if isinstance(value, str) else value


def _mask_text(value: str) -> str:
    value = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[masked email]", value, flags=re.I)
    value = re.sub(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)", "[masked phone]", value)
    value = re.sub(r"\b\d{9,}\b", "[masked identifier]", value)
    return value
