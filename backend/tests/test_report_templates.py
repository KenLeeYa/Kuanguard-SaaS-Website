import base64
import csv
from io import BytesIO
from io import StringIO
import json
import zipfile

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import pytest

from kuanguard import models as m
from kuanguard.db import add
from kuanguard.parsers import ImportRejected
from kuanguard.seed import fixed
from kuanguard.template_layout import inspect_template


def template(publisher_style="Company A"):
    doc = Document()
    doc.add_heading(publisher_style, 0)
    for field in ["report_title", "publisher", "disclosure", "source_hash", "snapshot_hash"]:
        p = doc.add_paragraph()
        p.add_run("{{" + field[:3])
        p.add_run(field[3:] + "}}")
    table = doc.add_table(rows=2, cols=3)
    for cell, text in zip(table.rows[0].cells, ["Asset", "Finding", "Recommendation"]):
        cell.text = text
    for cell, text in zip(table.rows[1].cells, ["{{findings.asset}}", "{{findings.title}}", "{{findings.solution}}"]):
        cell.text = text
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def block_template(group="findings"):
    doc = Document(BytesIO(template("Repeated detail layout")))
    old = doc.tables[0]._tbl
    old.getparent().remove(old)
    heading = doc.add_heading("弱點：{{findings.title}}", 1)
    table = doc.add_table(rows=4, cols=2)
    table.style = "Table Grid"
    for row, label, field in zip(table.rows, ["資產", "說明", "建議", "出具單位"],
                                  ["findings.asset", "findings.description", "findings.solution", "publisher"]):
        row.cells[0].text = label
        row.cells[1].text = "{{" + field + "}}"
    note = doc.add_paragraph("證據：{{findings.evidence}}")
    block = OxmlElement("w:sdt")
    props = OxmlElement("w:sdtPr")
    tag = OxmlElement("w:tag")
    tag.set(qn("w:val"), "kuanguard:repeat:" + group)
    props.append(tag)
    block.append(props)
    content = OxmlElement("w:sdtContent")
    heading._p.addprevious(block)
    for node in (heading._p, table._tbl, note._p):
        content.append(node)
    block.append(content)
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def owner(platform):
    from kuanguard.seed import seed_owner_increment
    with platform["engine"].begin() as conn:
        seed_owner_increment(conn)
    return platform["login"]("owner-a")


def post(client, path, payload, key):
    return client.post(path, json=payload, headers={"Idempotency-Key": key})


def upload(client, project, key="company", scope="issuer", name="Layout A", service="VA"):
    payload = dict(project_id=project, service_code=service, scope_kind=scope, issuer_key="issuer-a", template_key=key,
                   publisher="數聯資安股份有限公司", name=name, filename="template.docx", content_base64=base64.b64encode(template(name)).decode())
    result = post(client, "/internal/report-templates/versions", payload, f"upload-{key}-{name}")
    assert result.status_code == 200, result.text
    return result.json()


def policy(client, project, version, kind, revision=0):
    payload = dict(project_id=project, service_code="VA", scope_kind=kind, issuer_key="issuer-a",
                   template_version_id=version, expected_revision=revision)
    result = post(client, "/internal/report-templates/policies", payload, f"policy-{kind}-{revision}-{version}")
    assert result.status_code == 200, result.text
    return result.json()


def draft(project):
    return dict(project_id=project, service_code="VA", filename="input.csv",
                content_base64=base64.b64encode(b"plugin_id,name,severity,target,solution\np1,Finding,High,192.0.2.1,Repair\n").decode())


