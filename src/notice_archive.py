import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config import FilterConfig
from parser import matches

SEED = Path("archive/seed.json")
CATALOG = "notice_archive.json"
DOWNLOAD = "historical-notices.xlsx"
BODY_BUDGET = re.compile(
    r"(?:采购预算(?:金额)?|预算金额|项目预算|最高限价|招标控制价)[：:\s（(人民币元）]{0,14}"
    r"[¥￥]?[\d,，]+(?:\.\d+)?\s*(?:万元|元|亿元)"
)


def validLink(noticeId, url):
    parts = urlparse(url)
    route, _, query = parts.fragment.partition("?")
    return (parts.scheme == "https" and parts.netloc == "www.qdygcg.com"
            and route == "/trade-info-detail" and parse_qs(query).get("id") == [noticeId])


def writeJson(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def stageNotices(projects):
    target = os.getenv("MONITOR_ARCHIVE_STAGE")
    if not target:
        return
    rows = {}
    for item in projects:
        key, url = item["id"], item["url"]
        if not matches(item) or not validLink(key, url):
            continue
        title, owner = item["name"], item["owner"]
        budget = BODY_BUDGET.search(item.get("body", ""))
        rows[key] = {
            "id": key, "title": title, "owner": owner if owner != "未知" else None,
            "date": item["date"], "deadline": item.get("deadline") or None,
            "budget": budget.group(0) if budget else None, "url": url,
            "hits": [word for word in FilterConfig.KEYWORDS if word in title or word in owner],
            "basis": "、".join(label for label, value in (("标题", title), ("招标人", owner))
                             if any(word in value for word in FilterConfig.KEYWORDS)),
            "origin": "定时或手动采集",
        }
    writeJson(Path(target), list(rows.values()))


def mergeCatalog(folder, staged):
    path = folder / CATALOG
    catalog = json.loads((path if path.exists() else SEED).read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in catalog["rows"]}
    incoming = json.loads(staged.read_text(encoding="utf-8")) if staged.exists() else []
    for item in incoming:
        if not validLink(item["id"], item["url"]):
            raise ValueError("Invalid notice link in staged archive")
        rows.setdefault(item["id"], item)
    if not path.exists() or len(rows) != len(catalog["rows"]):
        catalog["rows"] = sorted(rows.values(), key=lambda r: (r["date"], r["id"]), reverse=True)
        writeJson(path, catalog)
    return catalog


def renderWorkbook(folder):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.worksheet.table import Table, TableStyleInfo
    from openpyxl.utils import get_column_letter
    import zipfile

    path = folder / DOWNLOAD
    catalogPath = folder / CATALOG
    # XLSX ZIP timestamps vary. Use the catalog for change detection.
    from hashlib import sha256
    digest = sha256(catalogPath.read_bytes()).hexdigest().encode("ascii")
    if path.exists():
        try:
            with zipfile.ZipFile(path) as existing:
                if existing.comment == digest:
                    return
        except zipfile.BadZipFile:
            pass
    catalog = json.loads(catalogPath.read_text(encoding="utf-8"))
    book = Workbook()
    sheet = book.active
    sheet.title = "历史命中公告"
    notes = book.create_sheet("数据说明")
    pending = book.create_sheet("待核实")

    def cellValue(cell, value):
        cell.value = value
        if isinstance(value, str):
            cell.data_type = "s"

    def header(tab, caption, detail, widths, headers):
        tab.sheet_view.showGridLines = False
        tab.freeze_panes = "A7"
        for i, width in enumerate(widths, 1):
            tab.column_dimensions[get_column_letter(i)].width = width
        end = get_column_letter(len(headers))
        for row, value in ((2, caption), (3, detail)):
            tab.merge_cells(f"A{row}:{end}{row}")
            tab.cell(row, 1, value).font = Font(
                name="Microsoft YaHei", size=19 if row == 2 else 10, bold=row == 2, color="16324F")
        tab.row_dimensions[2].height = 32
        for i, label in enumerate(headers, 1):
            tab.cell(6, i, label)

    def table(tab, name, widths, entries):
        for n, row in enumerate(entries, 7):
            tab.row_dimensions[n].height = 33
            for i, value in enumerate(row, 1):
                c = tab.cell(n, i)
                cellValue(c, value)
                c.font = Font(name="Microsoft YaHei", size=10)
                c.alignment = Alignment(vertical="center", wrap_text=True)
        if entries:
            grid = Table(displayName=name, ref=f"A6:{get_column_letter(len(widths))}{6+len(entries)}")
            grid.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
            tab.add_table(grid)

    def timeValue(value):
        return datetime.fromisoformat(value) if value else None

    rows = catalog["rows"]
    widths = [15, 21, 15, 55, 31, 22, 24, 15, 23, 22]
    headers = ["发布日期", "命中关键词", "命中位置", "公告标题", "招标人", "投标截止时间",
               "预算或限价原文", "原文链接", "公告 ID", "历史核对依据"]
    header(sheet, "历史命中公告", f"{len(rows)} 条 · 按发布日期排序 · 表头可筛选 · 时间为北京时间", widths, headers)
    table(sheet, "HistoricalNotices", widths, [
        [timeValue(r["date"]), "、".join(r["hits"]), r["basis"], r["title"], r["owner"],
         timeValue(r["deadline"]), r["budget"], "查看原文", r["id"], r["origin"]] for r in rows
    ])
    for i, row in enumerate(rows, 7):
        sheet.cell(i, 1).number_format = "yyyy-mm-dd"
        sheet.cell(i, 6).number_format = "yyyy-mm-dd hh:mm"
        link = sheet.cell(i, 8)
        if not validLink(row["id"], row["url"]):
            raise ValueError(f"Invalid archived link for notice {row['id']}")
        link.hyperlink = row["url"]
        link.font = Font(name="Microsoft YaHei", size=10, color="007C78", underline="single")

    noteWidths = [25, 88]
    header(notes, "数据说明", "历史公告与自动更新口径", noteWidths, ["事项", "说明"])
    table(notes, "ArchiveNotes", noteWidths, [
        ["历史起点", "保留首次整理的 176 条公告。待核实历史记录另列。"],
        ["入档规则", "按采集时的关键词检查标题及招标人，任一命中即入档。"],
        ["历史保留", "公告按平台 ID 去重。已入档历史不会因后续配置变化被删除。"],
        ["来源", "青岛阳光采购平台，点击原文链接查看。"],
        ["筛选", "通过表头筛选或排序。多词记录可在命中关键词列使用文本筛选的包含选项。"],
        ["字段空白", "源数据未取得该字段。预算只保留可从原文提取的文本。"],
    ])
    unresolvedWidths = [23, 65, 18, 50]
    header(pending, "待核实", "历史原文尚未唯一确认的记录", unresolvedWidths,
           ["已知公告 ID", "旧记录标题", "历史日期", "待核实原因"])
    table(pending, "UnresolvedNotices", unresolvedWidths, catalog["unresolved"])
    temp = path.with_suffix(".tmp")
    book.save(temp)
    with zipfile.ZipFile(temp, "a") as workbookZip:
        workbookZip.comment = digest
    temp.replace(path)


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=("merge", "render"))
    cli.add_argument("folder", type=Path)
    cli.add_argument("--staged", type=Path, default=Path("data/archive-staged.json"))
    args = cli.parse_args()
    if args.action == "merge":
        print("Archive records", len(mergeCatalog(args.folder, args.staged)["rows"]))
    else:
        renderWorkbook(args.folder)
