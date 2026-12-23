import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import crawler
import gemini
import main
from config import DingTalkConfig, AppPaths, FilterConfig, GeminiConfig, chinaNow
from dedup import loadHistory, unseen
from dingtalk_notifier import render, batches, sendBatch
from parser import parseProject


def notice(key="1", name="工程审计服务"):
    return parseProject(dict(id=key, businessName=name, releaseTime=1797921600000,
                             noticeType=1, publishStatus=1, remarks="<p>预算20万元</p>"))


def response(value):
    result = Mock(status_code=200)
    result.json.return_value = {"candidates": [{"finishReason": "STOP", "content": {
        "parts": [{"text": json.dumps(value)}]}}]}
    return result


class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target in [
            patch.object(AppPaths, "HISTORY_FILE", Path(tmp.name) / "state.json"),
            patch.multiple(DingTalkConfig, WEBHOOK_URL="https://example.invalid/?token=test", SECRET="test"),
            patch.object(FilterConfig, "KEYWORDS", ["审计"]),
            patch.multiple(GeminiConfig, ENABLED=True, KEY="fake", MAX_CALLS=5, MAX_DETAILS=2, DETAIL_RESERVE=2, BATCH_SIZE=3),
            patch("gemini.fillDetails"), patch("gemini.time.sleep"),
        ]:
            target.start()
            self.addCleanup(target.stop)

    def testRepeatedPage(self):
        driver = Mock()
        driver.execute_script.side_effect = [
            {"rows": [{"id": key}], "size": 1, "page": 2, "total": 2} for key in ["1", "2"]
        ]
        self.assertEqual(crawler.readPage(driver, 2, ("1",))["rows"][0]["id"], "2")

    def testSameName(self):
        self.assertEqual(len(unseen([notice(), notice("2"), notice()], loadHistory())), 2)
        self.assertIn("id=2&", notice("2")["url"])

    def testLegacy(self):
        item = notice()
        item["date"] = chinaNow().date().isoformat()
        AppPaths.HISTORY_FILE.write_text(json.dumps({item["name"]: item["date"]}))
        self.assertEqual(unseen([item], loadHistory()), [])

    def testInvalidState(self):
        AppPaths.HISTORY_FILE.write_text("{")
        with self.assertRaises(ValueError):
            loadHistory()

    @patch("main.sendBatch", side_effect=[False, True])
    def testRetry(self, send):
        self.assertFalse(main.deliver(loadHistory(), [notice()]))
        state = loadHistory()
        self.assertFalse(state["sent"])
        self.assertNotIn("body", state["pending"]["1"])
        self.assertTrue(main.deliver(state, []))
        self.assertIn("1", loadHistory()["sent"])
        self.assertFalse(loadHistory()["pending"])

    @patch("main.sendBatch")
    @patch("main.crawl", return_value=([], False))
    def testPartial(self, crawl, send):
        self.assertEqual(main.run(), 1)
        send.assert_not_called()

    @patch("gemini.requests.post")
    def testNoKey(self, post):
        GeminiConfig.KEY = ""
        self.assertEqual(len(gemini.selectProjects([notice()])), 1)
        post.assert_not_called()

    @patch("gemini.requests.post")
    def testLimit(self, post):
        post.return_value = Mock(status_code=429, headers={"Retry-After": "120"})
        self.assertEqual(len(gemini.selectProjects([notice(), notice("2", "家具")])), 1)
        self.assertEqual(post.call_count, 1)

    @patch("gemini.Gemini.ask", return_value=[0])
    def testBadLength(self, ask):
        GeminiConfig.MAX_DETAILS = 0
        self.assertEqual(len(gemini.selectProjects([notice(), notice("2")])), 2)

    @patch("gemini.requests.post")
    def testKeywordGateAndEvidence(self, post):
        post.side_effect = [response([2]), response({
            "summary": "投资评审服务", "budget": "预算20万元", "qualification": "虚构条件"
        })]
        GeminiConfig.MAX_CALLS = 2
        items = gemini.selectProjects([notice("2", "投资评审"), notice(), notice("3", "家具")])
        self.assertEqual([p["id"] for p in items], ["1"])
        self.assertIn("预算20万元", render(items[0]))
        self.assertNotIn("虚构条件", render(items[0]))
        self.assertEqual(post.call_count, 2)

    @patch("gemini.requests.post")
    def testNoAiCallForNonmatchingNotice(self, post):
        item = notice("2", "办公用品")
        self.assertEqual(gemini.selectProjects([item], sample=item, backlog=[item]), [])
        post.assert_not_called()

    def testRedaction(self):
        self.assertEqual(gemini.publicText("服务范围。联系人：张三"), "服务范围。")

    @patch("dingtalk_notifier.requests.post")
    def testDingTalk(self, post):
        post.return_value.json.return_value = {"errcode": 0}
        self.assertTrue(sendBatch([]))
        post.assert_not_called()
        expectedLink = "[下载最新版历史公告 Excel](https://raw.githubusercontent.com/leeduo2019-prog/sunshine-monitor/gh-pages/data/historical-notices.xlsx)"
        for supplement in (False, True):
            self.assertTrue(sendBatch([dict(notice(), supplement=supplement)]))
            body = json.loads(post.call_args.kwargs["data"])
            text = body["markdown"]["text"]
            self.assertIn("查看公告", text)
            self.assertTrue(text.endswith(expectedLink))
            self.assertEqual(text.count(expectedLink), 1)
        post.return_value.json.return_value = {"errcode": 1}
        self.assertFalse(sendBatch([notice()]))
        self.assertGreater(len(list(batches([notice()] * 100))), 1)

    @patch("main.sendBatch", return_value=True)
    @patch("main.crawl")
    def testSecondRun(self, crawl, send):
        GeminiConfig.ENABLED = False
        crawl.return_value = ([notice(), notice("2", "办公家具")], True)
        self.assertEqual(main.run(), 0)
        self.assertEqual(main.run(), 0)
        send.assert_called_once()

    @patch("gemini.requests.post", side_effect=gemini.requests.Timeout)
    def testTimeout(self, post):
        self.assertEqual(len(gemini.selectProjects([notice()])), 1)

    @patch("crawler.webdriver.Chrome")
    @patch("crawler.collect")
    def testCompleteScanSupersedesPartial(self, collect, chrome):
        collect.side_effect = [([notice()], False), ([notice("2")], True)]
        with patch.object(crawler.Config, "MAX_RETRIES", 2):
            projects, complete = crawler.crawl()
        self.assertTrue(complete)
        self.assertEqual([p['id'] for p in projects], ['2'])

    @patch("gemini.requests.post")
    def testRecovery(self, post):
        post.side_effect = [Mock(status_code=503, headers={}), gemini.requests.Timeout(),
                            response([2]), response({"summary": "财务审计"})]
        result = gemini.selectProjects([notice()])
        self.assertEqual(result[0]["summary"], "财务审计")
        self.assertEqual(post.call_count, 4)

    @patch("gemini.requests.post")
    def testReservedDetail(self, post):
        post.side_effect = [Mock(status_code=503, headers={})] * 3 + [
            response({"summary": "造价审核"})]
        result = gemini.selectProjects([notice()])
        self.assertEqual(result[0]["summary"], "造价审核")
        self.assertEqual(post.call_count, 4)

    @patch("gemini.requests.post")
    def testTotalBudget(self, post):
        post.return_value = Mock(status_code=503, headers={})
        gemini.selectProjects([notice(), notice("2")])
        self.assertEqual(post.call_count, 5)

    @patch("gemini.requests.post")
    def testRateLimitBackoff(self, post):
        GeminiConfig.MAX_DETAILS = 0
        post.side_effect = [Mock(status_code=429, headers={"Retry-After": "44"}), response([0])]
        with patch("gemini.time.monotonic", return_value=10), patch("gemini.time.sleep") as sleep:
            gemini.selectProjects([notice("2", "工程审计")])
            sleep.assert_called_with(44)

    @patch("gemini.requests.post")
    def testManualSampleDoesNotResend(self, post):
        sample = notice()
        post.return_value = response({"summary": "财务服务"})
        self.assertEqual(gemini.selectProjects([], sample=sample), [])
        self.assertNotIn("summary", sample)
        post.assert_called_once()

    @patch("gemini.requests.post")
    def testAuthFailure(self, post):
        post.return_value.status_code = 403
        self.assertEqual(len(gemini.selectProjects([notice()])), 1)
        post.assert_called_once()

    @patch("gemini.requests.post")
    def testThreeRetries(self, post):
        GeminiConfig.MAX_DETAILS = 0
        post.return_value = Mock(status_code=503, headers={})
        gemini.selectProjects([notice()])
        self.assertEqual(post.call_count, 4)

    @patch("gemini.requests.post")
    def testBatchOrderAndEvidence(self, post):
        post.return_value = response([
            {"index": 1, "summary": "第二项", "budget": "预算20万元"},
            {"index": 0, "summary": "第一项", "budget": "预算20万元"},
        ])
        a, b = notice(), notice("2")
        b["body"] = "法律咨询"
        gemini.selectProjects([], backlog=[a, b])
        post.assert_called_once()
        self.assertEqual(a["summary"], "第一项")
        self.assertEqual(b["summary"], "第二项")
        self.assertNotIn("budget", b)

    @patch("gemini.requests.post")
    def testAmbiguousAndMissingResults(self, post):
        post.return_value = response([{"index": 0, "summary": "A"}, {"index": 0, "summary": "B"}])
        items = [notice(), notice("2")]
        gemini.selectProjects([], backlog=items)
        self.assertFalse(any("summary" in p for p in items))

    def testUnreadableBodyRotates(self):
        state = loadHistory()
        state["sent"] = dict.fromkeys(["1", "2"], chinaNow().date().isoformat())
        state["backlog"] = {k: main.metadata(notice(k)) for k in state["sent"]}
        items = main.restoreBacklog(state, [])
        GeminiConfig.MAX_DETAILS = 1
        gemini.selectProjects([], backlog=items)
        main.supplement(state, items)
        self.assertEqual(list(loadHistory()["backlog"]), ["2", "1"])

    def testMigrationGuard(self):
        import hashlib
        ids = [str(i) for i in range(36)]
        state = loadHistory()
        state["sent"] = dict.fromkeys(ids, chinaNow().date().isoformat())
        self.assertEqual(main.migrationIds(state), [])
        digest = hashlib.sha256(",".join(ids).encode()).hexdigest()
        with patch.object(main, "LEGACY_SNAPSHOT", digest):
            rows = [notice(i) for i in ids]
            backlog = main.restoreBacklog(state, rows)
            self.assertEqual([p["id"] for p in backlog], ids[27:] + ids[:20])
            state["backlog"].clear()
            self.assertFalse(main.restoreBacklog(state, rows))

    def testSizeLimit(self):
        items = [dict(notice(str(i)), body="文" * 9000) for i in range(3)]
        self.assertEqual(len(list(gemini.detailGroups(items))), 3)

    @patch("main.sendBatch", side_effect=[True, False, True])
    def testQueueSurvivesFailure(self, send):
        item = notice()
        self.assertTrue(main.deliver(loadHistory(), [item]))
        state = loadHistory()
        self.assertNotIn("body", state["backlog"]["1"])
        self.assertFalse(unseen([item], state))
        backlog = main.restoreBacklog(state, [])
        backlog[0]["summary"] = "新增摘要"
        self.assertFalse(main.supplement(state, backlog))
        self.assertIn("1", loadHistory()["backlog"])
        self.assertTrue(main.supplement(loadHistory(), backlog))
        self.assertTrue(main.supplement(loadHistory(), backlog))
        self.assertEqual(send.call_count, 3)
        self.assertFalse(loadHistory()["backlog"])
        self.assertNotIn("招标人", render(send.call_args.args[0][0]))

    @patch.dict("os.environ", {"GITHUB_EVENT_NAME": "workflow_dispatch", "BACKFILL_IDS": "1,2,3,1"})
    def testExplicitMigration(self):
        state = loadHistory()
        state["sent"] = {"1": "2026-12-22", "2": "2026-12-22"}
        state["summarized"]["2"] = "2026-12-22"
        rows = [notice(), notice("2"), notice("3")]
        self.assertEqual([p["id"] for p in main.restoreBacklog(state, rows)], ["1"])

    @patch("main.sendBatch", return_value=True)
    @patch("main.crawl")
    @patch("gemini.requests.post")
    @patch.dict("os.environ", {"GITHUB_EVENT_NAME": "workflow_dispatch", "BACKFILL_IDS": ""})
    def testCrossRun(self, post, crawl, send):
        crawl.return_value = ([notice()], True)
        post.side_effect = [response([2]), response({}), response({"summary": "成功"})]
        self.assertEqual(main.run(), 0)
        self.assertEqual(main.run(), 0)
        self.assertEqual(main.run(), 0)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(post.call_count, 3)
        self.assertTrue(send.call_args.args[0][0]["supplement"])
        self.assertIn("1", loadHistory()["summarized"])

    @patch("main.sendBatch")
    def testUnmatchedNoticesNeverSent(self, send):
        state = loadHistory()
        item = notice("9", "办公家具")
        state["pending"]["9"] = main.metadata(item)
        state["backlog"]["9"] = main.metadata(item)
        state["sent"]["9"] = chinaNow().date().isoformat()
        self.assertTrue(main.deliver(state, [item, notice("10", "办公桌")]))
        self.assertTrue(main.supplement(state, [dict(item, summary="不匹配")]))
        self.assertEqual(main.restoreBacklog(state, []), [])
        self.assertEqual(loadHistory()["pending"], {})
        self.assertEqual(loadHistory()["backlog"], {})
        send.assert_not_called()
