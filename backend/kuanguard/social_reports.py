"""Offline result-report bridge for SEA 0.7.0 and vendor rawdata, with no mail transport."""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import hashlib
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
import zipfile

from defusedxml import ElementTree as SafeET
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from docx import Document
from docx.shared import Pt

from .parsers import ImportRejected, _json, _text

VERSION = "kuanguard-social-reports/1.0"
MAX_BYTES = 4 * 1024 * 1024
MAX_EVENTS = 5000
HEADERS = ["部群", "部門", "受測人", "E-mail", "郵件主旨", "附件檔名", "存取日期", "動作", "來源IP", "Agent"]
ACTIONS = ("開啟郵件", "點閱連結", "開啟附件", "完成訓練", "退信", "未知")
MARKERS = ("proofpoint", "barracuda", "mimecast", "urlscan", "safelinks", "curl/", "wget/", "headless")
DISCLOSURE = "本機分析草稿，尚未覆核或發布；來源紀錄與自動分類不等於已確認的人員行為。"


def _timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            value = datetime(1899, 12, 30) + timedelta(days=value)
        except (ValueError, OverflowError):
            return "", False
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("/", "-").replace("Z", "+00:00"))
        assumed = stamp.tzinfo is None
        if assumed:
            stamp = stamp.replace(tzinfo=timezone(timedelta(hours=8)))
        return stamp.astimezone(timezone.utc).isoformat(), assumed
    except (ValueError, TypeError):
        return "", False


def _workbook_events(content):
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(entries) > 200 or len(names) != len(set(names)) or sum(e.file_size for e in entries) > 32 * 1024 * 1024:
                raise ValueError("WORKBOOK_LIMIT")
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if (path.is_absolute() or ".." in path.parts or any(c in entry.filename for c in "\\:") or entry.flag_bits & 1
                        or entry.file_size > 8 * 1024 * 1024 or entry.file_size > max(1, entry.compress_size) * 500
                        or "externallinks" in entry.filename.lower() or entry.filename.lower().endswith((".bin", ".vba"))):
                    raise ValueError("UNSAFE_WORKBOOK")
                if entry.filename.endswith((".xml", ".rels")):
                    root = SafeET.fromstring(archive.read(entry), forbid_dtd=True, forbid_entities=True, forbid_external=True)
                    if any(node.get("TargetMode") == "External" for node in root.iter()):
                        raise ValueError("EXTERNAL_RELATIONSHIP")
        book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if "rawdata" not in book.sheetnames and len(book.worksheets) != 1:
                raise ValueError("RAWDATA_SHEET_REQUIRED")
            sheet = book["rawdata"] if "rawdata" in book.sheetnames else book.worksheets[0]
            # Do not trust dimension metadata supplied by the workbook.
            sheet.reset_dimensions()
            rows = []
            for number, cells in enumerate(sheet.iter_rows(), 1):
                if number > MAX_EVENTS + 20 or len(cells) > 32 or any(c.data_type == "f" for c in cells):
                    raise ValueError("FORMULA_OR_ROW_LIMIT")
                rows.append([c.value for c in cells])
        finally:
            book.close()
    except Exception as exc:
        raise ImportRejected("WORKBOOK_REJECTED: 需要無公式、巨集、外部連結且符合容量限制的 rawdata XLSX") from exc
    for index, row in enumerate(rows[:20]):
        labels = [str(v or "").strip() for v in row]
        if all(h in labels for h in HEADERS):
            if any(labels.count(h) != 1 for h in HEADERS):
                raise ImportRejected("DUPLICATE_HEADER: rawdata 欄名重複")
            positions = [labels.index(h) for h in HEADERS]
            events = []
            for cells in rows[index + 1:]:
                if not any(v is not None and v != "" for v in cells):
                    continue
                values = [cells[p] if p < len(cells) else "" for p in positions]
                events.append(dict(zip(("businessUnit", "department", "recipientName", "email", "subject", "attachmentName",
                                        "occurredAt", "action", "sourceIp", "userAgent"), values)))
            return events
    raise ImportRejected("RAWDATA_HEADER_MISSING: 缺少標準十欄 rawdata 表頭")


