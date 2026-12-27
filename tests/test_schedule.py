import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import main
import slot


class SlotTests(unittest.TestCase):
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

    def testBoundaries(self):
        for hour, expected in [(0, "21-16"), (7, "21-16"), (8, "22-08"), (12, "22-08"),
                               (15, "22-08"), (16, "22-16"), (21, "22-16")]:
            dt = datetime(2026, 12, 22, hour, tzinfo=slot.BEIJING)
            self.assertEqual(slot.slotKey(dt), "2026-12-" + expected)

    def testMinuteBoundary(self):
        for hour, previous in [(8, "21-16"), (16, "22-08")]:
            boundary = datetime(2026, 12, 22, hour, tzinfo=slot.BEIJING)
            self.assertEqual(slot.slotKey(boundary - timedelta(seconds=1)), "2026-12-" + previous)
            self.assertEqual(slot.slotKey(boundary), f"2026-12-22-{hour:02d}")

    def testDelayedAndDuplicate(self):
        dt = datetime.fromisoformat("2026-12-22T08:00:00+00:00")
        key, decision = slot.plan(dt, dt, {})
        self.assertEqual(decision, "ready")
        retry = dt + timedelta(minutes=37)
        for outcome in ["success", "failure", "claimed"]:
            self.assertEqual(slot.plan(retry, retry, {key: outcome}), (key, "duplicate"))
        self.assertEqual(slot.plan(dt, dt + timedelta(hours=16), {})[1], "expired")

    def testLegacyClaimsCoverRestoredWindows(self):
        day = "2026-12-22"
        self.assertTrue(slot.slotTaken(f"{day}-08", {f"{day}-12": {}}))
        self.assertTrue(slot.slotTaken(f"{day}-16", {f"{day}-21": {}}))
        self.assertFalse(slot.slotTaken(f"{day}-16", {f"{day}-12": {}}))

    @patch("main.selectProjects")
    @patch("main.deliver")
    @patch("main.claim", side_effect=RuntimeError("lost race"))
    @patch("main.crawl", return_value=([], True))
    @patch("main.loadHistory", return_value={"pending": {}})
    def testFailedClaimStopsSideEffects(self, history, crawl, claim, deliver, select):
        self.assertEqual(main.run(), 1)
        select.assert_not_called()
        deliver.assert_not_called()

    @patch("main.claim")
    @patch("main.crawl", side_effect=RuntimeError("offline"))
    @patch("main.loadHistory", return_value={"pending": {}})
    def testFailedCrawlAllowsRetry(self, history, crawl, claim):
        with self.assertRaises(RuntimeError):
            main.run()
        claim.assert_not_called()

    @patch.dict(os.environ, {"GIT_CONFIG_COUNT": "0"})
    def testAtomicClaim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote = "state.git"
            def git(*args):
                subprocess.run(["git", *args], cwd=root, check=True)
            git("init", "--bare", "--initial-branch=gh-pages", str(remote))
            for name in ("primary", "retry"):
                git("clone", str(remote), name)
                git("-C", name, "config", "user.name", "test")
                git("-C", name, "config", "user.email", "test@example.com")
                (root / name / "data").mkdir()
            key = slot.slotKey(datetime.now(slot.BEIJING))
            env = {"MONITOR_SLOT": key, "GITHUB_RUN_ID": "123", "MONITOR_SOURCE": "schedule",
                   "GITHUB_OUTPUT": str(root / "output"), "MONITOR_OUTCOME": "success"}
            with patch.dict(os.environ, env), patch.object(slot, "ROOT", root / "primary"):
                slot.claim()
                slot.finish()
                self.assertEqual(slot.readLedger()[key]["status"], "success")
                with self.assertRaises(RuntimeError):
                    slot.claim()
            with patch.dict(os.environ, env), patch.object(slot, "ROOT", root / "retry"):
                with self.assertRaises(subprocess.CalledProcessError) as conflict:
                    slot.claim()
                self.assertEqual(conflict.exception.cmd[1], "push")
            self.assertEqual((root / "output").read_text().count("claimed=true"), 1)

    @patch("main.stageNotices")
    @patch("main.supplement", return_value=True)
    @patch("main.deliver", return_value=True)
    @patch("main.selectProjects", return_value=[])
    @patch("main.restoreBacklog", return_value=[])
    @patch("main.claim")
    @patch("main.crawl")
    @patch("main.loadHistory")
    def testExternalDispatchIsNotManualSample(self, loadHistory, crawl, claim, restoreBacklog,
                                               selectProjects, deliver, supplement, stageNotices):
        item = {"id": "1", "name": "工程审计服务", "owner": "招标人", "date": "2026-12-22",
                "body": "正文"}
        crawl.return_value = ([item], True)
        for source, expected in (("manual", item), ("external", None)):
            loadHistory.return_value = {"pending": {}, "sent": {"1": "2026-12-22"}, "summarized": {},
                                        "backlog": {}, "ignored": {}, "legacy": {}}
            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch",
                                        "MONITOR_SOURCE": source}):
                self.assertEqual(main.run(), 0)
            self.assertIs(selectProjects.call_args.args[1], expected)
