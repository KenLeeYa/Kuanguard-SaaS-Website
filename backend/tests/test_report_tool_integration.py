import base64
import hashlib
from io import BytesIO
import json
import zipfile

import pytest
from openpyxl import Workbook, load_workbook

from kuanguard.parsers import ImportRejected, parse_assessment
from kuanguard.reports import build_snapshot, generate_bundle
from kuanguard.social_reports import HEADERS, analyze, bundle


APPSCAN = b'''<xml-report><url-group><item id="u1"><name>https://app.example/a?token=synthetic</name></item>
<item id="u2"><name>https://zero.example</name></item></url-group>
<issue-type-group><item id="t1"><name>Synthetic XSS</name><advisory><ref>a1</ref></advisory><fix-recommendation><ref>f1</ref></fix-recommendation></item></issue-type-group>
<advisory-group><item id="a1"><advisory><testTechnicalDescription>Source description</testTechnicalDescription></advisory></item></advisory-group>
<fix-recommendation-group><item id="f1"><general><fixRecommendation>Encode output</fixRecommendation></general></item></fix-recommendation-group>
<issue-group><item id="i1"><severity>High</severity><issue-type><ref>t1</ref></issue-type><url><ref>u1</ref></url><variant-group><item id="v1" /></variant-group></item></issue-group></xml-report>'''


def event(**extra):
    return {"businessUnit": "合成總部", "department": "合成部門", "recipientName": "合成人員",
            "email": "one@staff.example", "subject": "合成主旨", "attachmentName": "",
            "occurredAt": "2026-09-11T09:30:00+08:00", "action": "點閱連結", "sourceIp": "192.0.2.1",
            "userAgent": "Synthetic mail client", **extra}


def sea(events=None, **extra):
    return json.dumps({"schemaVersion": "2.0", "events": [event()] if events is None else events, **extra}, ensure_ascii=False).encode()


def workbook(rows=None):
    book = Workbook()
    book.active.title = "rawdata"
    book.active.append(HEADERS)
    for row in rows or [["合成總部", "合成部門", "合成人員", "one@staff.example", "合成主旨", "", "2026-09-11 09:30:00", "點閱連結", "192.0.2.1", "Synthetic mail client"]]:
        book.active.append(row)
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def test_appscan_reference_groups_preserve_source_severities_and_unproven_scope():
    for severity, expected in [(b"High", "High"), (b"None", "Informational"), ("參考資訊".encode(), "Informational"), (b"vendor-new-risk", "Unknown")]:
        parsed = parse_assessment("scan.xml", APPSCAN.replace(b"High", severity), "WVA", ["https://app.example", "https://planned.example"])
        assert not parsed["errors"]
        finding = parsed["findings"][0]
        assert finding["severity"] == expected
        assert finding["description"] == "Source description" and finding["solution"] == "Encode output"
        assert "synthetic" not in finding["location"] and finding["variant_count"] == 1
        assert {r["asset"]: r["status"] for r in parsed["coverage"]} == {"https://app.example": "insufficient", "https://zero.example": "insufficient", "https://planned.example": "not_tested"}


@pytest.mark.parametrize("data", [APPSCAN.replace(b"<ref>u1</ref>", b"<ref>missing</ref>"),
    APPSCAN.replace(b'<item id="u2">', b'<item id="u1">'), APPSCAN.replace(b'</issue-group>', b'<item /></issue-group>'),
    b'<!DOCTYPE xml-report [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + APPSCAN,
    APPSCAN[:-8]])
def test_appscan_rejects_broken_or_unsafe_source_without_partial_results(data):
    result = parse_assessment("scan.xml", data, "WVA", [])
    assert result["errors"] and result["findings"] == [] and result["coverage"] == []


def test_appscan_distinct_source_issues_do_not_collapse():
    part = APPSCAN[APPSCAN.index(b'<item id="i1">'):APPSCAN.index(b'</issue-group>')]
    data = APPSCAN.replace(b'</issue-group>', part.replace(b'id="i1"', b'id="i2"') + b'</issue-group>')
    result = parse_assessment("scan.xml", data, "WVA", [])
    assert not result["errors"] and len(result["findings"]) == 2


@pytest.mark.parametrize("service,data", [
    ("WVA", b'Plugin,Plugin Name,Severity,TargetUrl\np1,Sample,High,https://app.example/a\n'),
    ("VA", b'plugin_id,name,severity,target,port,protocol\np1,Sample,High,192.0.2.1,443,tcp\n'),
    ("WVA", b'plugin_id,name,severity,target\np1,Sample,High,https://app.example/a\n')])
