from kuanguard import models as m
from kuanguard.db import add
from kuanguard.seed import fixed


def test_assets_aggregate_after_scope_filter_before_paging(platform):
    with platform["engine"].begin() as conn:
        for i in range(31):
            add(conn, m.findings, fixed("tenant-a"), batch_id=fixed("batch-a-VA"),
                fingerprint=f"asset-{i}", source_id=f"rule-{i % 2}", title=f"rule {i % 2}",
                asset=f"192.0.2.{i % 3}", severity="High", status="open")
        add(conn, m.findings, fixed("tenant-b"), batch_id=fixed("batch-b-VA"),
            fingerprint="private", title="hidden", asset="192.0.2.0", severity="Critical")
    owner = platform["login"]("owner-a")
    response = owner.get("/internal/findings?view=assets&severity=High&page_size=1").json()
    assert response["total"] == 3
    assert response["total_instances"] == 31
    assert response["total_types"] == 2
    assert response["untyped_instances"] == 0
    asset = response["items"][0]
    detail = owner.get("/internal/findings", params={"asset": asset["asset"], "severity": "High"}).json()
    assert detail["total"] == asset["instance_count"]
    assert owner.get("/internal/findings?severity=invalid").status_code == 422
    assert owner.get("/internal/findings?service_code=invalid").status_code == 422
    assert platform["login"]("customer-a").get("/customer/findings?view=assets").json()["total"] == 0


def test_crm_uses_explicit_quote_contract_and_project_relations(platform):
    tenant = fixed("tenant-a")
    with platform["engine"].begin() as conn:
        lead = add(conn, m.leads, company="Test CRM", contact_name="QA", email="qa@example.invalid", scope="Synthetic need", services=["VA"])
        quote = add(conn, m.quotes, tenant, family_id=m.uid(), version=1, title="CRM", services=["VA"], amount_minor=100, lead_id=lead["id"])
        contract = add(conn, m.contracts, tenant, quote_id=quote["id"], title="CRM", version=1, amount_minor=100)
        conn.execute(m.projects.update().where(m.projects.c.id == fixed("project-a")).values(contract_id=contract["id"]))
    path = f"/internal/leads/{lead['id']}/workspace"
    data = platform["login"]("owner-a").get(path).json()
    assert [row["id"] for row in data["quotes"]] == [quote["id"]]
    assert [row["id"] for row in data["projects"]] == [fixed("project-a")]
    assert platform["login"]("customer-a").get(path).status_code == 403
    assert platform["login"]("engineer-a").get(path).status_code == 403


def test_finding_types_use_source_id_not_title():
    from kuanguard.workspace_query import WorkspaceQuery, finding_view
    search = WorkspaceQuery(q="", sort="created_at", order="desc", status="")
    base = {"asset": "192.0.2.1", "severity": "High", "status": "open", "created_at": "2026-12-18"}
    rows = [
        {**base, "id": "1", "service_code": "VA", "source_id": "100001", "title": "Old title"},
        {**base, "id": "2", "service_code": "VA", "source_id": "100001", "title": "Renamed title", "asset": "192.0.2.2"},
        {**base, "id": "3", "service_code": "VA", "source_id": "100002", "title": "Renamed title"},
        {**base, "id": "4", "service_code": "WVA", "source_id": "100001", "title": "Renamed title"},
        {**base, "id": "5", "service_code": "VA", "source_id": None, "title": "Legacy row"},
        {**base, "id": "6", "service_code": "VA", "title": "Legacy row"},
    ]
    result = finding_view(rows, search, 1, 20, "findings")
    assert result["total_instances"] == 6
    assert result["total_types"] == 3
    assert result["untyped_instances"] == 2
    assets = finding_view(rows, search, 1, 20, "assets")
    by_asset = {row["asset"]: row for row in assets["items"]}
    assert by_asset["192.0.2.1"]["type_count"] == 3
    assert by_asset["192.0.2.1"]["untyped_instances"] == 2
    assert by_asset["192.0.2.2"]["type_count"] == 1
    assert by_asset["192.0.2.2"]["untyped_instances"] == 0
