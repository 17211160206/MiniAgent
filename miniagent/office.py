"""在 Win7 上读写 OOXML，不启动 Office，不运行宏或公式。"""
import csv
import io
import os
import re
import posixpath
from xml.sax.saxutils import escape
import zipfile
from xml.etree import ElementTree as ET

from .tools import ToolError


def _tag(node):
    return node.tag.rsplit("}", 1)[-1]


def _records(book, path, wanted):
    # 每处理一条记录就从 XML 树移除，避免保留整张工作表。
    info = book.getinfo(path)
    if info.file_size > 32 * 1024 * 1024:
        raise ToolError("文档部分过大，请拆分后再读取：" + path)
    with book.open(info) as stream:
        header = stream.read(4096)
        if b"<!DOCTYPE" in header or b"\x00" in header:
            raise ToolError("不支持此 XML 编码或文档声明")
        stream.seek(0)
        stack = []
        for event, node in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                stack.append(node)
                continue
            stack.pop()
            if _tag(node) == wanted:
                yield node
                if stack:
                    stack[-1].remove(node)
                node.clear()


def _text(node):
    return "".join(child.text or "" for child in node.iter() if _tag(child) == "t")


def _cell(cell, strings):
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        return _text(cell)
    value = next((n.text or "" for n in cell if _tag(n) == "v"), "")
    if not value and any(_tag(n) == "f" for n in cell):
        return "[公式无缓存值]"
    if kind == "s":
        index = int(value)
        if not 0 <= index < len(strings):
            raise ToolError("表格中的共享文本索引无效")
        return strings[index]
    if kind == "b":
        return "是" if value == "1" else "否"
    return value


def _sheets(book):
    links = {n.get("Id"): n.get("Target") for n in
             _records(book, "xl/_rels/workbook.xml.rels", "Relationship")
             if n.get("TargetMode") != "External"}
    strings = []
    if "xl/sharedStrings.xml" in book.namelist():
        total = 0
        for entry in _records(book, "xl/sharedStrings.xml", "si"):
            text = _text(entry)
            total += len(text)
            if total > 2000000 or len(strings) >= 100000:
                raise ToolError("共享文本过多，请先导出为 CSV")
            strings.append(text)
    for sheet in _records(book, "xl/workbook.xml", "sheet"):
        if sheet.get("state", "visible") != "visible":
            continue
        key = next((v for k, v in sheet.attrib.items() if k.endswith("}id")), "")
        target = links.get(key)
        if not target:
            raise ToolError("工作表引用无效")
        path = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
        if not path.startswith("xl/worksheets/"):
            continue
        yield "工作表：%s（原始值，公式仅显示缓存结果）" % sheet.get("name", "")
        for row in _records(book, path, "row"):
            if row.get("hidden") in ("1", "true"):
                continue
            cells = []
            for cell in row:
                if _tag(cell) == "c":
                    value = _cell(cell, strings)
                    if value:
                        cells.append("%s=%s" % (cell.get("r", "?"), value))
            if cells:
                yield "  |  ".join(cells)


def office_lines(path):
    try:
        with zipfile.ZipFile(path) as book:
            if path.lower().endswith(".docx"):
                for paragraph in _records(book, "word/document.xml", "p"):
                    yield _text(paragraph)
            else:
                yield from _sheets(book)
    except (zipfile.BadZipFile, ET.ParseError, KeyError, RuntimeError, ValueError) as exc:
        raise ToolError("无法读取办公文件，请检查是否加密或损坏：%s" % exc) from exc


_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_MIME = "application/vnd.openxmlformats-officedocument."


def _links(*entries):
    items = ['<Relationship Id="rId%d" Type="%s/%s" Target="%s"/>' % (i, _REL, kind, path)
             for i, (kind, path) in enumerate(entries, 1)]
    return ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(items) + "</Relationships>")


def _package(book, parts):
    book.writestr("_rels/.rels", _links(("officeDocument", parts[0][0])))
    book.writestr("[Content_Types].xml",
                  '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                  '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                  '<Default Extension="xml" ContentType="application/xml"/>'
                  + "".join('<Override PartName="/%s" ContentType="%s%s+xml"/>' % (path, _MIME, kind)
                            for path, kind in parts) + "</Types>")


