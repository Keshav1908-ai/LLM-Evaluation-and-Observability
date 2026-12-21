"""Tenant isolation and RBAC. Cross-tenant access must be indistinguishable from 'not found'."""

from __future__ import annotations

from datetime import UTC, datetime

from tests.conftest import STRONG_PASSWORD, ApiClient, make_http, signup


def _trace(tid: str = "t-1") -> dict:
    now = datetime.now(UTC).isoformat()
    return {"trace_id": tid, "name": "secret-trace", "spans": [{"span_id": "s1", "name": "llm", "type": "llm", "model": "gpt-4o", "start_time": now, "end_time": now}]}


async def test_cannot_read_other_tenant_project(api: ApiClient, other_api: ApiClient) -> None:
    r = await other_api.get(f"/api/v1/projects/{api.project_id}")
    assert r.status_code == 404
    # Header-based project scoping is also enforced
    r = await other_api.get("/api/v1/traces", headers={"X-Project-ID": api.project_id})
    assert r.status_code == 404


async def test_cannot_read_other_tenant_trace_or_span(api: ApiClient, other_api: ApiClient) -> None:
    r = await api.post("/api/v1/traces", json=_trace())
    assert r.status_code == 202
    detail = (await api.get("/api/v1/traces/t-1")).json()
    span_id = detail["spans"][0]["id"]
    trace_uuid = detail["id"]
    # other tenant, own project header: resource lookups are project-scoped
    assert (await other_api.get(f"/api/v1/traces/{trace_uuid}")).status_code == 404
    assert (await other_api.get(f"/api/v1/spans/{span_id}")).status_code == 404


async def test_api_key_bound_to_its_project(api: ApiClient, other_api: ApiClient) -> None:
    key = (await api.post(f"/api/v1/projects/{api.project_id}/api-keys", json={"name": "sdk"})).json()["key"]
    c = make_http()
    ok = await c.post("/api/v1/traces", json=_trace("k-1"), headers={"Authorization": f"Bearer {key}"})
    assert ok.status_code == 202
    # Pointing the key at another tenant's project fails
    bad = await c.get("/api/v1/traces", headers={"Authorization": f"Bearer {key}", "X-Project-ID": other_api.project_id})
    assert bad.status_code == 404
    # Ingest-only scopes cannot manage project settings
    r = await c.put(f"/api/v1/projects/{api.project_id}/settings", json={}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 403


async def test_revoked_and_invalid_api_keys_rejected(api: ApiClient) -> None:
    created = (await api.post(f"/api/v1/projects/{api.project_id}/api-keys", json={"name": "tmp"})).json()
    assert created["key"].startswith("lli_")
    listing = (await api.get(f"/api/v1/projects/{api.project_id}/api-keys")).json()
    assert all("key" not in k for k in listing), "full key must never be returned after creation"
    await api.delete(f"/api/v1/projects/{api.project_id}/api-keys/{created['id']}")
    c = make_http()
    assert (await c.get("/api/v1/traces", headers={"Authorization": f"Bearer {created['key']}"})).status_code == 401
    assert (await c.get("/api/v1/traces", headers={"Authorization": "Bearer lli_not-a-real-key"})).status_code == 401
    assert (await c.get("/api/v1/traces", headers={"Authorization": "Bearer something-else"})).status_code == 401


async def test_viewer_role_is_read_only(api: ApiClient) -> None:
    viewer = ApiClient(make_http())
    await viewer.post("/api/v1/auth/register", json={"email": "viewer@example.com", "password": STRONG_PASSWORD})
    r = await api.post(f"/api/v1/organizations/{api.org_id}/members", json={"email": "viewer@example.com", "role": "member"})
    assert r.status_code == 201 and r.json()["status"] == "added"
    # org member without project membership cannot see the project
    viewer.project_id = api.project_id
    assert (await viewer.get("/api/v1/traces")).status_code == 404
    await api.post(f"/api/v1/projects/{api.project_id}/members", json={"email": "viewer@example.com", "role": "viewer"})
    assert (await viewer.get("/api/v1/traces")).status_code == 200
    assert (await viewer.post("/api/v1/traces", json=_trace("v-1"))).status_code == 403
    assert (await viewer.post("/api/v1/prompts", json={"name": "p", "messages": [{"role": "user", "content": "hi"}]})).status_code == 403
    assert (await viewer.post(f"/api/v1/projects/{api.project_id}/api-keys", json={"name": "x"})).status_code == 403
    me_project = (await viewer.get(f"/api/v1/projects/{api.project_id}")).json()
    assert me_project["role"] == "viewer" and "traces:write" not in me_project["permissions"]


async def test_developer_cannot_manage_providers_or_members(api: ApiClient) -> None:
    dev = ApiClient(make_http())
    await dev.post("/api/v1/auth/register", json={"email": "dev@example.com", "password": STRONG_PASSWORD})
    await api.post(f"/api/v1/organizations/{api.org_id}/members", json={"email": "dev@example.com", "project_id": api.project_id, "project_role": "developer"})
    dev.project_id = api.project_id
    assert (await dev.post("/api/v1/traces", json=_trace("d-1"))).status_code == 202
    r = await dev.post("/api/v1/providers", json={"name": "x", "provider": "ollama"})
    assert r.status_code == 403
    r = await dev.post(f"/api/v1/projects/{api.project_id}/members", json={"email": "dev@example.com", "role": "owner"})
    assert r.status_code == 403


async def test_invitation_accepted_on_registration(api: ApiClient) -> None:
    r = await api.post(f"/api/v1/organizations/{api.org_id}/members", json={"email": "later@example.com", "project_id": api.project_id, "project_role": "developer"})
    assert r.json()["status"] == "invited"
    newbie = ApiClient(make_http())
    reg = await newbie.post("/api/v1/auth/register", json={"email": "later@example.com", "password": STRONG_PASSWORD})
    assert reg.json()["memberships"][0]["organization_id"] == api.org_id
    projects = (await newbie.get("/api/v1/projects")).json()
    assert projects[0]["role"] == "developer"


async def test_last_owner_cannot_be_demoted(api: ApiClient) -> None:
    me = (await api.get("/api/v1/auth/me")).json()["user"]["id"]
    r = await api.patch(f"/api/v1/organizations/{api.org_id}/members/{me}", json={"role": "member"})
    assert r.status_code == 422


async def test_audit_log_records_sensitive_actions(api: ApiClient) -> None:
    await api.post(f"/api/v1/projects/{api.project_id}/api-keys", json={"name": "audited"})
    logs = (await api.get(f"/api/v1/organizations/{api.org_id}/audit-logs")).json()["items"]
    actions = {entry["action"] for entry in logs}
    assert {"organization.create", "project.create", "api_key.create"} <= actions


async def test_unauthenticated_requests_rejected() -> None:
    c = make_http()
    for path in ("/api/v1/traces", "/api/v1/projects", "/api/v1/analytics/overview", "/api/v1/prompts"):
        r = await c.get(path)
        assert r.status_code == 401, path
    other = await signup()
    await other.c.aclose()
