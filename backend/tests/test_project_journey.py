from kuanguard import models as m
from kuanguard.db import add
from kuanguard.seed import fixed


def test_journey_authorization_and_evidence(platform):
    from kuanguard.api import app
    from kuanguard.project_journey import router
    if not any(getattr(route, "path", "") == "/internal/projects/{project_id}/journey" for route in app.routes):
        app.include_router(router)
    owner = platform["login"]("owner-a")
    path = f"/internal/projects/{fixed('project-a')}/journey"
    with platform["engine"].begin() as conn:
        add(conn, m.imports, fixed("tenant-a"), batch_id=fixed("batch-a-VA"), filename="journey.csv",
            source_hash="a" * 64, status="preview", parsed={"secret": "never expose raw parsed evidence"})
        snapshot = add(conn, m.snapshots, fixed("tenant-a"), batch_id=fixed("batch-a-VA"), version=1,
                       sha256="b" * 64, dataset={"findings": [{"evidence": "private-evidence"}]})
        add(conn, m.report_jobs, fixed("tenant-a"), batch_id=fixed("batch-a-VA"), snapshot_id=snapshot["id"],
            status="queued", manifest={"qa": {"structural": "pending"}, "template_version": "v1",
                                       "artifacts": [{"object_key": "private-storage-key"}]})
    response = owner.get(path)
    assert response.status_code == 200
    data = response.json()
    assert data["project_id"] == fixed("project-a")
    source = next(b for b in data["batches"] if b["id"] == fixed("batch-a-VA"))["sources"][0]
    assert source["status"] == "preview"
    assert "parsed" not in source and "object_key" not in source
    assert data["billing"]["status"] == "unavailable"
    pm_response = platform["login"]("pm-a").get(path)
    assert pm_response.status_code == 200
    assert "private-evidence" not in pm_response.text
    assert "private-storage-key" not in pm_response.text
    assert "parsed" not in pm_response.text
    assert owner.get(f"/internal/projects/{fixed('project-b')}/journey").status_code == 404
    for profile in ("customer-a", "learner-a", "finance-a"):
        assert platform["login"](profile).get(path).status_code == 403
