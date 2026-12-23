import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from config import FilterConfig
from notice_archive import CATALOG, DOWNLOAD, mergeCatalog, renderWorkbook, stageNotices
from openpyxl import load_workbook


class NoticeArchiveTests(unittest.TestCase):
    def testAutomaticArchivePreservesHistoryAndNativeFilters(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            staged = folder / "stage.json"
            catalog = mergeCatalog(folder, staged)
            historical = {r["id"]: r for r in catalog["rows"]}
            self.assertEqual(len(historical), 176)
            self.assertEqual(len(catalog["unresolved"]), 6)

            def item(key, name, owner):
                return {
                    "id": key, "name": name, "owner": owner, "date": "2026-12-23",
                    "deadline": "2026-12-31 10:00",
                    "body": "采购预算：10万元。以下是无需归档的正文。",
                    "url": f"https://www.qdygcg.com/web-portal/#/trade-info-detail?id={key}&noticeType=1",
                }

            hit = item("1", "=可疑标题", "市公安局")
            other = item("2", "办公家具", "测试公司")
            malformed = dict(item("3", "造价咨询", "采购人"), url=hit["url"])
            with patch.object(FilterConfig, "KEYWORDS", ["公安", "造价"]), patch.dict(
                os.environ, {"MONITOR_ARCHIVE_STAGE": str(staged)}
            ):
                stageNotices([hit, hit, other, malformed])
            stagedRows = json.loads(staged.read_text(encoding="utf-8"))
            self.assertEqual([r["id"] for r in stagedRows], ["1"])
            self.assertNotIn("body", stagedRows[0])
            for _ in range(2):
                result = mergeCatalog(folder, staged)
                self.assertEqual(len(result["rows"]), 177)
            self.assertEqual({r["id"]: r for r in result["rows"] if r["id"] != "1"}, historical)

            renderWorkbook(folder)
            mtime = (folder / DOWNLOAD).stat().st_mtime_ns
            renderWorkbook(folder)
            self.assertEqual((folder / DOWNLOAD).stat().st_mtime_ns, mtime)
            with (folder / DOWNLOAD).open("rb") as file:
                wb = load_workbook(file)
                sheet = wb["历史命中公告"]
                self.assertEqual(sheet.tables["HistoricalNotices"].autoFilter.ref, "A6:J183")
                self.assertEqual(sheet.freeze_panes, "A7")
                self.assertEqual(sheet["D7"].data_type, "s")
                self.assertEqual(sheet["H7"].hyperlink.target, hit["url"])
                self.assertEqual(sheet["I7"].value, "1")
            self.assertTrue((folder / CATALOG).exists())
