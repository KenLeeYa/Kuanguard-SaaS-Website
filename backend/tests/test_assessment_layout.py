import base64
import copy
import csv
from io import BytesIO, StringIO
import json
import zipfile

from docx import Document
from docx.oxml.ns import qn
from openpyxl import load_workbook
import pytest

from kuanguard.assessment_drafts import analyze, bundle
from kuanguard.assessment_layout import CHAPTERS, PROFILE
from kuanguard.parsers import ImportRejected, parse_assessment


def nessus(evidence):
    return ("<NessusClientData_v2><Report><ReportHost name='192.0.2.10'><HostProperties>"
            "<tag name='HOST_START'>2026-01-01</tag><tag name='HOST_END'>2026-01-02</tag></HostProperties>"
            "<ReportItem pluginID='1' pluginName='合成弱點' severity='3' port='443' protocol='tcp'>"
            f"<plugin_output>{evidence}</plugin_output></ReportItem></ReportHost></Report></NessusClientData_v2>").encode()


def test_nessus_long_evidence_is_local_bounded_and_preserved_in_csv():
    evidence = "A" * 122298
    source = nessus(evidence)
    assert parse_assessment('scan.nessus', source, 'VA', [])['errors']
    snapshot = analyze(source, 'scan.nessus', 'VA', '合成專案', ['192.0.2.10'])
    assert snapshot['statistics']['completed_asset_count'] == 1
    with zipfile.ZipFile(BytesIO(bundle(snapshot))) as z:
        csv.field_size_limit(300000)
        rows = list(csv.DictReader(StringIO(z.read('all.csv').decode('utf-8-sig'))))
        assert rows[0]['evidence'] == evidence
        workbook = load_workbook(BytesIO(z.read('summary.xlsx')))
        assert 'Excel 單格上限' in workbook['弱點明細']['J2'].value
        workbook.close()
    with pytest.raises(ImportRejected, match='FIELD_TOO_LARGE'):
        analyze(nessus('A' * (256 * 1024 + 1)), 'scan.nessus', 'VA', '合成專案', [])
    with pytest.raises(ImportRejected, match='UNSAFE_XML'):
        analyze(b'<!DOCTYPE x [<!ENTITY a "bad">]>' + source, 'scan.nessus', 'VA', '合成專案', [])


def test_chapter_layout_counts_fonts_and_trace_without_reference_data():
    content = ('Plugin ID,Host,Risk,Name,Description,Solution\n'
               '1,192.0.2.1,High,合成高風險,來源說明,=修補提示\n'
               '2,192.0.2.1,None,資訊說明,資訊來源,\n'
               '3,192.0.2.2,Other,待確認,未知來源,\n').encode()
    snapshot = analyze(content, 'scan.csv', 'VA', '合成專案', [], {'report_title':'格式驗證', 'report_date':'2026-09-12'})
    with zipfile.ZipFile(BytesIO(bundle(snapshot))) as z:
        manifest = json.loads(z.read('manifest.json'))
        assert manifest['layout_profile'] == PROFILE
        assert manifest['visual_review'] == 'not_performed_by_server'
        doc = Document(BytesIO(z.read('report.docx')))
        text = '\n'.join(p.text for p in doc.paragraphs)
        assert all(name in text for name in CHAPTERS)
        assert text.count('N/A') == 3
        assert '數聯資安' not in text and '{CustomerName}' not in text
        assert '來源說明：來源說明' in text and '来源' not in text
        assert snapshot['snapshot_hash'] in text and '2026-09-12' in text
        assert doc.sections[0].page_width.twips == 11906
        assert doc.styles['Normal'].font.size.pt == 14
        assert doc.styles['Normal'].element.rPr.rFonts.get(qn('w:eastAsia')) == '標楷體'
        assert doc.styles['Title'].element.pPr.find(qn('w:pBdr')) is None
        assert doc.styles['Heading 1'].element.rPr.rFonts.get(qn('w:eastAsiaTheme')) is None
        assert all(t.rows[0]._tr.trPr.find(qn('w:tblHeader')) is not None for t in doc.tables)
        book = load_workbook(BytesIO(z.read('summary.xlsx')))
        summary = dict(book['風險總覽'].values)
        assert summary['High'] == 1 and summary['Informational'] == 1 and summary['Unknown'] == 1
        assert book['弱點種類']['G2'].data_type == 's' and book['弱點種類']['G2'].value.startswith("'")
        assert book['弱點明細'].max_row == 4
        book.close()
    changed = copy.deepcopy(snapshot)
    changed['statistics']['occurrence_count'] = 0
    with pytest.raises(ValueError, match='SNAPSHOT_HASH_MISMATCH'):
        bundle(changed)


def test_report_metadata_changes_require_new_preview_and_invalid_dates_reject(platform):
    client = platform['login']('owner-a')
    project = client.get('/internal/projects').json()['items'][0]['id']
    payload = {'project_id':project, 'filename':'scan.nessus', 'content_base64':base64.b64encode(nessus('Evidence')).decode(),
               'service_code':'VA', 'report_title':'封面抬頭', 'report_date':'2026-09-12'}
    response = client.post('/internal/assessment-drafts/preview', json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data['metadata']['report_options'] == {'report_title':'封面抬頭','report_date':'2026-09-12'}
    for change in ({'report_title':'changed'}, {'report_date':'2026-09-13'}):
        assert client.post('/internal/assessment-drafts/download', json={**payload, **change, 'analysis_hash':data['analysisHash']}).status_code == 409
    assert client.post('/internal/assessment-drafts/preview', json={**payload, 'report_date':'2026-02-30'}).status_code == 422
    assert client.post('/internal/assessment-drafts/preview', json={**payload, 'report_title':'bad\x01'}).status_code == 422
    customer = platform['login']('customer-a')
    assert customer.post('/internal/assessment-drafts/preview', json=payload).status_code == 403
