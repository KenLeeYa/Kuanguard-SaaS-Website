"""Search only already-authorized projections, before stable pagination."""
from fastapi import Query
from .security import fail, paged


class WorkspaceQuery:
    def __init__(self, q: str = Query("", max_length=120), sort: str = "created_at",
                 order: str = Query("desc", pattern="^(asc|desc)$"),
                 status: str = Query("", max_length=80)):
        self.q, self.sort, self.order, self.status = q.strip().casefold(), sort, order, status

    def filtered(self, rows, fields):
        if self.status and "status" not in fields:
            fail(422, "INVALID_FILTER", "此列表不提供狀態篩選。")
        return [row for row in rows if (not self.status or row.get("status") == self.status) and
                (not self.q or any(self.q in str(row.get(field) or "").casefold() for field in fields))]

    def apply(self, rows, page, page_size, fields, *, filtered=False):
        if self.sort not in {*fields, "id", "created_at"}:
            fail(422, "INVALID_SORT", "請選擇列表提供的排序欄位。")
        rows = list(rows) if filtered else self.filtered(rows, fields)
        if self.sort == "severity":
            rank = {value: i for i, value in enumerate(["Unknown", "Informational", "Low", "Medium", "High", "Critical"])}
            rows.sort(key=lambda row: (rank.get(row.get("severity"), 0), str(row.get("id", ""))), reverse=self.order == "desc")
            return {**paged(rows, page, page_size), "search_scope": "authorized"}
        rows.sort(key=lambda row: (row.get(self.sort) if isinstance(row.get(self.sort), (int, float)) else str(row.get(self.sort) or "").casefold(), str(row.get("id", ""))), reverse=self.order == "desc")
        return {**paged(rows, page, page_size), "search_scope": "authorized"}


def finding_view(rows, search, page, page_size, view, severity=None, service_code=None, asset=None):
    severities = ["Unknown", "Informational", "Low", "Medium", "High", "Critical"]
    if severity and severity not in severities:
        fail(422, "INVALID_FILTER", "無效風險篩選。")
    if service_code and service_code not in {"VA", "WVA", "SHC", "PT", "SOURCE", "PHISHING", "TRAINING"}:
        fail(422, "INVALID_FILTER", "無效服務篩選。")
    fields = ["title", "asset", "severity", "status", "service_code"]
    rows = search.filtered([r for r in rows if (not severity or r.get("severity") == severity)
                            and (not service_code or r.get("service_code") == service_code)
                            and (asset is None or r.get("asset") == asset)], fields)
    def types(records):
        # Canonical finding-type identity is the parser source identifier within its
        # service; display titles are neither stable nor unique across rules.
        return len({(r.get("service_code"), r.get("source_id")) for r in records if r.get("source_id")})
    def untyped(records):
        return sum(1 for r in records if not r.get("source_id"))
    totals = {"total_instances": len(rows), "total_types": types(rows),
              "untyped_instances": untyped(rows),
              "total_assets": len({r.get("asset") for r in rows})}
    if view == "assets":
        grouped = {}
        for row in rows:
            grouped.setdefault(row.get("asset") or "未標示資產", []).append(row)
        rows = [{"id": name, "asset": name, "instance_count": len(records), "type_count": types(records),
                 "untyped_instances": untyped(records),
                 "severity": max((r.get("severity") or "Unknown" for r in records), key=lambda v: severities.index(v) if v in severities else 0),
                 "statuses": sorted({r.get("status") or "unknown" for r in records}),
                 "services": sorted({r.get("service_code") or "unknown" for r in records})}
                for name, records in grouped.items()]
        fields = ["asset", "severity", "instance_count", "type_count", "status"]
    return {**search.apply(rows, page, page_size, fields, filtered=True), **totals, "view": view}
