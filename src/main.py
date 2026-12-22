import logging
import os
import sys

from config import CrawlerConfig, DingTalkConfig, FilterConfig, chinaNow, setup_logging
from crawler import crawl
from dedup import loadHistory, saveHistory, unseen
from dingtalk_notifier import batches, sendBatch, sendStatus
from gemini import selectProjects

logger = logging.getLogger(__name__)


def deliver(state, selected):
    # The public state branch only needs public metadata to replay a failed message.
    pending = state["pending"]
    messages = dict(pending)
    for item in selected:
        key = item["id"]
        pending[key] = {k: item[k] for k in (
            "id", "name", "owner", "date", "code", "url", "deadline", "registration", "download"
        )}
        messages[key] = item
    saveHistory(state)
    for batch in batches(messages.values()):
        if not sendBatch(batch):
            return False
        logger.info("DingTalk confirmed notices=%d summaries=%d",
                    len(batch), sum(bool(p.get("summary")) for p in batch))
        for item in batch:
            key = item["id"]
            state["sent"][key] = chinaNow().date().isoformat()
            del pending[key]
        saveHistory(state)
    return True


def run():
    state = loadHistory()
    if state["pending"] and not deliver(state, []):
        return 1
    projects, complete = crawl()
    candidates = unseen(projects, state)
    sample = None
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        sample = next((p for p in projects if p["id"] in state["sent"] and p.get("body")), None)
    selected = selectProjects(candidates, state["ignored"], sample)
    logger.info("Collected %d, unseen %d, selected %d", len(projects), len(candidates), len(selected))
    if not deliver(state, selected):
        return 1
    if not complete:
        sendStatus(f"采集不完整，已获取 {len(projects)} 条公告。请检查翻页和 MAX_PAGES。")
        return 1
    if not selected and not sendStatus(f"近三天共检查 {len(projects)} 条采购公告，本轮无新增匹配。"):
        return 1
    return 0


def main():
    setup_logging()
    if not (DingTalkConfig.WEBHOOK_URL and DingTalkConfig.SECRET and FilterConfig.KEYWORDS
            and CrawlerConfig.TARGET_URL and CrawlerConfig.MAX_PAGES > 0):
        logger.error("Invalid monitor configuration")
        return 1
    try:
        return run()
    except Exception:
        logger.exception("Monitor failed")
        sendStatus("监控异常，采集或通知可能不完整，请核查运行日志。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
