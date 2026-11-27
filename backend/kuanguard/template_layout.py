"""Inert DOCX fields and prototype rows; never evaluate template expressions or run Office."""
from copy import deepcopy
from io import BytesIO
import re
import zipfile

from lxml import etree

from .parsers import ImportRejected

VERSION = "kuanguard-template-fields/1"
BLOCK_VERSION = "kuanguard-template-fields/2"
BLOCK_PREFIX = "kuanguard:repeat:"
MAX_RENDER_BYTES = 32 * 1024 * 1024
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
W = "{" + NS["w"] + "}"
TOKEN = re.compile(r"\{\{([a-z_]+(?:\.[a-z_]+)?)\}\}")
SCALARS = {"report_title", "project_name", "publisher", "report_date", "service_code", "disclosure",
           "source_hash", "snapshot_hash", "definition_count", "occurrence_count", "informational_count", "unknown_count"}
ROWS = {
    "findings": {"asset", "source_id", "severity", "title", "description", "solution", "location", "port", "protocol", "evidence"},
    "assets": {"asset", "status", "risk_count"},
}
REQUIRED = {"report_title", "publisher", "disclosure", "source_hash", "snapshot_hash", "findings.asset", "findings.title"}


def paragraphs(root):
    return root.iter(W + "p")


def text_of(node):
    return "".join(node.itertext()) if node.tag == W + "t" else "".join(node.xpath(".//w:t/text()", namespaces=NS))


def block_group(node):
    tags = node.xpath("./w:sdtPr/w:tag/@w:val", namespaces=NS)
    return tags[0][len(BLOCK_PREFIX):] if tags and tags[0].startswith(BLOCK_PREFIX) else None


def mapping_version(content):
    _, roots = read_package(content)
    return BLOCK_VERSION if any(block_group(n) is not None for root in roots.values() for n in root.iter(W + "sdt")) else VERSION


def read_package(content):
    if not content or len(content) > 4 * 1024 * 1024:
        raise ImportRejected("範本須為 4 MiB 以內的 DOCX。")
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            names = [e.filename for e in entries]
            if len(entries) > 1000 or len(set(names)) != len(names) or sum(e.file_size for e in entries) > 32 * 1024 * 1024:
                raise ValueError()
            if any(e.flag_bits & 1 or e.file_size > 8 * 1024 * 1024 for e in entries):
                raise ValueError()
            parts = {e.filename: archive.read(e) for e in entries}
        if "word/document.xml" not in parts or "[Content_Types].xml" not in parts:
            raise ValueError()
        if b"macroEnabled" in parts["[Content_Types].xml"]:
            raise ValueError()
        roots = {}
        for name, data in parts.items():
            if any(x in name.lower() for x in ("vbaproject", "activex", "embeddings/")):
                raise ValueError()
            if name.endswith((".xml", ".rels")):
                if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
                    raise ValueError()
                root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
                if any(n.get("TargetMode") == "External" and not (n.get("Type", "").endswith("/hyperlink") and n.get("Target", "").startswith("https://")) for n in root.iter()):
                    raise ValueError()
                if any(n.tag in {W + "altChunk", W + "object", W + "dataBinding"} for n in root.iter()):
                    raise ValueError()
                for instruction in root.iter():
                    field = instruction.text if instruction.tag == W + "instrText" else instruction.get(W + "instr", "")
                    if re.search(r"\b(DDE|DDEAUTO|INCLUDETEXT|INCLUDEPICTURE|LINK|DATABASE)\b", field or "", re.I):
                        raise ValueError()
                if name.startswith("word/") and (name == "word/document.xml" or re.fullmatch(r"word/(header|footer)\d+\.xml", name)):
                    roots[name] = root
        return parts, roots
    except (ValueError, KeyError, RuntimeError, zipfile.BadZipFile, etree.XMLSyntaxError) as exc:
        raise ImportRejected("範本不是支援的 DOCX，或含外部內容、巨集、嵌入物件及超限資料。") from exc