def test_reporttool_csv_formats_flow_into_existing_report_bundle(service, data, tmp_path):
    parsed = parse_assessment("all.csv", data, service, [])
    assert not parsed["errors"] and len(parsed["findings"]) == 1
    snapshot = build_snapshot(parsed, {"service_code": service, "synthetic": True,
                                      "reviewer_id": "synthetic-reviewer", "reviewed_at": "2026-09-11T00:00:00Z"})
    generate_bundle(snapshot, tmp_path / "bundle")
    assert all((tmp_path / "bundle" / name).is_file() for name in ("report.docx", "report.pdf", "summary.xlsx", "summary.pptx", "all.csv", "manifest.json"))
    assert snapshot["statistics"]["occurrence_count"] == 1
    assert snapshot["statistics"]["completed_asset_count"] == 0


def test_social_recomputes_untrusted_metrics_and_excludes_invalid_duplicate_automated_rows():
    events = [event(), event(), event(email="bot@staff.example", userAgent="Proofpoint"),
              event(email="bad"), event(email="two@staff.example", occurredAt="bad"),
              event(email="three@staff.example", action="開啟附件")]
    summary, rows = analyze(sea(events, metrics={"uniqueClicked": 9999}, targetCount=1), "report.json", "合成分析")
    assert summary["metrics"]["eventCount"] == 6
    assert summary["metrics"]["uniqueClicked"] == 1
    assert summary["metrics"]["uniqueAttachmentOpened"] == 1
    assert summary["metrics"]["targetCount"] is None and summary["metrics"]["referenceClickedRate"] is None
    assert summary["quality"]["exactDuplicateRows"] == 1
    assert summary["quality"]["invalidEmailRows"] == summary["quality"]["invalidTimestampRows"] == 1
    assert summary["quality"]["attachmentOpenWithoutNameRows"] == 1
    assert len(rows) == 6 and summary["publicationStatus"] == "draft"
    with pytest.raises(ImportRejected, match="INVALID_DENOMINATOR"):
        analyze(sea(events), "report.json", "分析", 1)


