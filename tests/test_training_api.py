import base64
import hashlib
import hmac
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from parth.tenants.config import ModelConfig, TenantConfig
from parth.training.api import create_training_router
from parth.training.models import JobProfile, TenantUser
from parth.training.store import SQLiteTrainingStore


class TenantLoader:
    def __init__(self, tenant):
        self.tenant = tenant

    def get(self, tenant_id):
        return self.tenant if tenant_id == "tenant-a" else None


def _b64url(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _token(secret, claims):
    header = _b64url(b'{"alg":"HS256","typ":"JWT"}')
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    message = f"{header}.{payload}"
    signature = hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest()
    return f"{message}.{_b64url(signature)}"


def test_training_draft_requires_authorized_approver_before_runtime_use(tmp_path):
    secret = "test-secret"
    store = SQLiteTrainingStore(str(tmp_path / "admin.db"))
    store.save_job_profile(JobProfile(
        tenant_id="tenant-a", id="resume-screener", name="Resume Screener",
    ))
    store.save_user(TenantUser(
        tenant_id="tenant-a", user_id="trainer", display_name="Trainer",
        portal_role="trainer", job_profiles=["resume-screener"],
    ))
    tenant = TenantConfig(
        models={"agent": ModelConfig(provider="openrouter", model="test")},
        tenant_approver_roles=["tenant_admin"],
        teach_portal_roles=["trainer"],
    )
    app = FastAPI()
    app.include_router(create_training_router(store, TenantLoader(tenant), secret))
    client = TestClient(app)
    trainer_token = _token(secret, {
        "tenant_id": "tenant-a", "sub": "trainer", "name": "Trainer", "role": "trainer",
    })
    admin_token = _token(secret, {
        "tenant_id": "tenant-a", "sub": "admin", "name": "Admin", "role": "tenant_admin",
    })

    created = client.post(
        "/admin/training",
        headers={"Authorization": f"Bearer {trainer_token}"},
        json={
            "kind": "playbook",
            "name": "Resume screening",
            "scope_type": "job_profile",
            "scope_id": "resume-screener",
            "payload": {
                "steps": [],
                "candidate_name": "Dummy Candidate",
                "email": "candidate@example.test",
            },
            "dummy_data_confirmed": True,
        },
    )
    assert created.status_code == 201
    item = created.json()
    assert item["status"] == "draft"
    assert item["payload"]["candidate_name"] == "[masked personal data]"
    assert item["payload"]["email"] == "[masked personal data]"

    from parth.training.service import TrainingService
    service = TrainingService(store, tenant)
    trainer = store.get_user("tenant-a", "trainer")
    assert service.resolve_playbook(trainer, item["item_id"]) is None

    approved = client.post(
        f"/admin/training/{item['item_id']}/approve",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "admin"
    assert service.resolve_playbook(trainer, item["item_id"]) is not None


def test_non_approver_cannot_assign_job_profiles(tmp_path):
    secret = "test-secret"
    store = SQLiteTrainingStore(str(tmp_path / "users.db"))
    store.save_job_profile(JobProfile(tenant_id="tenant-a", id="payroll", name="Payroll"))
    store.save_user(TenantUser(
        tenant_id="tenant-a", user_id="employee", display_name="Employee",
        portal_role="employee",
    ))
    tenant = TenantConfig(models={"agent": ModelConfig(provider="openrouter", model="test")})
    app = FastAPI()
    app.include_router(create_training_router(store, TenantLoader(tenant), secret))
    token = _token(secret, {"tenant_id": "tenant-a", "sub": "employee", "role": "employee"})

    response = TestClient(app).put(
        "/admin/users/employee",
        headers={"Authorization": f"Bearer {token}"},
        json={"display_name": "Employee", "portal_role": "employee", "job_profiles": ["payroll"]},
    )
    assert response.status_code == 403


def test_signed_token_job_profiles_seed_first_verified_registration(tmp_path):
    secret = "test-secret"
    store = SQLiteTrainingStore(str(tmp_path / "claims.db"))
    tenant = TenantConfig(models={"agent": ModelConfig(provider="openrouter", model="test")})
    app = FastAPI()
    app.include_router(create_training_router(store, TenantLoader(tenant), secret))
    token = _token(secret, {
        "tenant_id": "tenant-a",
        "sub": "new-user",
        "name": "New User",
        "role": "employee",
        "job_profiles": ["resume-screener"],
    })

    response = TestClient(app).get("/admin/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json()["job_profiles"] == ["resume-screener"]
    assert store.get_job_profile("tenant-a", "resume-screener").name == "Resume Screener"