def analyze(content, filename, campaign_name, target_count=None):
    if not content or len(content) > MAX_BYTES:
        raise ImportRejected("FILE_SIZE_LIMIT: 單檔上限 4 MiB，且不可為空檔")
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".xlsx":
        raw, profile = _workbook_events(content), "vendor-rawdata/10-columns"
    elif suffix == ".json":
        try:
            source = _json(content.decode("utf-8-sig"))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise ImportRejected("INVALID_SEA_JSON: 無法解析 SEA 報告 JSON") from exc
        if source.get("schemaVersion") != "2.0" or not isinstance(source.get("events"), list):
            raise ImportRejected("UNSUPPORTED_SEA_SCHEMA: 需要 SEA schemaVersion 2.0 與 events")
        raw, profile = source["events"], "sea-report/2.0"
        # Source aggregates, recipients, delivery claims and rates are not authoritative here.
    else:
        raise ImportRejected("UNSUPPORTED_SOCIAL_FORMAT: 僅接受 rawdata XLSX 或 SEA 2.0 報告 JSON")
    if not raw or len(raw) > MAX_EVENTS:
        raise ImportRejected("EVENT_LIMIT: 每次需有 1 至 5000 筆事件")
    events, seen, quality = [], set(), Counter()
    for row in raw:
        if not isinstance(row, dict):
            raise ImportRejected("INVALID_EVENT: 事件必須是物件")
        event = {key: _text(row.get(key), limit) for key, limit in (
            ("businessUnit", 120), ("department", 120), ("recipientName", 120), ("email", 254),
            ("subject", 300), ("attachmentName", 260), ("sourceIp", 80), ("userAgent", 500))}
        event["email"] = event["email"].lower()
        if event["attachmentName"] == ".無附件":
            event["attachmentName"] = ""
        event["action"] = row.get("action") if row.get("action") in ACTIONS else "未知"
        event["occurredAt"], assumed = _timestamp(row.get("occurredAt"))
        actor = row.get("actorClass", "unknown")
        if actor not in {"unknown", "human_likely", "automated_likely"}:
            raise ImportRejected("INVALID_ACTOR_CLASS: 無效事件分類")
        event["actorClass"] = "automated_likely" if any(m in event["userAgent"].lower() for m in MARKERS) else actor
        quality["assumedTaipeiTimestampRows"] += assumed
        email_valid = bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", event["email"]))
        quality["invalidEmailRows"] += not email_valid
        quality["invalidTimestampRows"] += not event["occurredAt"]
        quality["unknownActionRows"] += event["action"] == "未知"
        quality["attachmentOpenWithoutNameRows"] += event["action"] == "開啟附件" and not event["attachmentName"]
        identity = json.dumps(event, sort_keys=True, ensure_ascii=False)
        duplicate = identity in seen
        seen.add(identity)
        quality["exactDuplicateRows"] += duplicate
        quality["automatedEventCount"] += event["actorClass"] == "automated_likely"
        event["eligible"] = email_valid and bool(event["occurredAt"]) and not duplicate
        event["duplicate"] = duplicate
        events.append(event)
    valid = [e for e in events if e["eligible"]]
    effective = [e for e in valid if e["actorClass"] != "automated_likely"]
    observed = len({e["email"] for e in events if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", e["email"])})
    if target_count is not None and (type(target_count) is not int or target_count < max(1, observed) or target_count > 1_000_000):
        raise ImportRejected("INVALID_DENOMINATOR: 申報總人數需大於等於已觀測人數，且介於 1 至 1000000")
    metrics = {"eventCount": len(events), "eligibleEventCount": len(valid), "observedRecipients": observed,
               "targetCount": target_count, "deliveredCount": None, "automatedEventCount": quality["automatedEventCount"]}
    for action, label in zip(ACTIONS[:4], ("Opened", "Clicked", "AttachmentOpened", "TrainingAcknowledged")):
        count = len({e["email"] for e in effective if e["action"] == action})
        metrics["unique" + label] = count
        metrics["reference" + label + "Rate"] = count / target_count if target_count else None
    aggregates = {}
    for field in ("businessUnit", "department", "subject", "attachmentName"):
        groups = defaultdict(list)
        for event in valid:
            if field == "attachmentName" and not event[field]:
                continue
            groups[event[field] or "未分類"].append(event)
        aggregates[field] = []
        for label, group in sorted(groups.items()):
            behavior = [e for e in group if e["actorClass"] != "automated_likely"]
            aggregates[field].append({"label": label, "observedRecipients": len({e["email"] for e in group}),
                                      **{action: len({e["email"] for e in behavior if e["action"] == action}) for action in ACTIONS[:4]}})
    warnings = [DISCLOSURE, "未取得 DSN／投遞證據，無法確認實際送達；開信可能受圖片代理影響。",
                "自動掃描以來源分類及 Agent 特徵辨識；unknown 仍可能包含自動流量，行為數僅供覆核。",
                "重複、無效 Email／時間事件保留於 Excel，排除行為統計；所有管理摘要使用相同分析結果。",
                "Excel 含人員、Email、來源 IP 與 Agent，限授權稽核；Word／JSON 不含事件及人員明細。"]
    warnings.append("申報分母僅供參考比例，未核定為正式行為率。" if target_count else "未申報完整分母，所有行為比例留空。")
    if quality["assumedTaipeiTimestampRows"]:
        warnings.append("無時區的來源時間依 Asia/Taipei 解讀，原始檔仍為追溯依據。")
    summary = {"schemaVersion": "kuanguard.social-draft/1", "generatorVersion": VERSION,
               "campaignName": _text(campaign_name, 120), "sourceProfile": profile,
               "sourceHash": hashlib.sha256(content).hexdigest(), "metrics": metrics,
               "quality": dict(quality), "aggregates": aggregates, "warnings": warnings,
               "publicationStatus": "draft", "productionReady": False}
    summary["analysisHash"] = hashlib.sha256(json.dumps(summary, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return summary, events


def _cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def bundle(summary, events):
    """Return an in-memory ZIP; no local paths, executables, Office process or outbound requests."""
    book = Workbook()
    book.remove(book.active)

    def sheet(name, headers, rows):
        page = book.create_sheet(name)
        page.append(headers)
        for row in rows:
            page.append([_cell(v) for v in row])
        page.freeze_panes = "A2"
        page.auto_filter.ref = page.dimensions
        for cell in page[1]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = PatternFill("solid", fgColor="163B5C")
        for column in page.columns:
            page.column_dimensions[column[0].column_letter].width = min(50, max(16, max(len(str(c.value or "")) for c in column) + 2))

    sheet("摘要", ["項目", "值"], [["報告", summary["campaignName"]], ["analysisHash", summary["analysisHash"]],
         ["sourceHash", summary["sourceHash"]], *summary["metrics"].items(), *[["限制", w] for w in summary["warnings"]]])
    for field, name in (("businessUnit", "部群分析"), ("department", "部門分析"), ("subject", "主旨分析"), ("attachmentName", "附件分析")):
        sheet(name, ["分類", "觀測人數", *ACTIONS[:4]], [[r["label"], r["observedRecipients"], *[r[a] for a in ACTIONS[:4]]]
                                                        for r in summary["aggregates"][field]])
    columns = ["businessUnit", "department", "recipientName", "email", "subject", "attachmentName", "occurredAt", "action", "sourceIp", "userAgent"]
    sheet("rawdata", [*HEADERS, "事件分類", "可納入分析", "完全重複"],
          [[*[e[k] for k in columns], e["actorClass"], e["eligible"], e["duplicate"]] for e in events])
    sheet("資料品質", ["項目", "列數"], summary["quality"].items())
    workbook = BytesIO()
    book.save(workbook)
    doc = Document()
    doc.styles["Normal"].font.name = "Microsoft JhengHei"
    doc.styles["Normal"].font.size = Pt(10)
    doc.add_heading("KUANGUARD 社交工程結果分析", 0)
    doc.add_paragraph(summary["campaignName"])
    doc.add_paragraph(DISCLOSURE)
    doc.add_paragraph("分析 SHA-256：" + summary["analysisHash"])
    doc.add_heading("整體結果", 1)
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Shading Accent 1"
    labels = {"eventCount": "來源事件", "observedRecipients": "觀測人數", "targetCount": "申報總人數",
              "uniqueOpened": "開信人數", "uniqueClicked": "點閱人數", "uniqueAttachmentOpened": "附件開啟人數",
              "uniqueTrainingAcknowledged": "完成訓練人數", "automatedEventCount": "疑似自動事件"}
    for key, label in labels.items():
        cells = table.add_row().cells
        cells[0].text, cells[1].text = label, str(summary["metrics"][key]) if summary["metrics"][key] is not None else "未提供"
    doc.add_heading("部門觀測摘要", 1)
    table = doc.add_table(rows=1, cols=4)
    table.style = "Light Shading Accent 1"
    for cell, label in zip(table.rows[0].cells, ["部門", "觀測人數", "開信人數", "點閱人數"]):
        cell.text = label
    departments = sorted(summary["aggregates"]["department"], key=lambda r: (-r["點閱連結"], r["label"]))
    for row in departments[:30]:
        for cell, value in zip(table.add_row().cells, [row["label"], row["observedRecipients"], row["開啟郵件"], row["點閱連結"]]):
            cell.text = str(value)
    if len(departments) > 30:
        doc.add_paragraph("本節列出點閱人數最高的 30 個部門；完整分類列於 Excel。")
    doc.add_heading("統計口徑與待覆核事項", 1)
    for warning in summary["warnings"]:
        doc.add_paragraph(warning)
    word = BytesIO()
    doc.save(word)
    files = {"report.docx": word.getvalue(), "summary.xlsx": workbook.getvalue(),
             "analysis.json": json.dumps(summary, ensure_ascii=False, indent=2).encode()}
    manifest = {"generatorVersion": VERSION, "analysisHash": summary["analysisHash"], "sourceHash": summary["sourceHash"],
                "status": "draft", "files": {name: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)} for name, data in files.items()}}
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return output.getvalue()
