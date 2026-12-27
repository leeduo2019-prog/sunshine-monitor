import hashlib
import logging
import os
import sys

from notice_archive import stageNotices
from config import GeminiConfig, CrawlerConfig, DingTalkConfig, FilterConfig, chinaNow, setup_logging
from crawler import crawl
from dedup import loadHistory, saveHistory, unseen
from dingtalk_notifier import batches, sendBatch
from parser import matches
from gemini import selectProjects
from slot import claim

logger = logging.getLogger(__name__)


def metadata(item):
    return {k: item[k] for k in (
        "id", "name", "owner", "date", "code", "url", "deadline", "registration", "download"
    )}


def deliver(state, selected):
    pending = state["pending"]
    for key, item in list(pending.items()):
        if not matches(item):
            del pending[key]
    messages = dict(pending)
    for item in selected:
        key = item["id"]
        if key in state["sent"] or not matches(item):
            continue
        pending[key] = metadata(item)
        messages[key] = item
    saveHistory(state)
    for batch in batches(messages.values()):
        if not sendBatch(batch):
            return False
        logger.info("DingTalk confirmed notices=%d summaries=%d",
                    len(batch), sum(bool(p.get("summary")) for p in batch))
        for item in batch:
            key = item["id"]
            today = chinaNow().date().isoformat()
            state["sent"][key] = today
            if item.get("summary"):
                state["summarized"][key] = today
            elif GeminiConfig.ENABLED and GeminiConfig.KEY and GeminiConfig.MAX_DETAILS > 0:
                state["backlog"][key] = pending[key]
            del pending[key]
        saveHistory(state)
    return True


# Only this ordered pre-migration snapshot has delivery logs supporting this split.
LEGACY_SNAPSHOT = "b87ea5fcb3d17629489c4132a036d0a41c849908b52fb4f8d02812b00a88409f"


def migrationIds(state):
    ids = list(state["sent"])
    if hashlib.sha256(",".join(ids).encode()).hexdigest() != LEGACY_SNAPSHOT:
        return []
    # Runs 51000686391 and 51001591779 delivered 20 plain notices, then 7 summaries and 9 plain notices.
    return ids[27:] + ids[:20]


def restoreBacklog(state, projects):
    current = {item["id"]: item for item in projects}
    queue = state["backlog"]
    # Pre-migration history lacks summary flags. Only seed explicitly verified IDs.
    seeds = migrationIds(state) if not state.get("migrationDone") else []
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        seeds.extend(os.getenv("BACKFILL_IDS", "").split(","))
    for key in seeds:
        key = key.strip()
        if key in current and key in state["sent"] and key not in state["summarized"]:
            queue.setdefault(key, metadata(current[key]))
    if seeds:
        state["migrationDone"] = True
    eligible = []
    for key, item in list(queue.items()):
        notice = current.get(key, item)
        if matches(notice):
            eligible.append(dict(notice))
        else:
            del queue[key]
    saveHistory(state)
    logger.info("Analysis queue start=%d", len(eligible))
    return eligible


def supplement(state, backlog):
    ready = [dict(item, supplement=True) for item in backlog
             if matches(item) and item.get("summary") and item["id"] in state["backlog"]
             and item["id"] not in state["summarized"]]
    # Give untried entries priority over unavailable bodies on the next run.
    for item in backlog:
        key = item["id"]
        if item.get("_attempted") and not item.get("summary") and key in state["backlog"]:
            state["backlog"][key] = state["backlog"].pop(key)
    if backlog:
        saveHistory(state)
    for batch in batches(ready):
        if not sendBatch(batch):
            return False
        for item in batch:
            key = item["id"]
            state["summarized"][key] = chinaNow().date().isoformat()
            del state["backlog"][key]
        saveHistory(state)
        logger.info("DingTalk confirmed supplemental summaries=%d", len(batch))
    logger.info("Analysis queue remaining=%d", len(state["backlog"]))
    return True


def run():
    state = loadHistory()
    hadPending = bool(state["pending"])
    # A failed crawl before first delivery must leave the slot available for a retry.
    if not hadPending:
        projects, complete = crawl()
    try:
        claim()
    except Exception:
        logger.exception("Slot claim failed, skipping Gemini and DingTalk")
        return 1
    if hadPending:
        if not deliver(state, []):
            return 1
        projects, complete = crawl()
    stageNotices(projects)
    candidates = unseen(projects, state)
    backlog = restoreBacklog(state, projects)
    sample = None
    if (os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.getenv("MONITOR_SOURCE") != "external"):
        sample = next((p for p in projects if p["id"] in state["sent"]
                       and p["id"] not in state["summarized"] and p.get("body") and matches(p)), None)
    selected = selectProjects(candidates, sample, backlog)
    logger.info("Collected %d, unseen %d, selected %d", len(projects), len(candidates), len(selected))
    if not deliver(state, selected) or not supplement(state, backlog):
        return 1
    if not complete:
        logger.error("Incomplete crawl: %d notices collected", len(projects))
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
        return 1


if __name__ == "__main__":
    sys.exit(main())
