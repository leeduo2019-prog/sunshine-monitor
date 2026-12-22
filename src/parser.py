from datetime import datetime
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from config import chinaNow, FilterConfig


def formatTime(value):
    if not value:
        return ""
    return datetime.fromtimestamp(int(value) / 1000, chinaNow().tzinfo).strftime("%Y-%m-%d %H:%M")


def parseProject(row):
    if not row.get("id") or not row.get("businessName") or not row.get("releaseTime"):
        raise ValueError("Incomplete notice")
    params = {
        "id": row["id"],
        "noticeType": row["noticeType"],
        "publishStatus": row["publishStatus"],
        "systemStatus": str(row.get("systemStatus") or False).lower(),
    }
    return {
        "id": str(row["id"]),
        "name": row["businessName"].strip(),
        "owner": row.get("tendererName") or "未知",
        "code": row.get("purchaseProjectCode") or "",
        "date": formatTime(row["releaseTime"])[:10],
        "deadline": formatTime(row.get("bidEndTime")),
        "download": formatTime(row.get("tenderDocGetEndTime")),
        "registration": formatTime(row.get("registrationEndTime")),
        "url": "https://www.qdygcg.com/web-portal/#/trade-info-detail?" + urlencode(params),
        "body": BeautifulSoup(row.get("remarks") or "", "lxml").get_text(strip=True),
    }


def matches(item):
    return any(word in item["name"] or word in item["owner"] for word in FilterConfig.KEYWORDS)