def test_workbook_bridge_matches_sea_and_preserves_privacy_and_hashes():
    summary, rows = analyze(workbook(), "rawdata.xlsx", "合成分析", 2)
    source, _ = analyze(sea(), "report.json", "合成分析", 2)
    assert summary["metrics"] == source["metrics"]
    assert summary["metrics"]["referenceClickedRate"] == 0.5
    assert summary["quality"]["assumedTaipeiTimestampRows"] == 1
    with zipfile.ZipFile(BytesIO(bundle(summary, rows))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for name, info in manifest["files"].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == info["sha256"]
        assert "one@staff.example" not in archive.read("analysis.json").decode()
        with zipfile.ZipFile(BytesIO(archive.read("report.docx"))) as word:
            xml = word.read("word/document.xml").decode()
            assert "one@staff.example" not in xml and "192.0.2.1" not in xml
        book = load_workbook(BytesIO(archive.read("summary.xlsx")))
        assert book["rawdata"]["D2"].value == "one@staff.example"
        assert book["部門分析"]["D2"].value == 1


def test_formula_input_is_rejected_and_output_is_inert():
    with pytest.raises(ImportRejected, match="WORKBOOK_REJECTED"):
        analyze(workbook([["=1+1", *[""] * 9]]), "rawdata.xlsx", "分析")
    summary, rows = analyze(sea([event(department="=HYPERLINK()")]), "report.json", "分析")
    with zipfile.ZipFile(BytesIO(bundle(summary, rows))) as archive:
        book = load_workbook(BytesIO(archive.read("summary.xlsx")))
        assert book["部門分析"]["A2"].data_type == "s"
        assert book["部門分析"]["A2"].value.startswith("'")


def test_social_http_preview_download_scope_csrf_no_database_artifacts(platform, monkeypatch):
    from kuanguard.seed import fixed
    from kuanguard.config import settings
    from kuanguard import models as m
    from sqlalchemy import select, func
    client = platform["login"]("owner-a")
    projects = client.get("/internal/projects").json()["items"]
    payload = {"project_id": projects[0]["id"], "filename": "rawdata.xlsx", "campaign_name": "合成社交結果",
               "content_base64": base64.b64encode(workbook()).decode()}
    preview = client.post("/internal/social-reports/preview", json=payload)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    download = client.post("/internal/social-reports/download", json={**payload, "analysis_hash": data["analysisHash"]})
    assert download.status_code == 200 and download.content.startswith(b"PK")
    assert download.headers["cache-control"] == "private, no-store"
    assert client.post("/internal/social-reports/download", json={**payload, "campaign_name": "已修改", "analysis_hash": data["analysisHash"]}).status_code == 409
    assert client.post("/internal/social-reports/preview", json={**payload, "project_id": fixed("project-b")}).status_code == 404
    assert client.post("/internal/social-reports/preview", json=payload, headers={"x-csrf-token": "bad"}).status_code == 403
    customer = platform["login"]("customer-a")
    assert customer.post("/internal/social-reports/preview", json=payload).status_code == 403
    with platform["engine"].connect() as conn:
        assert conn.execute(select(func.count()).select_from(m.report_jobs)).scalar() == 0
        assert conn.execute(select(func.count()).select_from(m.raw_events)).scalar() == 0
    assert not list((platform["tmp"] / "objects").rglob("*"))
    config = settings()
    monkeypatch.setattr(config, "deployment_surface", "internal")
    # Direct invocation tests the local-only gate independently of the earlier Access boundary.
    from kuanguard.social_report_routes import prepare, SocialReportInput
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        prepare(SocialReportInput(**payload), None, None)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("service,filename,content", [
    ("WVA", "scan.xml", APPSCAN),
    ("VA", "scan.csv", b"Plugin ID,Host,Risk,Name\n1,192.0.2.1,High,Synthetic finding\n")])
def test_local_va_wva_draft_http_and_artifact_consistency(platform, service, filename, content):
    from kuanguard.assessment_drafts import analyze as draft_analyze
    from kuanguard.reports import _verify_snapshot
    from kuanguard.seed import fixed
    client = platform["login"]("owner-a")
    project = client.get("/internal/projects").json()["items"][0]
    payload = {"project_id": project["id"], "filename": filename, "service_code": service,
               "content_base64": base64.b64encode(content).decode(), "planned_assets": []}
    preview = client.post("/internal/assessment-drafts/preview", json=payload)
    assert preview.status_code == 200, preview.text
    parsed = preview.json()
    result = client.post("/internal/assessment-drafts/download", json={**payload, "analysis_hash": parsed["analysisHash"]})
    assert result.status_code == 200, result.text[:100]
    with zipfile.ZipFile(BytesIO(result.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["statistics"] == parsed["statistics"]
        assert manifest["review_approved"] is False and manifest["status"] == "draft"
        for name, receipt in manifest["files"].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == receipt["sha256"]
        book = load_workbook(BytesIO(archive.read("summary.xlsx")))
        assert book["弱點明細"].max_row == 2
        with zipfile.ZipFile(BytesIO(archive.read("report.docx"))) as word:
            assert "未經技術覆核" in word.read("word/document.xml").decode()
    assert client.post("/internal/assessment-drafts/download", json={**payload, "planned_assets": ["https://changed.example"], "analysis_hash": parsed["analysisHash"]}).status_code == 409
    assert client.post("/internal/assessment-drafts/preview", json={**payload, "project_id": fixed("project-b")}).status_code == 404
    snapshot = draft_analyze(content, filename, service, project["name"], [])
    assert snapshot["synthetic"] is False
    with pytest.raises(ValueError, match="REVIEW_REQUIRED"):
        _verify_snapshot(snapshot)


@pytest.mark.parametrize("change", [lambda value: value.replace(b"<url-group>", b"<url-group><script/>"),
                                    lambda value: value.replace(b'<xml-report>', b'<xml-report><issue-group/>')])
def test_reference_xml_never_accepts_ambiguous_or_active_groups(change):
    result = parse_assessment("scan.xml", change(APPSCAN), "WVA", [])
    assert result["errors"] and not result["findings"]


def test_cve_and_evidence_variants_are_preserved_while_instances_are_counted_once():
    source = b"Plugin ID,Host,Risk,Name,CVE,Plugin Output\n1,192.0.2.1,High,Synthetic,CVE-2026-1001,Evidence A\n1,192.0.2.1,High,Synthetic,CVE-2026-1002,Evidence B\n"
    result = parse_assessment("scan.csv", source, "VA", [])
    assert not result["errors"] and len(result["findings"]) == 1
    assert result["metadata"]["raw_severity_counts"]["High"] == 2
    assert result["metadata"]["duplicate_rows"] == 1
    assert {v["cve"] for v in result["findings"][0]["source_variants"]} == {"CVE-2026-1001", "CVE-2026-1002"}
    from kuanguard.assessment_drafts import analyze as draft_analyze, bundle as draft_bundle
    snapshot = draft_analyze(source, "scan.csv", "VA", "合成測試", [])
    with zipfile.ZipFile(BytesIO(draft_bundle(snapshot))) as archive:
        variants = json.loads(archive.read("source-variants.json"))
        assert {v["evidence"] for v in variants[0]["variants"]} == {"Evidence A", "Evidence B"}


def test_larger_draft_limits_do_not_change_standard_import_limits():
    row = b"1,192.0.2.1,High,Synthetic\n"
    source = b"Plugin ID,Host,Risk,Name\n" + row * 20001
    assert parse_assessment("scan.csv", source, "VA", [])["errors"]
    from kuanguard.assessment_drafts import analyze as draft_analyze
    draft = draft_analyze(source, "scan.csv", "VA", "合成大檔", [])
    assert draft["metadata"]["raw_rows"] == 20001
    assert draft["metadata"]["duplicate_rows"] == 20000
