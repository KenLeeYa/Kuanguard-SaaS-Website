"""Original KUANGUARD local draft layout, separate from approved publication artifacts."""
import csv
import hashlib
from io import BytesIO, StringIO
import json
import zipfile

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .assessment_layout import PROFILE, grouped_findings, render
from .parsers import ImportRejected, SEVERITIES, parse_assessment
from .reports import LEVEL_ZH, STATUS_ZH, _hash, _safe_cell, build_snapshot

VERSION = "kuanguard-assessment-drafts/1.1"
MAX_BYTES = 64 * 1024 * 1024
MAX_ROWS = 30000
DISCLOSURE = "本機分析草稿，未經技術覆核及發布；不代表正式檢測報告或核准模板。"


def analyze(content, filename, service, project_name, planned_assets, report_options=None):
    parsed = parse_assessment(filename, content, service, planned_assets, max_bytes=MAX_BYTES, max_rows=MAX_ROWS,
                              nessus_evidence_limit=256 * 1024)
    if parsed["errors"]:
        raise ImportRejected(parsed["errors"][0])
    binding = (report_options or {}).get("template")
    parsed["metadata"].update(filename=filename, report_options=report_options or {},
                              layout_profile=binding["mapping_version"] if binding else PROFILE)
    return build_snapshot(parsed, {"service_code": service, "project_name": project_name, "synthetic": False})


def bundle(snapshot, template=None):
    # The same unapproved immutable snapshot supplies every count and detail below.
    if _hash({k: v for k, v in snapshot.items() if k not in {"snapshot_hash", "snapshot_id"}}) != snapshot["snapshot_hash"]:
        raise ValueError("SNAPSHOT_HASH_MISMATCH")
    binding = snapshot["metadata"]["report_options"].get("template")
    profile = snapshot["metadata"]["layout_profile"]
    if binding:
        from .template_layout import render as render_template
        if not template or template["binding"] != binding or hashlib.sha256(template["content"]).hexdigest() != binding["sha256"]:
            raise ValueError("TEMPLATE_BINDING_MISMATCH")
        word = render_template(template["content"], snapshot, binding["publisher"], DISCLOSURE)
    else:
        word = render(snapshot, LEVEL_ZH, STATUS_ZH, DISCLOSURE)
    stats = snapshot["statistics"]
    book = Workbook()
    summary = book.active
    summary.title = "風險總覽"
    for row in [["項目", "內容"], ["狀態", DISCLOSURE], ["snapshot_hash", snapshot["snapshot_hash"]],
                ["source_hash", snapshot["source_hash"]], ["弱點種類", stats["definition_count"]], ["四級弱點實例", stats["occurrence_count"]]]:
        summary.append(row)
    summary.append(["來源列數", snapshot["metadata"]["raw_rows"]])
    summary.append(["同實例重複列", snapshot["metadata"]["duplicate_rows"]])
    for level in SEVERITIES:
        count = stats["source_severity_counts"][level]
        summary.append([level, count])
        summary.append(["來源列數_" + level, snapshot["metadata"]["raw_severity_counts"][level]])
    summary.append(["版型", profile])
    for key, value in snapshot['metadata'].get('report_options', {}).items():
        summary.append([key, _safe_cell(json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value)])
    scope = book.create_sheet("資產覆蓋")
    scope.append(["資產", "來源覆蓋狀態", "申報預定範圍內", "四級弱點數", "Critical", "High", "Medium", "Low"])
    for row in stats["assets"]:
        scope.append([_safe_cell(row["asset"]), row["status"], row["planned"], row["risk_count"], *row['severity_counts'].values()])
    definitions = book.create_sheet("弱點種類")
    definitions.append(["風險", "來源編號", "名稱", "實例數", "受影響資產數", "來源說明", "改善建議"])
    for key, findings in grouped_findings(snapshot).items():
        values = [key[0], key[2], key[3], len(findings), len({f['asset'] for f in findings}), key[4], key[5]]
        definitions.append([_safe_cell(v) if isinstance(v, str) and len(v) <= 32767 else
                            "完整欄位超過 Excel 單格上限，請依來源編號查閱 all.csv。" if isinstance(v, str) else v for v in values])
    fields = ["source_id", "asset", "severity", "title", "description", "solution", "port", "protocol", "location", "evidence", "cve", "source_issue_id", "fingerprint"]
    detail = book.create_sheet("弱點明細")
    detail.append(fields)
    csv_output = StringIO(newline="")
    writer = csv.writer(csv_output)
    writer.writerow(fields)
    for finding in snapshot["findings"]:
        row = [_safe_cell(finding.get(key, "")) for key in fields]
        detail.append([value if len(value) <= 32767 else "完整欄位超過 Excel 單格上限，請依 fingerprint 查閱 all.csv。" for value in row])
        writer.writerow(row)
    for sheet in book:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(name="Microsoft JhengHei", bold=True)
            cell.fill = PatternFill("solid", fgColor="D9E2F3")
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 24
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.print_title_rows = "1:1"
    excel = BytesIO()
    book.save(excel)
    variants = [{"fingerprint": f["fingerprint"], "variants": f["source_variants"]} for f in snapshot["findings"] if f.get("source_variants")]
    files = {"report.docx": word, "summary.xlsx": excel.getvalue(), "all.csv": csv_output.getvalue().encode("utf-8-sig"),
             "source-variants.json": json.dumps(variants, ensure_ascii=False, indent=2).encode()}
    manifest = {"generator_version": VERSION, "layout_profile": profile, "status": "draft", "production_ready": False,
                "source_filename": snapshot['metadata']['filename'], "report_options": snapshot['metadata']['report_options'],
                "visual_review": "not_performed_by_server", "word_scope": "configured fields; finding rows include all source severities; complete records in CSV/XLSX" if binding else "four-level risk descriptions and recommendations; complete records in CSV/XLSX",
                "review_approved": False, "disclosure": DISCLOSURE, "snapshot_hash": snapshot["snapshot_hash"],
                "source_hash": snapshot["source_hash"], "parser_version": snapshot["parser_version"], "statistics": stats,
                "source_row_counts": snapshot["metadata"]["raw_severity_counts"], "duplicate_rows": snapshot["metadata"]["duplicate_rows"],
                "files": {name: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)} for name, data in files.items()}}
    result = BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return result.getvalue()
