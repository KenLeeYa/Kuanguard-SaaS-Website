"""Read-only role queues projected from existing authorized records."""
from collections import Counter
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends

from . import adapters, models as m, partner_models as p
from .db import all_rows, aware, one
from .project_routes import batch_rows, project_rows, publication_rows, published_findings
from .project_execution import task_views
from .security import Context, context, fail

router = APIRouter()


def chart(key, title, basis, rows, missing=None):
    counts = Counter(row["bucket"] for row in rows)
    return {"id": key, "title": title, "basis": basis, "rows": rows, "total": len(rows),
            "groups": [{"bucket": bucket, "count": count} for bucket, count in counts.items()], "missing": missing}


def insights(ctx, view, projects, batches, publications=None):
    """Charts and drilldowns share one explicit projection, without raw evidence."""
    customer = view == "customer"
    prefix = "" if customer else "/admin"
    by_batch = {row["id"]: row for row in batches}
    if customer:
        findings = published_findings(ctx)
    else:
        findings = all_rows(ctx.conn, m.findings, ctx.tenant_id, m.findings.c.batch_id.in_(by_batch))
    risk_rows, state_rows, coverage_rows = [], [], []
    severity_labels = {"Critical": "嚴重", "High": "高", "Medium": "中", "Low": "低", "Informational": "資訊", "Unknown": "未分級"}
    for row in findings:
        batch = by_batch.get(row["batch_id"])
        if not batch:
            continue
        base = {"id": f"{row.get('publication_id', '')}:{row['id']}", "project": projects[batch["project_id"]]["name"],
                "batch": batch["title"], "title": row["title"], "asset": row["asset"],
                "version": row.get("report_version") if customer else batch["scope_version"],
                "href": f"/findings/{row['id']}" if customer else f"/admin/projects/{batch['project_id']}?tab=結果與證據&batch={batch['id']}"}
        risk_bucket = severity_labels.get(row.get("severity"), "未分級")
        if batch["service_code"] == "SHC" and row.get("check_status") != "failed":
            risk_bucket = {"passed": "檢核通過", "not_applicable": "檢核不適用", "not_tested": "檢核未執行",
                           "insufficient": "檢核證據不足"}.get(row.get("check_status"), "檢核狀態未取得")
        risk_rows.append({**base, "bucket": risk_bucket})
        state_labels = {"open": "待處理", "awaiting_verification": "待技術驗證", "fixed": "技術驗證已修復",
                        "verified_fixed": "技術驗證已修復", "risk_accepted": "風險接受", "false_positive": "已確認誤判"}
        state_rows.append({**base, "bucket": state_labels.get(row.get("status"), "其他／待確認")})
    coverage_labels = {"completed": "已完成", "failed": "檢測失敗", "insufficient": "證據不足", "not_tested": "未檢測"}
    missing = 0
    for batch in batches:
        if batch["service_code"] in {"PHISHING", "TRAINING"}:
            continue
        if customer:
            publication = next((row for row in publications or [] if row["batch_id"] == batch["id"] and not row["superseded"]), None)
            if not publication:
                missing += 1
                continue
            snapshot = one(ctx.conn, m.snapshots, ctx.tenant_id, m.snapshots.c.id == publication["snapshot_id"])
            dataset = snapshot["dataset"]
            if "planned_assets" not in dataset or "coverage" not in dataset:
                missing += 1
                continue
            planned, coverage = dataset["planned_assets"], dataset["coverage"]
            version = publication["version"]
        else:
            planned = [row["asset"] for row in all_rows(ctx.conn, m.scope_assets, ctx.tenant_id,
                       m.scope_assets.c.batch_id == batch["id"], m.scope_assets.c.version == batch["scope_version"])]
            coverage = all_rows(ctx.conn, m.coverage, ctx.tenant_id, m.coverage.c.batch_id == batch["id"])
            version = batch["scope_version"]
            if not planned:
                missing += 1
        actual = {row["asset"]: row["status"] for row in coverage}
        for asset in sorted(set(planned)):
            coverage_rows.append({"id": f"{batch['id']}:{asset}", "bucket": coverage_labels.get(actual.get(asset, "not_tested"), "狀態待確認"),
                                  "project": projects[batch["project_id"]]["name"], "batch": batch["title"], "title": "預定範圍資產",
                                  "asset": asset, "version": version, "href": f"{prefix}/projects/{batch['project_id']}"})
    scope = "最新正式報告快照；版本以各列標示" if customer else "目前已授權工作資料；尚未發布的結果不是正式交付"
    output = [chart("risk", "風險等級分布", f"{scope}。分母為全部發現實例（SHC 包含檢核紀錄）；SHC 僅檢核失敗列入風險等級，通過／未測／證據不足另列。資訊與未分級另列，不代表弱點種類數。", risk_rows),
              chart("remediation", "結果處理狀態", f"{scope}。分母為發現實例；客戶文字回覆不會自動改為技術驗證已修復。", state_rows),
              chart("coverage", "預定範圍覆蓋情形", f"{scope}。分母為各批次預定資產數加總，同一資產跨批次分別計數；範圍外資產不擴大分母。", coverage_rows,
                    f"另有 {missing} 個批次尚無已發布範圍／預定資產，無法判定覆蓋率。" if missing else None)]
    if view in {"pm", "engineer"}:
        workload = []
        for batch in batches:
            if batch["status"] in {"delivered", "cancelled"}:
                continue
            person = one(ctx.conn, m.users, None, m.users.c.id == batch["engineer_id"]) if batch["engineer_id"] else None
            workload.append({"id": batch["id"], "bucket": person["name"] if person else "未指派", "project": projects[batch["project_id"]]["name"],
                             "batch": batch["title"], "title": "待交付批次", "asset": None, "version": batch["scope_version"],
                             "href": f"/admin/projects/{batch['project_id']}?batch={batch['id']}"})
        output.append(chart("workload", "工程師待交付批次", "分母為尚未交付／取消的受權批次。這是件數，不是可用工時、利用率或超載判定；未取得休假／可用工時。", workload))
    return output


