import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import main


class ScheduleTests(unittest.TestCase):
    def testWindow(self):
        from crawler import mergeWindow
        cache = {}
        def scan(ids, first="a", last="d", total=4):
            return mergeWindow(cache, total, first, last, {i: {"id": i} for i in ids})
        self.assertFalse(scan("abd")[1])
        self.assertFalse(scan("acd", first="c")[1])
        self.assertFalse(scan("acd", last="c")[1])
        self.assertFalse(scan("acd", total=5)[1])
        items, complete = scan("acd")
        self.assertTrue(complete)
        self.assertEqual({p["id"] for p in items}, set("abcd"))
        self.assertFalse(scan("aed")[1])

    @patch("main.stageNotices")
    @patch("main.supplement", return_value=True)
    @patch("main.deliver", return_value=True)
    @patch("main.selectProjects", return_value=[])
    @patch("main.restoreBacklog", return_value=[])
    @patch("main.crawl")
    @patch("main.loadHistory")
    def testStaleSlotNoLongerBlocksRun(self, loadHistory, crawl, restoreBacklog,
                                       selectProjects, deliver, supplement, stageNotices):
        item = {"id": "1", "name": "工程审计服务", "owner": "招标人",
                "date": "2026-12-22", "body": "正文"}
        crawl.return_value = ([item], True)
        loadHistory.return_value = {"pending": {}, "sent": {}, "summarized": {},
                                    "backlog": {}, "ignored": {}, "legacy": {}}
        env = {"GITHUB_EVENT_NAME": "schedule", "MONITOR_SLOT": "2026-01-01-08",
               "GITHUB_RUN_ID": "123", "GITHUB_OUTPUT": os.devnull}
        with patch.dict(os.environ, env):
            self.assertEqual(main.run(), 0)
        deliver.assert_called_once()

    def testWorkflowHasNoSlotGate(self):
        markers = ("slot.py", "steps.slot.outputs", "monitor_slots.json", "claimed", "MONITOR_SLOT")
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            for marker in markers:
                self.assertNotIn(marker, text, f"{path.name} still mentions {marker}")
        text = (ROOT / ".github/workflows/monitor.yml").read_text(encoding="utf-8")
        monitor = text.split("- name: Monitor\n", 1)[1].split("- name: Save notification state\n", 1)[0]
        self.assertNotIn("if:", monitor)
