import json
import os
from datetime import timedelta
from config import AppPaths, chinaNow


def loadHistory():
    path = AppPaths.HISTORY_FILE
    if not path.exists():
        state = {}
    else:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    if "sent" not in state:
        state = {"legacy": state, "sent": {}, "pending": {}, "ignored": {}}
    cutoff = (chinaNow().date() - timedelta(days=30)).isoformat()
    for field in ("sent", "legacy", "ignored"):
        state[field] = {k: v for k, v in state[field].items() if v >= cutoff}
    state["summarized"] = {k: v for k, v in state.get("summarized", {}).items() if k in state["sent"]}
    state["backlog"] = {k: v for k, v in state.get("backlog", {}).items()
                        if k in state["sent"] and k not in state["summarized"]}
    return state


def saveHistory(state):
    path = AppPaths.HISTORY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def unseen(projects, state):
    result = {}
    for item in projects:
        key = item["id"]
        if key in state["sent"] or key in state["pending"]:
            continue
        # Old records have no IDs. Only suppress notices published by the legacy send date.
        if item["date"] <= state["legacy"].get(item["name"], ""):
            continue
        result[key] = item
    return list(result.values())
