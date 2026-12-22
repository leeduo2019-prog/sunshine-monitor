import json
import os
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BEIJING = timezone(timedelta(hours=8))
HOURS = (8, 12, 16, 21)
START_MINUTE = 47
ROOT = Path("gh-pages-data")
LEDGER = Path("data/monitor_slots.json")


def slotKey(created):
    local = created.astimezone(BEIJING) - timedelta(minutes=START_MINUTE)
    if local.hour < HOURS[0]:
        local -= timedelta(days=1)
        hour = HOURS[-1]
    else:
        hour = max(h for h in HOURS if h <= local.hour)
    return f"{local.date()}-{hour:02d}"


def readLedger():
    path = ROOT / LEDGER
    if not path.exists():
        return {}
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, dict):
        raise ValueError("Invalid slot ledger")
    return records


def plan(created, now, records):
    key = slotKey(created)
    if key != slotKey(now):
        return key, "expired"
    if key in records:
        return key, "duplicate"
    return key, "ready"


def writeLedger(records):
    keys = sorted(records)[-128:]
    (ROOT / LEDGER).write_text(json.dumps({k: records[k] for k in keys}, indent=2) + "\n", encoding="utf-8")


def claim():
    key = os.getenv("MONITOR_SLOT")
    if not key:
        return
    records = readLedger()
    if key != slotKey(datetime.now(BEIJING)) or key in records:
        raise RuntimeError("Duplicate or expired slot")
    records[key] = {"run": os.environ["GITHUB_RUN_ID"], "source": os.environ["MONITOR_SOURCE"],
                    "status": "claimed", "claim": uuid.uuid4().hex}
    writeLedger(records)
    # A non-fast-forward rejection must stop the process before any billable or outbound call.
    for args in (["add", str(LEDGER)], ["commit", "-m", f"chore(monitor): claim {key}"],
                 ["push", "origin", "HEAD:gh-pages"]):
        subprocess.run(["git", *args], cwd=ROOT, check=True)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("claimed=true", file=output)


def finish():
    key = os.environ["MONITOR_SLOT"]
    records = readLedger()
    if records.get(key, {}).get("run") != os.environ["GITHUB_RUN_ID"]:
        return
    records[key]["status"] = os.environ["MONITOR_OUTCOME"]
    writeLedger(records)


def prepare():
    created = datetime.fromisoformat(os.environ["RUN_CREATED"].replace("Z", "+00:00"))
    key, reason = plan(created, datetime.now(BEIJING), readLedger())
    print(f"Slot {key} source={os.environ['MONITOR_SOURCE']} decision={reason}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"key={key}", file=output)
        print(f"decision={reason}", file=output)


if __name__ == "__main__":
    import sys
    {"prepare": prepare, "finish": finish}[sys.argv[1]]()