def test_company_default_project_override_and_pinned_download(platform):
    client = owner(platform)
    project = client.get("/internal/projects").json()["items"][0]["id"]
    a = upload(client, project)
    policy(client, project, a["id"], "issuer")
    policy(client, project, None, "project")
    payload = draft(project)
    preview = client.post("/internal/assessment-drafts/preview", json=payload)
    assert preview.status_code == 200, preview.text
    first = preview.json()
    assert first["metadata"]["report_options"]["template"]["mapping_version"] == "kuanguard-template-fields/1"
    assert first["metadata"]["report_options"]["template"]["id"] == a["id"]
    b = upload(client, project, name="Layout B")
    assert b["version"] == 2
    policy(client, project, b["id"], "issuer", 1)
    # Explicit preview binding survives a default update and retains the publisher.
    result = client.post("/internal/assessment-drafts/download", json={**payload, "template_version_id": a["id"], "analysis_hash": first["analysisHash"]})
    assert result.status_code == 200, result.text
    with zipfile.ZipFile(BytesIO(result.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        doc = Document(BytesIO(archive.read("report.docx")))
        text = "\n".join(p.text for p in doc.paragraphs)
        assert "Layout A" in text and "數聯資安股份有限公司" in text and "{{" not in text
        assert doc.tables[0].rows[1].cells[0].text == "192.0.2.1"
        assert manifest["report_options"]["template"]["sha256"] == a["sha256"]
    changed = client.post("/internal/assessment-drafts/download", json={**payload, "analysis_hash": first["analysisHash"]})
    assert changed.status_code == 409
    custom = upload(client, project, key="project", scope="project", name="Project Layout")
    policy(client, project, custom["id"], "project", 1)
    fresh = client.post("/internal/assessment-drafts/preview", json=payload).json()
    assert fresh["metadata"]["report_options"]["template"]["id"] == custom["id"]
    stale = post(client, "/internal/report-templates/policies", dict(project_id=project, service_code="VA", scope_kind="project", issuer_key="issuer-a", template_version_id=None, expected_revision=0), "stale")
    assert stale.status_code == 409


def test_template_authorization_and_project_scope(platform):
    client = owner(platform)
    project = client.get("/internal/projects").json()["items"][0]["id"]
    custom = upload(client, project, scope="project")
    assert "content_base64" not in client.get(f"/internal/report-templates?project_id={project}&service_code=VA").text
    for profile in ["customer-a", "customer-b"]:
        denied = platform["login"](profile)
        assert denied.get(f"/internal/report-templates?project_id={project}&service_code=VA").status_code == 403
    with platform["engine"].begin() as conn:
        other = add(conn, m.projects, fixed("tenant-a"), name="Other project")
        add(conn, m.grants, fixed("tenant-a"), user_id=fixed("owner-a"), resource_id=other["id"], scope="project")
    other_preview = client.post("/internal/assessment-drafts/preview", json={**draft(other["id"]), "template_version_id": custom["id"]})
    assert other_preview.status_code == 404
    assert client.get(f"/internal/report-templates?project_id={fixed('missing')}&service_code=VA").status_code == 404
    wrong_service = client.post("/internal/assessment-drafts/preview", json={**draft(project), "service_code": "WVA", "template_version_id": custom["id"]})
    assert wrong_service.status_code == 404
    with platform["engine"].begin() as conn:
        add(conn, m.memberships, tenant_id=fixed("tenant-b"), user_id=fixed("customer-b"), role="pm", active=True)
    foreign = platform["login"]("customer-b")
    foreign_project = fixed("project-b")
    denied = foreign.post("/internal/assessment-drafts/preview", json={**draft(foreign_project), "template_version_id": custom["id"]})
    assert denied.status_code == 404


def test_invalid_and_active_templates_are_rejected():
    with pytest.raises(ImportRejected):
        inspect_template(b"not a docx")
    source = template()
    for old, new in [(b"findings.title", b"report_date"), (b"findings.title", b"findings.invalid")]:
        out = BytesIO()
        with zipfile.ZipFile(BytesIO(source)) as archive, zipfile.ZipFile(out, "w") as result:
            for name in archive.namelist():
                result.writestr(name, archive.read(name).replace(old, new))
        with pytest.raises(ImportRejected):
            inspect_template(out.getvalue())
    out = BytesIO()
    with zipfile.ZipFile(BytesIO(source)) as archive, zipfile.ZipFile(out, "w") as result:
        for name in archive.namelist():
            result.writestr(name, archive.read(name))
        result.writestr("word/vbaProject.bin", b"never execute")
    with pytest.raises(ImportRejected):
        inspect_template(out.getvalue())


def test_empty_and_long_data_preserve_layout_parts_and_all_rows():
    from kuanguard.assessment_drafts import analyze, DISCLOSURE
    from kuanguard.template_layout import render
    template_bytes = template("Different issuer layout")
    for count in (0, 80):
        source = "plugin_id,name,severity,target,solution\n" + "".join(
            f"p{i},Finding {i},High,192.0.2.1,{('長改善說明 ' * 100).strip()}\n" for i in range(count))
        snapshot = analyze(source.encode(), "input.csv", "VA", "Synthetic project", [])
        result = render(template_bytes, snapshot, "Second issuer", DISCLOSURE)
        doc = Document(BytesIO(result))
        assert len(doc.tables[0].rows) == 1 + max(count, 1)
        if count:
            assert doc.tables[0].rows[-1].cells[-1].text == ('長改善說明 ' * 100).strip()
        else:
            assert doc.tables[0].rows[1].cells[0].text == "無來源紀錄"
        with zipfile.ZipFile(BytesIO(template_bytes)) as before, zipfile.ZipFile(BytesIO(result)) as after:
            for name in before.namelist():
                if name != "word/document.xml":
                    assert before.read(name) == after.read(name)


def test_increment_is_idempotent_and_template_history_is_immutable(platform):
    import importlib.util
    from pathlib import Path
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    spec = importlib.util.spec_from_file_location("template_migration", Path(__file__).resolve().parents[2] / "scripts/migrate.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with platform["engine"].begin() as conn:
        conn.execute(text("CREATE TABLE schema_revisions(version TEXT PRIMARY KEY)"))
        migration.upgrade_report_templates(conn)
        migration.upgrade_report_templates(conn)
        assert conn.execute(text("SELECT COUNT(*) FROM schema_revisions")).scalar() == 1
    client = owner(platform)
    project = client.get("/internal/projects").json()["items"][0]["id"]
    row = upload(client, project)
    for operation in (m.report_template_versions.update().values(publisher="Overwrite"), m.report_template_versions.delete()):
        with pytest.raises(IntegrityError), platform["engine"].begin() as conn:
            conn.execute(operation.where(m.report_template_versions.c.id == row["id"]))


def test_wva_template_download_uses_source_statistics(platform):
    from pathlib import Path
    client = owner(platform)
    project = client.get("/internal/projects").json()["items"][0]["id"]
    uploaded = upload(client, project, service="WVA")
    source = Path(__file__).resolve().parents[2] / "samples/reports/inputs/wva_initial.xml"
    payload = dict(project_id=project, service_code="WVA", filename=source.name,
                   content_base64=base64.b64encode(source.read_bytes()).decode(), template_version_id=uploaded["id"])
    response = client.post("/internal/assessment-drafts/preview", json=payload)
    assert response.status_code == 200, response.text
    preview = response.json()
    result = client.post("/internal/assessment-drafts/download", json={**payload, "analysis_hash": preview["analysisHash"]})
    assert result.status_code == 200, result.text
    with zipfile.ZipFile(BytesIO(result.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["statistics"] == preview["statistics"]
        assert manifest["layout_profile"] == "kuanguard-template-fields/1"
        assert len(Document(BytesIO(archive.read("report.docx"))).tables[0].rows) == 3


@pytest.mark.parametrize("service", ["VA", "WVA"])
def test_detail_blocks_through_upload_preview_download(platform, service):
    from pathlib import Path
    client = owner(platform)
    project = client.get("/internal/projects").json()["items"][0]["id"]
    raw = block_template()
    uploaded = post(client, "/internal/report-templates/versions", dict(project_id=project,
        service_code=service, scope_kind="project", issuer_key="blocks", template_key="details", publisher="數聯資安股份有限公司",
        name="多段弱點明細", filename="details.docx", content_base64=base64.b64encode(raw).decode()), "block-upload")
    assert uploaded.status_code == 200, uploaded.text
    source = Path(__file__).resolve().parents[2] / "samples/reports/inputs" / ("va_initial.nessus" if service == "VA" else "wva_initial.xml")
    payload = dict(project_id=project, service_code=service, filename=source.name,
        content_base64=base64.b64encode(source.read_bytes()).decode(), template_version_id=uploaded.json()["id"])
    preview = client.post("/internal/assessment-drafts/preview", json=payload)
    assert preview.status_code == 200, preview.text
    snapshot = preview.json()
    assert snapshot["metadata"]["report_options"]["template"]["mapping_version"] == "kuanguard-template-fields/2"
    download = client.post("/internal/assessment-drafts/download", json={**payload, "analysis_hash": snapshot["analysisHash"]})
    assert download.status_code == 200, download.text
    with zipfile.ZipFile(BytesIO(download.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["statistics"] == snapshot["statistics"]
        assert manifest["layout_profile"] == "kuanguard-template-fields/2"
        doc = Document(BytesIO(archive.read("report.docx")))
        findings = list(csv.DictReader(StringIO(archive.read("all.csv").decode("utf-8-sig"))))
        assert len(doc.tables) == len(findings) == (3 if service == "VA" else 2)
        for table, finding in zip(doc.tables, findings):
            assert len(table.rows) == 4
            assert table.rows[0].cells[1].text == finding["asset"]
            assert table.rows[1].cells[1].text == finding["description"]
            assert table.rows[2].cells[1].text == finding["solution"]
            assert table.rows[3].cells[1].text == "數聯資安股份有限公司"


def test_block_empty_and_literal_source_fields_are_not_reinterpreted():
    from kuanguard.assessment_drafts import analyze, DISCLOSURE
    from kuanguard.template_layout import render
    for source in ("plugin_id,name,severity,target,solution\n", "plugin_id,name,severity,target,solution\np1,{{publisher}},High,192.0.2.1,{{snapshot_hash}}\n"):
        snapshot = analyze(source.encode(), "input.csv", "VA", "Synthetic project", [])
        for raw in (template(), block_template()):
            result = render(raw, snapshot, "Company", DISCLOSURE)
            doc = Document(BytesIO(result))
            texts = "\n".join(doc.element.xpath(".//w:t/text()"))
            if snapshot["findings"]:
                assert "{{publisher}}" in texts and "{{snapshot_hash}}" in texts
            else:
                assert "無來源紀錄" in texts and "None" not in texts
            with zipfile.ZipFile(BytesIO(raw)) as before, zipfile.ZipFile(BytesIO(result)) as after:
                for name in before.namelist():
                    if name != "word/document.xml":
                        assert before.read(name) == after.read(name)


@pytest.mark.parametrize("invalid", ["unknown", "mixed", "nested", "section", "bookmark", "binding"])
def test_invalid_detail_blocks_are_rejected(invalid):
    raw = block_template("unrecognized" if invalid == "unknown" else "findings")
    out = BytesIO()
    with zipfile.ZipFile(BytesIO(raw)) as archive, zipfile.ZipFile(out, "w") as result:
        for name in archive.namelist():
            data = archive.read(name)
            if name == "word/document.xml":
                if invalid == "mixed":
                    data = data.replace(b"findings.evidence", b"assets.asset")
                elif invalid != "unknown":
                    fragment = {"nested": b"<w:sdt/>", "section": b"<w:p><w:pPr><w:sectPr/></w:pPr></w:p>",
                        "bookmark": b'<w:p><w:bookmarkStart w:id="1" w:name="copy"/></w:p>',
                        "binding": b'<w:p><w:sdt><w:sdtPr><w:dataBinding w:xpath="/root"/></w:sdtPr></w:sdt></w:p>'}[invalid]
                    data = data.replace(b"</w:sdtContent>", fragment + b"</w:sdtContent>")
            result.writestr(name, data)
    with pytest.raises(ImportRejected):
        inspect_template(out.getvalue())


def test_block_expansion_is_bounded(monkeypatch):
    from kuanguard.assessment_drafts import analyze, DISCLOSURE
    from kuanguard import template_layout
    raw = block_template()
    snapshot = analyze(b"plugin_id,name,severity,target\np1,Finding,High,192.0.2.1\n", "input.csv", "VA", "Project", [])
    monkeypatch.setattr(template_layout, "MAX_RENDER_BYTES", 1)
    with pytest.raises(ImportRejected, match="32 MiB"):
        template_layout.render(raw, snapshot, "Company", DISCLOSURE)


def test_many_detail_blocks_keep_record_order_and_long_text():
    from kuanguard.assessment_drafts import analyze, DISCLOSURE
    from kuanguard.template_layout import render
    source = "plugin_id,name,severity,target,solution\n" + "".join(
        f"p{i},Finding {i},High,192.0.2.1,{('長改善說明 ' * 120).strip()}\n" for i in range(20))
    snapshot = analyze(source.encode(), "input.csv", "VA", "Project", [])
    doc = Document(BytesIO(render(block_template(), snapshot, "Company", DISCLOSURE)))
    assert len(doc.tables) == 20
    headings = [p.text for p in doc.paragraphs if p.text.startswith("弱點：")]
    assert headings == ["弱點：" + f["title"] for f in snapshot["findings"]]
    for table in doc.tables:
        assert len(table.rows) == 4 and table.style.name == "Table Grid"
        assert table.rows[2].cells[1].text == ('長改善說明 ' * 120).strip()