def result(ctx, view, tasks, unavailable=()):
    now = m.now()
    tasks.sort(key=lambda row: (row["due_at"] is None, aware(row["due_at"]) or now, row["id"]))
    counts = Counter(row["kind"] for row in tasks)
    return {"view": view, "tenant_name": ctx.tenant["name"], "updated_at": now,
            "scope": "目前登入身份及有效專案授權；圖表與下方清單使用同一資料集",
            "tasks": tasks, "total": len(tasks),
            "chart": [{"kind": key, "count": value} for key, value in counts.items()],
            "unavailable": list(unavailable),
            "overdue": sum(aware(row["due_at"]) < now for row in tasks if row["due_at"]),
            "blocked": sum(bool(row["blocker"]) for row in tasks)}


def task(ctx, resource, kind, title, href, action, project=None, owner=None, due=None, blocker=None):
    person = one(ctx.conn, m.users, None, m.users.c.id == owner) if owner else None
    return {"id": f"{kind}:{resource}", "kind": kind, "title": title, "href": href, "action": action,
            "customer": project.get("company_name") if project else ctx.tenant["name"],
            "project": project.get("name") if project else None,
            "project_id": project.get("id") if project else None,
            "owner": person["name"] if person else None, "due_at": due, "blocker": blocker}


@router.get("/internal/workbench")
def internal_workbench(view: Literal["all", "sales", "pm", "engineer", "reviewer", "finance"] = "all",
                       ctx: Context = Depends(context)):
    allowed = [role for role in ("pm", "engineer", "reviewer", "finance") if role in ctx.roles]
    if not allowed:
        fail(403, "ROLE_DENIED", "目前身份沒有服務商工作台權限。")
    if view == "all":
        view = allowed[0]
    ctx.require("pm" if view == "sales" else view)
    if view == "finance":
        from .billing_routes import reconciliation
        check = reconciliation(ctx)
        tasks = [task(ctx, row.get("order_id") or row.get("lot_id"), "對帳異常", "點數帳務需核對",
                      "/admin/billing", "核對帳務", blocker="付款、入點或帳本紀錄不一致") for row in check["problems"]]
        for row in all_rows(ctx.conn, m.invoices, ctx.tenant_id):
            if row["status"] not in {"issued", "completed"}:
                tasks.append(task(ctx, row["id"], "發票待處理", "購點發票待處理", "/admin/billing", "檢視發票狀態",
                                  blocker="供應商未啟用" if row["status"] == "adapter_disabled" else "需檢查發票狀態"))
        return result(ctx, view, tasks, ["專案可請款／應收／逾期金額：目前沒有對應帳務資料來源，未取得；合約金額不視為應收。"])
    if view == "sales":
        tasks = []
        if not ctx.partner_id:
            for lead in all_rows(ctx.conn, m.leads):
                if lead["status"] not in {"closed", "converted", "lost"}:
                    item = task(ctx, lead["id"], "需求待跟進", lead["company"] or "未填公司", "/admin/crm", "續接需求")
                    item["customer"] = lead["company"]
                    tasks.append(item)
        latest_quotes = {}
        for quote in all_rows(ctx.conn, m.quotes, ctx.tenant_id):
            family = quote["family_id"] or quote["id"]
            if family not in latest_quotes or quote["version"] > latest_quotes[family]["version"]:
                latest_quotes[family] = quote
        for quote in latest_quotes.values():
            if quote["status"] in {"draft", "offered", "sent"}:
                tasks.append(task(ctx, quote["id"], "報價待確認", quote["title"], "/admin/quotes", "檢視報價版本", due=quote["valid_until"]))
        unavailable = ["合約到期／續約：既有合約未記錄到期日，無法判定即將到期。"]
        if ctx.partner_id:
            unavailable.append("平台詢價資料不在此代管客戶授權範圍。")
        return result(ctx, view, tasks, unavailable)
    projects = {row["id"]: row for row in project_rows(ctx)}
    batches = batch_rows(ctx)
    if view in {"engineer", "reviewer"}:
        batches = [row for row in batches if row[f"{view}_id"] == ctx.user_id]
    tasks = []
    for batch in batches:
        if batch["status"] == "cancelled" or (batch["status"] == "delivered" and view != "reviewer"):
            continue
        project = projects[batch["project_id"]]
        href = f"/admin/projects/{project['id']}?batch={batch['id']}"
        if view == "reviewer":
            if batch["status"] == "awaiting_review":
                tasks.append(task(ctx, batch["id"], "待我覆核", batch["title"], f"/admin/review?batch={batch['id']}",
                                  "開啟技術覆核", project, ctx.user_id, batch["end_at"]))
            jobs = all_rows(ctx.conn, m.report_jobs, ctx.tenant_id, m.report_jobs.c.batch_id == batch["id"])
            for job in jobs:
                qa = (job.get("manifest") or {}).get("qa") or {}
                published = one(ctx.conn, m.publications, ctx.tenant_id, m.publications.c.report_job_id == job["id"])
                if published:
                    continue
                failed = job["status"] == "failed" or qa.get("structural") == "failed"
                tasks.append(task(ctx, job["id"], "報告需修正" if failed else "報告發布預檢", batch["title"],
                                  f"/admin/reports?batch={batch['id']}", "檢查報告 QA", project, ctx.user_id,
                                  batch["end_at"], "產製或品質檢核未通過" if failed else "仍須確認人工檢視與發布條件"))
            continue
        missing = []
        if not batch["engineer_id"] or not batch["reviewer_id"]:
            missing.append("尚未完成工程師／覆核者派工")
        if not batch["start_at"]:
            missing.append("尚未排程")
        scope = one(ctx.conn, m.scope_assets, ctx.tenant_id, m.scope_assets.c.batch_id == batch["id"],
                    m.scope_assets.c.version == batch["scope_version"])
        if not scope and batch["service_code"] not in {"PHISHING", "TRAINING"}:
            missing.append("本版範圍尚無資產")
        kind = "案件阻塞" if missing else "批次待執行"
        if view == "engineer" and batch["status"] not in {"preparing", "scheduled", "confirmed", "in_progress"}:
            continue
        tasks.append(task(ctx, batch["id"], kind, batch["title"], href, "開啟批次與就緒條件", project,
                          batch["engineer_id"], batch["end_at"], "；".join(missing) or None))
    projected_tasks = [row for project_id in projects for row in task_views(ctx, project_id, employee=True)]
    for row in projected_tasks:
        if row["status"] in {"done", "completed", "cancelled"} or (view != "pm" and row["assigned_to"] != ctx.user_id):
            continue
        tasks.append(task(ctx, row["id"], "專案待辦", row["title"], f"/admin/projects/{row['project_id']}?tab=待辦",
                          "處理專案待辦", projects[row["project_id"]], row["assigned_to"], row["due_at"],
                          "前置待辦尚未完成" if row["effective_status"] == "blocked" else None))
    if view == "pm":
        for row in all_rows(ctx.conn, m.changes, ctx.tenant_id, m.changes.c.project_id.in_(projects)):
            if row["status"] not in {"applied", "rejected", "cancelled"}:
                tasks.append(task(ctx, row["id"], "變更待處理", "客戶專案變更", "/admin/changes", "處理變更版本",
                                  projects[row["project_id"]], blocker="尚未完成變更確認"))
    response = result(ctx, view, tasks)
    response["insights"] = insights(ctx, view, projects, batches)
    return response