def _word(book, content):
    _package(book, [("word/document.xml", "wordprocessingml.document.main")])
    with book.open("word/document.xml", "w") as stream:
        stream.write(b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>')
        fenced = False
        for line in content.splitlines():
            if line.strip().startswith("```"):
                fenced = not fenced
                continue
            heading = None if fenced else re.match(r"^(#{1,6})\s+", line)
            if heading:
                line = line[heading.end():]
            size = (36 if len(heading[1]) == 1 else 28) if heading else 22
            stream.write(b'<w:p><w:pPr><w:spacing w:after="120" w:line="340"/></w:pPr>')
            for piece in ([line] if fenced else re.split(r"(\*\*[^*]+\*\*)", line)):
                if not piece:
                    continue
                bold = not fenced and len(piece) > 4 and piece.startswith("**") and piece.endswith("**")
                text = escape(piece[2:-2] if bold else piece)
                props = '<w:b/>' if heading or bold else ''
                if heading:
                    props += '<w:color w:val="214F7E"/>'
                run = ('<w:r><w:rPr>%s<w:sz w:val="%d"/></w:rPr>'
                       '<w:t xml:space="preserve">%s</w:t></w:r>') % (props, size, text)
                stream.write(run.encode("utf-8"))
            stream.write(b'</w:p>')
        stream.write(b'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>')


def _column(index):
    name = ""
    while index:
        index, remainder = divmod(index-1, 26)
        name = chr(65 + remainder) + name
    return name


def _excel(book, content):
    _package(book, [("xl/workbook.xml", "spreadsheetml.sheet.main"),
                    ("xl/worksheets/sheet1.xml", "spreadsheetml.worksheet")])
    book.writestr("xl/_rels/workbook.xml.rels", _links(("worksheet", "worksheets/sheet1.xml")))
    book.writestr("xl/workbook.xml", '<workbook xmlns="%s" xmlns:r="%s"><sheets>'
                  '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>' % (_SHEET, _REL))
    with book.open("xl/worksheets/sheet1.xml", "w") as stream:
        stream.write(('<worksheet xmlns="%s"><sheetViews><sheetView workbookViewId="0">'
                      '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                      '</sheetView></sheetViews><sheetFormatPr defaultColWidth="20" defaultRowHeight="19"/>'
                      '<sheetData>' % _SHEET).encode())
        width = 0
        for n, row in enumerate(csv.reader(io.StringIO(content, newline=""), delimiter="\t", strict=True), 1):
            if len(row) > 16384 or n > 1048576:
                raise ToolError("表格超出 Excel 行列上限")
            width = max(width, len(row))
            stream.write(('<row r="%d">' % n).encode())
            for i, value in enumerate(row, 1):
                if len(value) > 32767:
                    raise ToolError("单元格内容过长，请拆分后重试")
                ref = _column(i) + str(n)
                # 保留前导零和长编号，任何公式样式的输入都只写成文本。
                if n > 1 and len(value) <= 15 and re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", value):
                    cell = '<c r="%s"><v>%s</v></c>' % (ref, value)
                else:
                    cell = '<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, escape(value))
                stream.write(cell.encode("utf-8"))
            stream.write(b'</row>')
        if not width:
            raise ToolError("没有可导出的表格数据")
        stream.write(('</sheetData><autoFilter ref="A1:%s%d"/></worksheet>' % (_column(width), n)).encode())


def create_office(path, content):
    """仅新建，写入失败只清理本次新建的文件。"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".docx", ".xlsx") or not content.strip():
        raise ToolError("请选择 .docx 或 .xlsx，并提供内容")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", content):
        raise ToolError("内容包含无效控制字符")
    try:
        target = open(path, "xb")
    except FileExistsError:
        raise ToolError("文件已存在，请换一个文件名")
    try:
        with target, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as book:
            (_word if ext == ".docx" else _excel)(book, content)
    except Exception:
        os.remove(path)
        raise
    return "已新建 " + os.fspath(path)
