import json
import os
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from slot import HOURS

REPO = "leeduo2019-prog/sunshine-monitor"
WORKFLOW = f"https://api.github.com/repos/{REPO}/actions/workflows/monitor.yml"
API = "https://api.cron-job.org/jobs"
TITLE = f"{REPO} Beijing monitor"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(method, url, token, data=None):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
               "Accept": "application/json", "User-Agent": "sunshine-monitor-setup"}
    payload = json.dumps(data).encode() if data is not None else None
    req = Request(url, data=payload, method=method, headers=headers)
    try:
        with build_opener(NoRedirect()).open(req, timeout=20) as response:
            return json.loads(response.read() or b"{}")
    except HTTPError as exc:
        raise RuntimeError(f"{method} {url} returned HTTP {exc.code}") from None


def configure(apiKey, token):
    if not apiKey or not token:
        raise ValueError("Both CRONJOB_API_KEY and MONITOR_DISPATCH_TOKEN are required")
    if request("GET", WORKFLOW, token)["state"] != "active":
        raise RuntimeError("Monitor workflow is disabled")
    job = {
        "title": TITLE, "url": WORKFLOW + "/dispatches", "enabled": True,
        "requestMethod": 1, "saveResponses": False, "redirectSuccess": False,
        "schedule": {"timezone": "Asia/Shanghai", "hours": list(HOURS), "minutes": [0],
                     "mdays": [-1], "months": [-1], "wdays": [-1], "expiresAt": 0},
        "extendedData": {
            "headers": {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                        "Content-Type": "application/json"},
            "body": json.dumps({"ref": "main", "inputs": {"source": "external"}}),
        },
    }
    jobs = request("GET", API, apiKey)["jobs"]
    found = [j for j in jobs if j["title"] == TITLE or j["url"] == job["url"]]
    if not found:
        jobId = int(request("PUT", API, apiKey, {"job": job})["jobId"])
    elif len(found) == 1 and found[0]["title"] == TITLE and found[0]["url"] == job["url"]:
        jobId = int(found[0]["jobId"])
        request("PATCH", f"{API}/{jobId}", apiKey, {"job": job})
    else:
        raise RuntimeError("Conflicting external jobs. No changes made.")
    saved = request("GET", f"{API}/{jobId}", apiKey)["jobDetails"]
    if any(saved[k] != job[k] for k in ("url", "enabled", "requestMethod", "saveResponses")):
        raise RuntimeError("External job verification failed")
    if any(saved["schedule"][k] != v for k, v in job["schedule"].items()):
        raise RuntimeError("Schedule verification failed")
    extra = saved["extendedData"]
    headers = {k.lower(): v for k, v in extra["headers"].items()}
    if (json.loads(extra["body"]) != json.loads(job["extendedData"]["body"])
            or headers.get("authorization") != f"Bearer {token}"):
        raise RuntimeError("Dispatch configuration mismatch")
    print(f"Verified cron-job.org job {jobId} Asia/Shanghai hours={HOURS}")
    if saved.get("nextExecution"):
        print("Next execution", datetime.fromtimestamp(saved["nextExecution"], timezone(timedelta(hours=8))))


if __name__ == "__main__":
    configure(os.environ["CRONJOB_API_KEY"].strip(), os.environ["MONITOR_DISPATCH_TOKEN"].strip())