@router.get("/customer/workbench")
def customer_workbench(ctx: Context = Depends(context)):
    ctx.require("customer_contact")
    projects = {row["id"]: row for row in project_rows(ctx)}
    tasks = []
    assigned = {row["id"] for row in all_rows(ctx.conn, m.tasks, ctx.tenant_id,
                m.tasks.c.project_id.in_(projects), m.tasks.c.assigned_to == ctx.user_id)}
    projected_tasks = [row for project_id in projects for row in task_views(ctx, project_id)]
    for row in projected_tasks:
        if row["status"] not in {"done", "completed", "cancelled"}:
            kind = "需要您處理" if row["id"] in assigned else "專案進度待辦"
            tasks.append(task(ctx, row["id"], kind, row["title"], f"/projects/{row['project_id']}", "查看專案待辦與責任分工",
                              projects[row["project_id"]], due=row["due_at"],
                              blocker="前置待辦尚未完成" if row["effective_status"] == "blocked" else None))
    reports = publication_rows(ctx)
    for row in reports:
        if row["superseded"]:
            continue
        acceptances = all_rows(ctx.conn, m.acceptances, ctx.tenant_id, m.acceptances.c.batch_id == row["batch_id"],
                               m.acceptances.c.created_at >= row["created_at"])
        accepted = max(acceptances, key=lambda item: item["created_at"], default=None)
        tasks.append(task(ctx, row["id"], "最新正式報告", f"{row['title']} · 第 {row['version']} 版",
                          "/reports", "下載正式報告", projects[row["project_id"]]))
        if not accepted or accepted["decision"] != "accepted":
            tasks.append(task(ctx, row["id"], "交付待確認", row["title"], f"/projects/{row['project_id']}",
                              "確認交付／回覆意見", projects[row["project_id"]], blocker="下載報告不等於驗收"))
    response = result(ctx, "customer", tasks)
    response["insights"] = insights(ctx, "customer", projects, batch_rows(ctx), reports)
    response["progress"] = [{"id": row["id"], "title": row["title"], "project": projects[row["project_id"]]["name"],
                             "status": row["status"], "href": f"/projects/{row['project_id']}"} for row in batch_rows(ctx)]
    return response


