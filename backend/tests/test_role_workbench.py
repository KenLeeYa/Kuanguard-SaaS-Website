import pytest

from kuanguard import models as m
from kuanguard.db import add, change
from kuanguard.seed import fixed


@pytest.fixture(autouse=True)
def register_workbench():
    from kuanguard.api import app
    from kuanguard.workbench_routes import router
    existing = len(app.router.routes)
    app.include_router(router)
    yield
    del app.router.routes[existing:]


def test_role_views_are_permissions_not_escalation(platform):
    engineer = platform["login"]("engineer-a")
    response = engineer.get("/internal/workbench?view=engineer")
    assert response.status_code == 200
    data = response.json()
    assert data["view"] == "engineer"
    assert data["total"] == len(data["tasks"]) == sum(row["count"] for row in data["chart"])
    assert engineer.get("/internal/workbench?view=finance").status_code == 403
    assert engineer.get("/internal/workbench?view=sales").status_code == 403
    assert engineer.get("/platform/workbench").status_code == 403
    assert platform["login"]("learner-a").get("/customer/workbench").status_code == 403


def test_task_scope_owner_and_due_counts(platform):
    with platform["engine"].begin() as conn:
        add(conn, m.tasks, fixed("tenant-a"), project_id=fixed("project-a"), title="workbench due",
            assigned_to=fixed("engineer-a"), due_at=m.now(), visibility="internal")
        add(conn, m.tasks, fixed("tenant-b"), project_id=fixed("project-b"), title="tenant secret",
            assigned_to=fixed("engineer-a"))
        change(conn, m.batches, fixed("tenant-a"), fixed("batch-a-VA"), engineer_id=fixed("owner-a"))
    data = platform["login"]("engineer-a").get("/internal/workbench?view=engineer").json()
    assert "tenant secret" not in str(data)
    assert any(row["title"] == "workbench due" and row["owner"] for row in data["tasks"])
    assert data["overdue"] >= 1
    assert not any(row["id"].endswith(fixed("batch-a-VA")) for row in data["tasks"])


def test_customer_has_no_internal_tasks_or_draft_evidence(platform):
    with platform["engine"].begin() as conn:
        add(conn, m.tasks, fixed("tenant-a"), project_id=fixed("project-a"), title="internal secret", visibility="internal")
        add(conn, m.tasks, fixed("tenant-a"), project_id=fixed("project-a"), title="customer action", visibility="customer")
    customer = platform["login"]("customer-a")
    data = customer.get("/customer/workbench").json()
    assert "internal secret" not in str(data)
    assert "customer action" in str(data)
    assert "review_note" not in str(data) and "evidence" not in str(data)
    assert not any(row["kind"] == "最新正式報告" for row in data["tasks"])
    assert customer.get("/internal/workbench").status_code == 403


def test_finance_and_sales_do_not_invent_missing_values(platform):
    finance = platform["login"]("finance-a").get("/internal/workbench?view=finance").json()
    assert finance["unavailable"] and "應收" in finance["unavailable"][0]
    sales = platform["login"]("owner-a").get("/internal/workbench?view=sales").json()
    assert sales["unavailable"] and "到期日" in sales["unavailable"][0]


def test_platform_membership_is_explicit_and_never_exposes_evidence(platform):
    from kuanguard import partner_models as p
    owner = platform["login"]("owner-a")
    assert owner.get("/platform/workbench").status_code == 403
    with platform["engine"].begin() as conn:
        add(conn, p.platform_memberships, user_id=fixed("owner-a"), active=True)
    response = owner.get("/platform/workbench")
    assert response.status_code == 200
    data = response.json()
    assert data["view"] == "platform" and data["total"] > 0
    assert "review_note" not in str(data) and "evidence" not in str(data)


def test_delegated_project_subset_and_global_lead_exclusion(platform):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kuanguard.security import Context, context
    from kuanguard.workbench_routes import router
    with platform["engine"].begin() as conn:
        ctx = Context(conn, fixed("tenant-a"), fixed("owner-a"), {}, {"name": "delegated fixture"},
                      {"pm"}, "", "test", delegated_projects=[], partner_id="partner")
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[context] = lambda: ctx
        with TestClient(app) as client:
            assert client.get("/internal/workbench?view=pm").json()["total"] == 0
            sales = client.get("/internal/workbench?view=sales").json()
            assert not any(row["kind"] == "需求待跟進" for row in sales["tasks"])
            assert "代管" in "".join(sales["unavailable"])