def inspect_template(content):
    _, roots = read_package(content)
    fields = set()
    allowed = SCALARS | {f"{group}.{field}" for group, keys in ROWS.items() for field in keys}
    for root in roots.values():
        blocks = {n: block_group(n) for n in root.iter(W + "sdt") if block_group(n) is not None}
        for block, group in blocks.items():
            body = block.find(W + "sdtContent")
            if group not in ROWS or block.getparent().tag != W + "body" or body is None or not len(body):
                raise ImportRejected("重複區塊須為本文的 findings 或 assets 內容控制項。")
            if any(n.tag not in {W + "p", W + "tbl"} for n in body):
                raise ImportRejected("重複區塊僅支援段落與表格。")
            # Cloning these creates duplicate identities or changes section ownership.
            if body.xpath(".//w:sdt | .//w:sectPr | .//w:bookmarkStart | .//w:bookmarkEnd | .//w:drawing | .//w:pict | .//w:commentRangeStart | .//w:commentRangeEnd | .//w:commentReference | .//w:footnoteReference | .//w:endnoteReference", namespaces=NS):
                raise ImportRejected("重複區塊不支援巢狀控制項、分節、書籤、圖形、註解及註腳。")
            groups = {x.split(".")[0] for x in TOKEN.findall(text_of(body)) if "." in x}
            if groups != {group}:
                raise ImportRejected("重複區塊欄位須與控制項指定的資料組一致。")
        for p in paragraphs(root):
            text = text_of(p)
            tokens = TOKEN.findall(text)
            if "{{" in TOKEN.sub("", text) or "}}" in TOKEN.sub("", text):
                raise ImportRejected("範本欄位格式無效，僅支援命名欄位。")
            fields.update(tokens)
            for token in tokens:
                if token not in allowed:
                    raise ImportRejected(f"不支援的範本欄位：{token}")
                if "." in token and not p.xpath("ancestor::w:tr", namespaces=NS) and not any(n in blocks for n in p.iterancestors()):
                    raise ImportRejected("重複欄位必須放在表格樣板列或具名重複區塊。")
        for row in root.iter(W + "tr"):
            if any(n in blocks for n in row.iterancestors()):
                continue
            groups = {x.split(".")[0] for x in TOKEN.findall(text_of(row)) if "." in x}
            if len(groups) > 1 or (groups and row.xpath(".//w:tbl", namespaces=NS)):
                raise ImportRejected("每個樣板列只能使用一組資料，且不能含巢狀表格。")
    missing = REQUIRED - fields
    if missing:
        raise ImportRejected("缺少必要範本欄位：" + ", ".join(sorted(missing)))
    return sorted(fields)


def replace_fields(root, values):
    # Replace across Word runs while retaining the surrounding paragraph and run properties.
    for p in paragraphs(root):
        nodes = [n for n in p.iter(W + "t") if next(n.iterancestors(W + "p")) is p]
        original = "".join(n.text or "" for n in nodes)
        for match in reversed(list(TOKEN.finditer(original))):
            if match.group(1) not in values:
                continue
            offsets, cursor = [], 0
            for n in nodes:
                offsets.append((cursor, cursor + len(n.text or "")))
                cursor += len(n.text or "")
            start, end = match.span()
            first = next(i for i, (a, b) in enumerate(offsets) if a <= start < b)
            last = next(i for i, (a, b) in enumerate(offsets) if a < end <= b)
            prefix = (nodes[first].text or "")[:start - offsets[first][0]]
            suffix = (nodes[last].text or "")[end - offsets[last][0]:]
            nodes[first].text = prefix + str(values[match.group(1)]) + suffix
            nodes[first].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            for n in nodes[first + 1:last + 1]:
                n.text = ""


def render(content, snapshot, publisher, disclosure):
    inspect_template(content)
    parts, roots = read_package(content)
    options = snapshot["metadata"]["report_options"]
    values = {key: snapshot["statistics"].get(key, "未提供") for key in SCALARS}
    values.update(project_name=snapshot["project_name"], report_title=options.get("report_title") or snapshot["project_name"],
                  report_date=options.get("report_date") or "未提供", publisher=publisher,
                  service_code=snapshot["service_code"], source_hash=snapshot["source_hash"],
                  snapshot_hash=snapshot["snapshot_hash"], disclosure=disclosure)
    collections = {"findings": snapshot["findings"], "assets": snapshot["statistics"]["assets"]}
    expanded_bytes = sum(map(len, parts.values()))
    for name, root in roots.items():
        repeats = {n: block_group(n) for n in root.iter(W + "sdt") if block_group(n) is not None}
        for row in root.iter(W + "tr"):
            if not any(n in repeats for n in row.iterancestors()):
                groups = {x.split(".")[0] for x in TOKEN.findall(text_of(row)) if "." in x}
                if groups:
                    repeats[row] = next(iter(groups))
        static_paragraphs = [p for p in paragraphs(root) if not any(n in repeats or n.tag == W + "p" for n in p.iterancestors())]
        for node, group in repeats.items():
            prototype = node.find(W + "sdtContent") if node.tag == W + "sdt" else node
            parent = node.getparent()
            for record in collections[group] or [{}]:
                clone = deepcopy(prototype)
                fields = {f"{group}.{key}": record[key] if record.get(key) is not None else "無來源紀錄" for key in ROWS[group]}
                replace_fields(clone, {**values, **fields})
                expanded_bytes += len(etree.tostring(clone))
                if expanded_bytes > MAX_RENDER_BYTES:
                    raise ImportRejected("範本展開內容超過 32 MiB，請減少重複版面或分批產製。")
                for child in list(clone) if node.tag == W + "sdt" else [clone]:
                    parent.insert(parent.index(node), child)
            parent.remove(node)
        # Only original static paragraphs are substituted: source text is never reinterpreted as fields.
        for p in static_paragraphs:
            replace_fields(p, values)
        parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    if sum(map(len, parts.values())) > MAX_RENDER_BYTES:
        raise ImportRejected("範本展開內容超過 32 MiB，請減少重複版面或分批產製。")
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return output.getvalue()
