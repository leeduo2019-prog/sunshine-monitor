import json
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
import provision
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
        for hour, expected in [(0, "21-21"), (7, "21-21"), (8, "22-08"), (11, "22-08"),
                               (12, "22-12"), (16, "22-16"), (21, "22-21")]:
            dt = datetime(2026, 12, 22, hour, tzinfo=slot.BEIJING)
            self.assertEqual(slot.slotKey(dt), "2026-12-" + expected)

    def testDelayedAndDuplicate(self):
        dt = datetime.fromisoformat("2026-12-22T08:00:00+00:00")
        key, decision = slot.plan(dt, dt, {})
        self.assertEqual(decision, "ready")
        backup = dt + timedelta(minutes=37)
        for outcome in ["success", "failure", "claimed"]:
            self.assertEqual(slot.plan(backup, backup, {key: outcome}), (key, "duplicate"))
        self.assertEqual(slot.plan(dt, dt + timedelta(hours=5), {})[1], "expired")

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
    def testFailedCrawlAllowsFallback(self, history, crawl, claim):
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
            for name in ("primary", "fallback"):
                git("clone", str(remote), name)
                git("-C", name, "config", "user.name", "test")
                git("-C", name, "config", "user.email", "test@example.com")
                (root / name / "data").mkdir()
            key = slot.slotKey(datetime.now(slot.BEIJING))
            env = {"MONITOR_SLOT": key, "GITHUB_RUN_ID": "123", "MONITOR_SOURCE": "external",
                   "GITHUB_OUTPUT": str(root / "output"), "MONITOR_OUTCOME": "success"}
            with patch.dict(os.environ, env), patch.object(slot, "ROOT", root / "primary"):
                slot.claim()
                slot.finish()
                self.assertEqual(slot.readLedger()[key]["status"], "success")
                with self.assertRaises(RuntimeError):
                    slot.claim()
            with patch.dict(os.environ, env), patch.object(slot, "ROOT", root / "fallback"):
                with self.assertRaises(subprocess.CalledProcessError) as conflict:
                    slot.claim()
                self.assertEqual(conflict.exception.cmd[1], "push")
            self.assertEqual((root / "output").read_text().count("claimed=true"), 1)


class SchedulerTests(unittest.TestCase):
    @patch("provision.request")
    def testCreateThenUpdate(self, request):
        calls = []
        jobs = []

        def fake(method, url, key, data=None):
            if url == provision.WORKFLOW:
                return {"state": "active"}
            if method == "GET":
                return {"jobs": jobs} if url == provision.API else {"jobDetails": jobs[0]}
            calls.append(method)
            jobs[:] = [dict(data["job"], jobId=1)]
            return {"jobId": 1}

        request.side_effect = fake
        for _ in range(2):
            provision.configure("test-api", "test-dispatch")
        self.assertEqual(calls, ["PUT", "PATCH"])
        self.assertEqual(jobs[0]["schedule"]["hours"], [8, 12, 16, 21])
        self.assertEqual(json.loads(jobs[0]["extendedData"]["body"])["inputs"], {"source": "external"})

    @patch("provision.request")
    def testRejectConflicts(self, request):
        request.side_effect = [{"state": "active"}, {"jobs": [
            {"title": "another", "url": provision.WORKFLOW + "/dispatches"}]}]
        with self.assertRaises(RuntimeError):
            provision.configure("test-api", "test-dispatch")
        self.assertEqual(request.call_count, 2)