@router.get("/platform/workbench")
def platform_workbench(ctx: Context = Depends(context)):
    from .partner import require_platform
    require_platform(ctx)
    if ctx.partner_id:
        fail(403, "PLATFORM_CONTEXT_REQUIRED", "請先離開客戶代管情境。")
    tasks = []
    for adapter in adapters.health():
        if adapter["status"] not in {"active", "ready"}:
            tasks.append(task(ctx, adapter["name"], "整合待確認", adapter["name"], "/admin/platform", "檢視整合設定",
                              blocker=adapter["detail"]))
    for profile in all_rows(ctx.conn, p.organization_profiles):
        tenant = one(ctx.conn, m.tenants, None, m.tenants.c.id == profile["tenant_id"])
        if tenant and tenant["status"] != "active":
            item = task(ctx, tenant["id"], "組織狀態異常", tenant["name"], "/admin/platform", "檢視組織狀態",
                        blocker="組織目前非有效狀態")
            item["customer"] = tenant["name"]
            tasks.append(item)
    # Own tenant grants only; platform authority does not grant customer project evidence access.
    for grant in all_rows(ctx.conn, m.grants, ctx.tenant_id):
        if grant["expires_at"] and aware(grant["expires_at"]) <= m.now() + timedelta(days=30):
            tasks.append(task(ctx, grant["id"], "授權到期", "本組織專案存取授權", "/admin/platform", "檢視存取授權",
                              owner=grant["user_id"], due=grant["expires_at"]))
    return result(ctx, "platform", tasks, ["跨組織授權到期與配額：本工作台未取得，請於受限組織管理確認。"])
