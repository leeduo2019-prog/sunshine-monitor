import logging
import time

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from config import CrawlerConfig as Config
from parser import parseProject

logger = logging.getLogger(__name__)

# Snapshot one render so IDs and bodies cannot drift apart during pagination.
SNAPSHOT = """
const state = document.querySelector('.trade-head-container')?.__vue__?._data;
if (!state || state.loading || !Array.isArray(state.showList)) return null;
const {page, size, total, showList} = state;
if (showList.length !== document.querySelectorAll('div.show-item').length) return null;
if (!showList.length && !document.body.innerText.includes('暂无数据')) return null;
return {page, size, total, rows: showList};
"""


def readPage(driver, number, previous=()):
    def ready(browser):
        data = browser.execute_script(SNAPSHOT)
        if not data or int(data["page"]) != number:
            return False
        ids = tuple(str(row["id"]) for row in data["rows"])
        if ids and ids == previous:
            return False
        if len(ids) != min(int(data["size"]), int(data["total"]) - (number - 1) * int(data["size"])):
            return False
        return data

    timeout = Config.PAGE_NAVIGATION_TIMEOUT if previous else Config.ELEMENT_WAIT_TIMEOUT
    return WebDriverWait(driver, timeout, poll_frequency=0.4).until(ready)


def mergeWindow(windows, total, first, last, projects):
    # Equal timestamps can shuffle rows at a page boundary between requests.
    signature = (total, frozenset(first), frozenset(last))
    merged = windows.setdefault(signature, {})
    merged.update(projects)
    logger.info("Stable window unique notices %s/%s", len(merged), total)
    if len(merged) > total:
        logger.warning("Window membership changed, discarding stale rows")
        windows[signature] = projects.copy()
        return list(projects.values()), False
    return list(merged.values()), len(merged) == total


def collect(driver, limit, windows):
    driver.get(Config.TARGET_URL)
    readPage(driver, 1)
    for label in ("采购公告", "近三天"):
        radio = driver.find_element(By.XPATH, f"//label[normalize-space(.)='{label}']")
        if "is-checked" not in radio.get_attribute("class"):
            driver.execute_script("window.monitorRows = document.querySelector('.trade-head-container').__vue__._data.showList")
            radio.click()
            WebDriverWait(driver, Config.ELEMENT_WAIT_TIMEOUT).until(
                lambda d: d.execute_script("""
                    const s = document.querySelector('.trade-head-container').__vue__._data;
                    return !s.loading && s.showList !== window.monitorRows;
                """) and "is-checked" in radio.get_attribute("class")
            )
        data = readPage(driver, 1)

    if int(data["total"]) <= int(data["size"]):
        unique = {str(row["id"]): parseProject(row) for row in data["rows"]}
        return list(unique.values()), len(unique) == int(data["total"])
    driver.find_element(By.CSS_SELECTOR, ".el-pagination__sizes input").click()
    choices = WebDriverWait(driver, 5).until(
        lambda d: [e for e in d.find_elements(By.CSS_SELECTOR, ".el-select-dropdown__item")
                   if e.is_displayed() and "条/页" in e.text]
    )
    largest = max(choices, key=lambda e: int(e.text.split("条")[0]))
    size = int(largest.text.split("条")[0])
    largest.click()
    WebDriverWait(driver, Config.ELEMENT_WAIT_TIMEOUT).until(
        lambda d: (d.execute_script(SNAPSHOT) or {}).get("size") == size
    )
    data = readPage(driver, 1)
    first = [str(row["id"]) for row in data["rows"]]
    projects = {}
    total = int(data["total"])
    for number in range(1, limit + 1):
        rows = data["rows"]
        for row in rows:
            project = parseProject(row)
            projects[project["id"]] = project
        logger.info("Page %s, unique notices %s/%s", number, len(projects), total)
        if int(data["total"]) != total:
            logger.warning("Notice count changed during scan")
            return list(projects.values()), False
        if len(projects) == total:
            return list(projects.values()), True
        if number * int(data["size"]) >= total:
            return mergeWindow(windows, total, first, [str(row["id"]) for row in rows], projects)
        if number == limit:
            break
        previous = tuple(str(row["id"]) for row in rows)
        driver.find_element(By.CSS_SELECTOR, ".el-pagination .btn-next").click()
        data = readPage(driver, number + 1, previous)
    return list(projects.values()), False


def browserOptions():
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--window-size=1600,1000")
    options.add_argument("--disable-dev-shm-usage")
    return options


def crawl():
    options = browserOptions()
    collected = {}
    windows = {}
    for attempt in range(1, Config.MAX_RETRIES + 1):
        try:
            with webdriver.Chrome(options=options) as driver:
                driver.set_page_load_timeout(Config.PAGE_LOAD_TIMEOUT)
                items, complete = collect(driver, Config.MAX_PAGES, windows)
                if complete:
                    return items, True
                collected.update((item["id"], item) for item in items)
                if attempt == Config.MAX_RETRIES:
                    return list(collected.values()), complete
                time.sleep(Config.RETRY_DELAY)
        except Exception:
            logger.exception("Collection attempt %s failed", attempt)
            if attempt == Config.MAX_RETRIES:
                if collected:
                    return list(collected.values()), False
                raise
            time.sleep(Config.RETRY_DELAY * attempt)
    raise ValueError("Invalid MAX_RETRIES")


def fillDetails(items):
    missing = [item for item in items if len(item.get("body", "")) < 100]
    if not missing:
        return
    try:
        with webdriver.Chrome(options=browserOptions()) as driver:
            driver.set_page_load_timeout(25)
            for item in missing:
                try:
                    # Clear the previous SPA route to avoid reading a stale notice.
                    driver.get("about:blank")
                    driver.get(item["url"])
                    item["body"] = WebDriverWait(driver, 12).until(
                        lambda d: next((e.text for e in d.find_elements(
                            By.CSS_SELECTOR, ".trade-detail-container .custom-content, .trade-detail-container .container-border .content-part"
                        ) if len(e.text) >= 100 and "平台服务" not in e.text[:16]), False)
                    )
                except Exception as exc:
                    logger.warning("Detail unavailable: %s", type(exc).__name__)
    except Exception as exc:
        logger.warning("Detail browser unavailable: %s", type(exc).__name__)
