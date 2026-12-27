import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import provision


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
        self.assertEqual(jobs[0]["schedule"]["hours"], [8, 16])
        self.assertEqual(jobs[0]["schedule"]["minutes"], [0])
        self.assertEqual(jobs[0]["schedule"]["timezone"], "Asia/Shanghai")
        self.assertEqual(json.loads(jobs[0]["extendedData"]["body"])["inputs"], {"source": "external"})

    @patch("provision.request")
    def testRejectConflicts(self, request):
        request.side_effect = [{"state": "active"}, {"jobs": [
            {"title": "another", "url": provision.WORKFLOW + "/dispatches"}]}]
        with self.assertRaises(RuntimeError):
            provision.configure("test-api", "test-dispatch")
        self.assertEqual(request.call_count, 2)