def test_reviewer_keeps_corrected_report_jobs_after_batch_delivery(platform):
    with platform["engine"].begin() as conn:
        batch_id = fixed("batch-a-VA")
        change(conn, m.batches, fixed("tenant-a"), batch_id, status="delivered")
        snapshot = add(conn, m.snapshots, fixed("tenant-a"), batch_id=batch_id, version=1,
                       sha256="0" * 64, dataset={}, reviewer_id=fixed("reviewer-a"))
        job = add(conn, m.report_jobs, fixed("tenant-a"), batch_id=batch_id, snapshot_id=snapshot["id"], status="failed")
    data = platform["login"]("reviewer-a").get("/internal/workbench?view=reviewer").json()
    assert any(row["id"] == f"報告需修正:{job['id']}" for row in data["tasks"])


def test_sales_only_latest_quote_revision_is_actionable(platform):
    with platform["engine"].begin() as conn:
        family = m.uid()
        for version, status in [(1, "draft"), (2, "accepted")]:
            add(conn, m.quotes, fixed("tenant-a"), family_id=family, version=version,
                title=f"revised quote {version}", amount_minor=100, status=status)
        family = m.uid()
        for version in (1, 2):
            add(conn, m.quotes, fixed("tenant-a"), family_id=family, version=version,
                title=f"pending quote {version}", amount_minor=100, status="draft")
    data = platform["login"]("owner-a").get("/internal/workbench?view=sales").json()
    titles = [row["title"] for row in data["tasks"]]
    assert "revised quote 1" not in titles and "revised quote 2" not in titles
    assert "pending quote 1" not in titles and "pending quote 2" in titles


def test_customer_visible_staff_tasks_are_not_requests_to_customer(platform):
    with platform["engine"].begin() as conn:
        for label, owner in [("staff task", "engineer-a"), ("my task", "customer-a")]:
            add(conn, m.tasks, fixed("tenant-a"), project_id=fixed("project-a"), title=label,
                assigned_to=fixed(owner), visibility="customer")
    data = platform["login"]("customer-a").get("/customer/workbench").json()
    assert next(row for row in data["tasks"] if row["title"] == "staff task")["kind"] == "專案進度待辦"
    assert next(row for row in data["tasks"] if row["title"] == "my task")["kind"] == "需要您處理"


def test_confirmed_batch_remains_in_engineer_execution_queue(platform):
    with platform["engine"].begin() as conn:
        change(conn, m.batches, fixed("tenant-a"), fixed("batch-a-VA"), status="confirmed", start_at=m.now())
    data = platform["login"]("engineer-a").get("/internal/workbench?view=engineer").json()
    assert any(row["id"].endswith(fixed("batch-a-VA")) for row in data["tasks"])


def test_done_tasks_and_dependency_projection_match_project_workbench(platform):
    from kuanguard import execution_models as e
    with platform["engine"].begin() as conn:
        prerequisite = add(conn, m.tasks, fixed("tenant-a"), project_id=fixed("project-a"),
                           title="private prerequisite", status="open", visibility="internal")
        dependent = add(conn, m.tasks, fixed("tenant-a"), project_id=fixed("project-a"),
                        title="dependent customer action", status="open", visibility="customer", assigned_to=fixed("customer-a"))
        completed = add(conn, m.tasks, fixed("tenant-a"), project_id=fixed("project-a"),
                        title="finished task", status="done", visibility="customer")
        for row in (dependent, completed):
            add(conn, e.task_dependencies, fixed("tenant-a"), task_id=row["id"], depends_on_id=prerequisite["id"])
    owner = platform["login"]("owner-a")
    customer = platform["login"]("customer-a")
    for client, endpoint in [(owner, "/internal/workbench?view=pm"), (customer, "/customer/workbench")]:
        data = client.get(endpoint).json()
        assert not any(row["title"] == "finished task" for row in data["tasks"])
        assert next(row for row in data["tasks"] if row["title"] == "dependent customer action")["blocker"] == "前置待辦尚未完成"
    customer_data = customer.get("/customer/workbench").json()
    assert "private prerequisite" not in str(customer_data) and prerequisite["id"] not in str(customer_data)
    with platform["engine"].begin() as conn:
        change(conn, m.tasks, fixed("tenant-a"), prerequisite["id"], status="done")
    data = customer.get("/customer/workbench").json()
    assert next(row for row in data["tasks"] if row["title"] == "dependent customer action")["blocker"] is None


