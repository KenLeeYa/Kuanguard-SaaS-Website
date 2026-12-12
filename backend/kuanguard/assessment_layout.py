"""VA/WVA chapter layout derived from the supplied report references, without their case data."""
from collections import defaultdict
from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Twips, RGBColor

PROFILE = "kuanguard-va-wva-chapters/1.1"
CHAPTERS = ("執行結果摘要說明", "執行計畫", "執行情形", "結果建議", "結論", "附錄")


def grouped_findings(snapshot):
    groups = defaultdict(list)
    for finding in snapshot["findings"]:
        key = tuple(finding.get(k, "") for k in ("severity", "method", "source_id", "title", "description", "solution"))
        groups[key].append(finding)
    return groups


def render(snapshot, levels, statuses, disclosure):
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Twips(11906), Twips(16838)
    section.top_margin = section.bottom_margin = Twips(1418)
    section.left_margin = section.right_margin = Twips(1134)
    section.header_distance, section.footer_distance = Twips(680), Twips(680)
    for name, size in (("Normal", 14), ("Title", 24), ("Heading 1", 16), ("Heading 2", 14), ("Heading 3", 14)):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        fonts = style.element.get_or_add_rPr().rFonts
        for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn("w:" + attribute), None)
        fonts.set(qn("w:eastAsia"), "標楷體")
        borders = style.element.get_or_add_pPr().find(qn("w:pBdr"))
        if borders is not None:
            borders.getparent().remove(borders)
        style.paragraph_format.line_spacing = 1.25
        style.paragraph_format.space_after = Pt(6)
        if name != "Normal":
            style.font.bold = True
            style.paragraph_format.keep_with_next = True
    doc.core_properties.author = "KUANGUARD"
    doc.core_properties.title = f"{snapshot['service_code']} 弱點掃描結果報告"
    doc.core_properties.subject = "未覆核檢測結果"
    header = section.header.paragraphs[0]
    header.paragraph_format.tab_stops.add_tab_stop(Twips(9638), WD_TAB_ALIGNMENT.RIGHT)
    header.text = "KUANGUARD\t文件等級：機密"
    header.runs[0].font.size = Pt(10)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("未覆核草稿  |  ").font.size = Pt(10)
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    footer._p.append(page)

    def paragraph(text, style=None):
        return doc.add_paragraph(text, style)

    def table(headers, rows, widths):
        t = doc.add_table(rows=1, cols=len(headers))
        t.autofit = False
        t.style = "Table Grid"
        for col, width in zip(t.columns, widths):
            col.width = Twips(width)
        for i, label in enumerate(headers):
            t.rows[0].cells[i].text = str(label)
        for values in rows:
            for cell, value in zip(t.add_row().cells, values):
                cell.text = str(value)
        for ri, row in enumerate(t.rows):
            if ri == 0:
                row._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
            for cell, width in zip(row.cells, widths):
                cell.width = Twips(width)
                if ri == 0:
                    shade = OxmlElement("w:shd")
                    shade.set(qn("w:fill"), "D9E2F3")
                    cell._tc.get_or_add_tcPr().append(shade)
                for p in cell.paragraphs:
                    p.paragraph_format.space_after = Pt(4)
                    p.paragraph_format.space_before = Pt(4)
                    p.paragraph_format.line_spacing = 1.1
                    p.paragraph_format.keep_with_next = ri == 0
                    for run in p.runs:
                        run.font.size = Pt(12)
                        run.bold = ri == 0
        paragraph("").paragraph_format.space_after = Pt(0)
        return t

    def chapter(index):
        p = doc.add_heading(f"第{'一二三四五六'[index]}章 {CHAPTERS[index]}", 1)
        p.paragraph_format.page_break_before = True

    stats, metadata = snapshot["statistics"], snapshot["metadata"]
    options = metadata.get("report_options", {})
    title = "主機弱點掃描結果報告" if snapshot["service_code"] == "VA" else "網站弱點掃描結果報告"
    p = paragraph(options.get("report_title") or snapshot["project_name"], "Title")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(100)
    p.paragraph_format.space_after = Pt(30)
    paragraph(title, "Title").alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph("檢測結果草稿").alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph("KUANGUARD").alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph("文件日期：" + (options.get("report_date") or "未填寫")).alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = paragraph(disclosure)
    p.paragraph_format.space_before = Pt(36)
    p.paragraph_format.keep_with_next = False
    paragraph("來源檔案：" + metadata["filename"])
    p = doc.add_heading("版本資訊與目次", 1)
    p.paragraph_format.page_break_before = True
    table(["版次", "文件日期", "狀態"], [["1.1", options.get("report_date") or "未填寫", "未經技術覆核及發布"]], [1500, 2600, 5538])
    paragraph("本文件含檢測資產與弱點資料，僅供授權專案成員分析及修補作業使用。")
    for i, name in enumerate(CHAPTERS, 1):
        paragraph(f"{i}  {name}")
    paragraph("逐筆結果與來源差異保留於附檔，所有統計使用同一份分析快照。")

    chapter(0)
    paragraph(f"本次來源包含 {stats['source_record_count']} 筆去重後紀錄，其中四級風險 {stats['occurrence_count']} 個實例、"
              f"{stats['definition_count']} 種弱點，影響 {stats['affected_asset_count']} 個資產。")
    paragraph("弱點種類依來源方法與編號計算；實例另依資產、位置、連接埠及來源 issue 識別。資訊級與未知風險另外列示。")
    risk_levels = list(levels)[:4]
    definitions = {level: len({(f.get('method'), f['source_id']) for f in snapshot['findings'] if f['severity'] == level}) for level in levels}
    table(["風險等級", "來源列數", "去重實例", "弱點種類"],
          [[levels[level], metadata['raw_severity_counts'][level], stats['source_severity_counts'][level], definitions[level]] for level in levels],
          [2800, 2278, 2280, 2280])
    paragraph(f"原始來源共 {metadata['raw_rows']} 列；同實例重複 {metadata['duplicate_rows']} 列。不同 CVE 或證據保留在 source-variants.json。")
    paragraph("同一弱點編號若有不同來源風險，其分級種類可能重疊；種類總計另按編號去重，不直接相加。")

    chapter(1)
    doc.add_heading("執行範圍與完成證據", 2)
    paragraph(f"申報預定資產 {stats['planned_asset_count']} 個；預定範圍內具完成證據 {stats['completed_asset_count']} 個。"
              "未申報範圍時不推算完成率。")
    table(["來源覆蓋狀態", "資產數"], [[statuses[s], stats['coverage_counts'].get(s, 0)] for s in ('completed','insufficient','not_tested','failed')], [6000, 3638])
    paragraph("完整資產與是否屬於預定範圍，請見 summary.xlsx 的「資產覆蓋」。有弱點紀錄不等於整個資產已完成檢測。")
    doc.add_heading("來源與方法", 2)
    paragraph("來源格式：" + metadata.get("format", "未提供"))
    paragraph("文件日期為填報欄位，不是掃描執行日期。人員、掃描時程與方法須由專案證據補充；本報告不沿用範例中的人名、日期或工具版本。")
    for warning in snapshot["warnings"]:
        paragraph(warning)

    chapter(2)
    doc.add_heading("資產弱點數量前十大", 2)
    rows = [a for a in stats['assets'] if a['risk_count']][:10]
    table(["資產", "嚴重", "高", "中", "低", "總計"],
          [[a['asset'], *[a['severity_counts'][s] for s in risk_levels], a['risk_count']] for a in rows] or [["N/A",0,0,0,0,0]],
          [4138,1100,1100,1100,1100,1100])
    paragraph("依四級實例總數排序，同數時依資產名稱排序；完整清單見 Excel。")
    grouped = grouped_findings(snapshot)
    risks = [(key, findings) for key, findings in grouped.items() if key[0] in risk_levels]
    risks.sort(key=lambda pair: (risk_levels.index(pair[0][0]), -len(pair[1]), pair[0][2:]))
    doc.add_heading("風險弱點前十大", 2)
    table(["等級", "來源編號與弱點名稱", "實例數"],
          [[levels[k[0]], f"{k[2]}\n{k[3]}", len(v)] for k,v in risks[:10]] or [["N/A","N/A",0]], [1250,7088,1300])
    paragraph("依風險等級、實例數、來源編號排序；不推估來源未提供的 VPR 分數。")

    chapter(3)
    paragraph("以下逐項保留四級風險的來源說明與改善建議。相同編號但說明或建議不同者分開列示，並非新增弱點種類。")
    for level in risk_levels:
        doc.add_heading(levels[level] + "風險", 2)
        selected = [(k,v) for k,v in risks if k[0] == level]
        if not selected:
            paragraph("N/A")
        for key, findings in selected:
            doc.add_heading(f"{key[2]} {key[3]}", 3)
            paragraph(f"實例 {len(findings)}；受影響資產 {len({f['asset'] for f in findings})}。")
            paragraph("來源說明：" + (key[4] or "未提供"))
            paragraph("來源改善建議：" + (key[5] or "未提供，待技術覆核補充。"))
            paragraph("位置、連接埠與完整證據請依來源編號查閱 all.csv；差異內容以 fingerprint 對應 source-variants.json。")

    chapter(4)
    paragraph(f"來源四級風險實例合計 {stats['occurrence_count']}：" + "、".join(f"{levels[s]} {stats['severity_counts'][s]}" for s in risk_levels) + "。")
    paragraph("資訊級 " + str(stats['informational_count']) + " 筆；未知風險 " + str(stats['unknown_count']) + " 筆，均保留於 Excel 與 CSV。")
    paragraph("請先覆核來源證據與受影響範圍，再安排修補及複測。此草稿未判定誤報、修復完成、根因或整體安全係數；無發現亦不表示安全。")

    chapter(5)
    table(["附檔", "內容"], [["summary.xlsx", "風險總覽、資產覆蓋、弱點種類與全部明細"], ["all.csv", "完整正規化紀錄，含描述、修補、位置與證據"],
          ["source-variants.json", "同實例不同 CVE 或證據"], ["manifest.json", "統計口徑、版型版本及檔案 SHA-256"]], [3000,6638])
    paragraph("來源 SHA-256：\n" + snapshot['source_hash'])
    paragraph("分析 SHA-256：\n" + snapshot['snapshot_hash'])
    paragraph("版型：" + PROFILE)
    output = BytesIO()
    doc.save(output)
    return output.getvalue()
