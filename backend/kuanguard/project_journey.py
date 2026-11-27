"""Read-only project journey projection; mutation policies remain at their existing seams."""
from fastapi import APIRouter, Depends

from . import models as m
from .db import all_rows, one
from .security import Context, context

router = APIRouter()


@router.get("/internal/projects/{project_id}/journey")
def project_journey(project_id: str, ctx: Context = Depends(context)):
    ctx.require("pm", "engineer", "reviewer")
    project = ctx.project(project_id)
    contract = one(ctx.conn, m.contracts, ctx.tenant_id, m.contracts.c.id == project["contract_id"]) if project["contract_id"] else None
    batches = all_rows(ctx.conn, m.batches, ctx.tenant_id, m.batches.c.project_id == project_id)
    ids = [batch["id"] for batch in batches]
    sources = all_rows(ctx.conn, m.imports, ctx.tenant_id, m.imports.c.batch_id.in_(ids))
    coverage = all_rows(ctx.conn, m.coverage, ctx.tenant_id, m.coverage.c.batch_id.in_(ids))
    jobs = all_rows(ctx.conn, m.report_jobs, ctx.tenant_id, m.report_jobs.c.batch_id.in_(ids))
    publications = all_rows(ctx.conn, m.publications, ctx.tenant_id, m.publications.c.batch_id.in_(ids))
    snapshots = all_rows(ctx.conn, m.snapshots, ctx.tenant_id, m.snapshots.c.batch_id.in_(ids))
    people = {}
    for batch in batches:
        for field in ("engineer_id", "reviewer_id"):
            user_id = batch.get(field)
            if user_id and user_id not in people:
                user = one(ctx.conn, m.users, None, m.users.c.id == user_id)
                people[user_id] = user["name"] if user else "指派人員資料未取得"
    return {
        "project_id": project_id,
        "contract": {key: contract[key] for key in ("id", "title", "status", "version")} if contract else None,
        "people": people,
        "billing": {"status": "unavailable", "reason": "專案未提供逐案請款與實收契約；合約金額不等於應收或實收。"},
        "batches": [{
            "id": batch["id"],
            "sources": [{key: source.get(key) for key in ("id", "filename", "status", "created_at", "parser_version")}
                        for source in sources if source["batch_id"] == batch["id"]],
            "coverage": [{"asset": row["asset"], "status": row["status"]} for row in coverage if row["batch_id"] == batch["id"]],
            "snapshots": [{key: row.get(key) for key in ("id", "version", "created_at", "sha256")}
                          for row in snapshots if row["batch_id"] == batch["id"]],
            "jobs": [{**{key: row.get(key) for key in ("id", "snapshot_id", "status", "created_at")},
                      "manifest": {key: (row.get("manifest") or {}).get(key) for key in ("qa", "template_version")}}
                     for row in jobs if row["batch_id"] == batch["id"]],
            "publications": [{key: row.get(key) for key in ("id", "report_job_id", "snapshot_id", "version", "created_at", "note")}
                             for row in publications if row["batch_id"] == batch["id"]],
        } for batch in batches],
    }