def test_insights_use_assigned_scope_and_preserve_denominators(platform):
    with platform["engine"].begin() as conn:
        for service in ("VA", "WVA"):
            add(conn, m.findings, fixed("tenant-a"), batch_id=fixed(f"batch-a-{service}"), fingerprint=f"insight-{service}",
                title=f"insight {service}", asset="192.0.2.10", severity="High", evidence="never expose raw evidence")
        change(conn, m.batches, fixed("tenant-a"), fixed("batch-a-WVA"), engineer_id=fixed("owner-a"))
    engineer = platform["login"]("engineer-a").get("/internal/workbench?view=engineer").json()
    charts = {chart["id"]: chart for chart in engineer["insights"]}
    assert charts["risk"]["total"] == 1 and charts["risk"]["rows"][0]["title"] == "insight VA"
    assert "never expose raw evidence" not in str(engineer)
    for chart in charts.values():
        assert chart["total"] == len(chart["rows"]) == sum(group["count"] for group in chart["groups"])
    assert charts["coverage"]["total"] > 0
    assert charts["coverage"]["groups"] == [{"bucket": "未檢測", "count": charts["coverage"]["total"]}]
    assert "可用工時" in charts["workload"]["basis"]
    finance = platform["login"]("finance-a").get("/internal/workbench?view=finance").json()
    assert "insights" not in finance


def test_customer_insights_only_read_published_snapshot_scope(platform):
    with platform["engine"].begin() as conn:
        batch = fixed("batch-a-VA")
        finding = add(conn, m.findings, fixed("tenant-a"), batch_id=batch, fingerprint="unpublished-risk",
                      title="unpublished changed title", asset="192.0.2.99", severity="Critical", evidence="internal evidence")
        snapshot = add(conn, m.snapshots, fixed("tenant-a"), batch_id=batch, version=1, sha256="a" * 64,
                       dataset={"findings": [{"id": finding["id"], "title": "published title", "asset": "192.0.2.10", "severity": "Medium", "status": "open"}],
                                "planned_assets": ["192.0.2.10", "192.0.2.20"], "coverage": [{"asset": "192.0.2.10", "status": "completed"}], "statistics": {}},
                       reviewer_id=fixed("reviewer-a"))
        job = add(conn, m.report_jobs, fixed("tenant-a"), batch_id=batch, snapshot_id=snapshot["id"], status="completed")
        add(conn, m.publications, fixed("tenant-a"), batch_id=batch, report_job_id=job["id"], snapshot_id=snapshot["id"], version=1, published_by=fixed("reviewer-a"))
    data = platform["login"]("customer-a").get("/customer/workbench").json()
    charts = {chart["id"]: chart for chart in data["insights"]}
    assert charts["risk"]["total"] == 1 and charts["risk"]["rows"][0]["title"] == "published title"
    assert "unpublished changed title" not in str(data) and "192.0.2.99" not in str(data) and "internal evidence" not in str(data)
    assert charts["coverage"]["total"] == 2
    assert {row["bucket"]: row["count"] for row in charts["coverage"]["groups"]} == {"已完成": 1, "未檢測": 1}
    assert charts["coverage"]["missing"] and "workload" not in charts


def test_shc_passed_or_unverified_checks_are_not_counted_as_high_risks(platform):
    with platform["engine"].begin() as conn:
        for status in ("passed", "failed", "insufficient"):
            add(conn, m.findings, fixed("tenant-a"), batch_id=fixed("batch-a-SHC"), fingerprint=f"shc-insight-{status}",
                title=f"check {status}", asset="192.0.2.10", severity="High", check_status=status)
    data = platform["login"]("engineer-a").get("/internal/workbench?view=engineer").json()
    risk = next(chart for chart in data["insights"] if chart["id"] == "risk")
    assert {row["bucket"]: row["count"] for row in risk["groups"]} == {"檢核通過": 1, "高": 1, "檢核證據不足": 1}
