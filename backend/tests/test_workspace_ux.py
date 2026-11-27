from kuanguard import models as m
from kuanguard.db import add
from kuanguard.seed import fixed


def test_project_search_beyond_100_and_denied_context(platform):
    with platform["engine"].begin() as conn:
        for i in range(105):
            project = add(conn, m.projects, fixed("tenant-a"), name=f"UX project {i:03}", company_name="UX fixture", year=2026)
            add(conn, m.grants, fixed("tenant-a"), user_id=fixed("owner-a"), resource_id=project["id"], reason="UX test")
    owner = platform["login"]("owner-a")
    result = owner.get("/internal/projects", params={"q": "UX project 104", "page_size": 10})
    assert result.status_code == 200
    assert result.json()["total"] == 1
    assert result.json()["items"][0]["name"] == "UX project 104"
    assert owner.get("/internal/projects?sort=secret").status_code == 422
    assert owner.get(f"/internal/batches/{fixed('batch-b-VA')}").status_code == 404
    customer = platform["login"]("customer-a")
    assert customer.get("/internal/projects?q=UX").status_code == 403


def test_batch_context_and_overview(platform):
    owner = platform["login"]("owner-a")
    project = owner.get("/internal/projects").json()["items"][0]
    batch = owner.get(f"/internal/projects/{project['id']}").json()["batches"][0]
    response = owner.get(f"/internal/batches/{batch['id']}")
    assert response.status_code == 200
    assert response.json()["project_name"] == project["name"]
    assert owner.get("/internal/overview").json()["projects"]


def test_findings_search_paginates_after_authorization(platform):
    owner = platform["login"]("owner-a")
    project = owner.get("/internal/projects").json()["items"][0]
    batch = owner.get(f"/internal/projects/{project['id']}").json()["batches"][0]
    with platform["engine"].begin() as conn:
        for i in range(31):
            add(conn, m.findings, fixed("tenant-a"), batch_id=batch["id"], fingerprint=f"ux-{i}",
                title=f"UI finding {i:02}", asset="192.0.2.1", severity="High")
    params = {"q": "UI finding", "sort": "title", "order": "asc", "page_size": 20, "page": 2}
    response = owner.get("/internal/findings", params=params).json()
    assert response["total"] == 31
    assert response["items"][0]["title"] == "UI finding 20"
    assert len(response["items"]) == 11
    assert owner.get("/internal/findings?q=UI%20finding%2030").json()["total"] == 1
    assert owner.get(f"/internal/findings?batch_id={fixed('not-authorized')}").status_code == 404
    customer = platform["login"]("customer-a")
    assert customer.get("/customer/findings?q=UI%20finding").json()["total"] == 0


def test_lead_relation_is_validated_and_not_available_to_customer(platform):
    from uuid import uuid4
    owner = platform["login"]("owner-a")
    payload = {"lead_id": str(uuid4()), "title": "UX quote", "amount_minor": 100,
               "services": ["VA"], "valid_until": "2099-01-01T00:00:00+08:00"}
    assert owner.post("/internal/quotes", json=payload, headers={"idempotency-key": str(uuid4())}).status_code == 404
    assert platform["login"]("customer-a").get("/internal/leads?q=anything").status_code == 403
