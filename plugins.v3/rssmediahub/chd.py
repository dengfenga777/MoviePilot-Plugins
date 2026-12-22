"""CHD detail verification. Only numeric IDs and verdicts are persisted."""
import re
from urllib.parse import parse_qs, urlsplit

from . import hr

HOSTS = ("ptchdbits.co", "chdbits.co")


def torrent_id(*urls):
    ids = set()
    for url in urls:
        try:
            p = urlsplit(str(url or ""))
            if (p.hostname not in HOSTS or p.scheme != "https" or p.username is not None
                    or p.path not in ("/details.php", "/download.php")):
                continue
            for value in parse_qs(p.query).get("id", []):
                if re.fullmatch(r"[1-9][0-9]{0,11}", value):
                    ids.add(value)
        except ValueError:
            continue
    return ids.pop() if len(ids) == 1 else None


def parse(content, tid):
    from bs4 import BeautifulSoup
    page = BeautifulSoup(content, "html.parser")
    if not page.select_one('a[href*="userdetails.php"]'):
        return None
    links = [a["href"] for a in page.select('a[href*="download.php?id="]')]
    if not any(re.match(rf"^(?:https://(?:pt)?chdbits\.co/|/)?download\.php\?id={re.escape(tid)}(?:&|$)", x)
               for x in links):
        return None
    rows = [n.parent for n in page.select("td.rowhead")
            if n.get_text(strip=True) in ("基本信息", "基本資訊")]
    if len(rows) != 1 or rows[0].name != "tr":
        return None
    row = rows[0]
    text = row.get_text(" ", strip=True)
    if not all(re.search(x, text) for x in (r"大小\s*[:：]", r"(?:类型|類型)\s*[:：]")):
        return None
    levels = set(re.findall(r"H\s*&\s*R\s*[:：]\s*([1235])\s*(?:days?\b|天)", text, re.I))
    levels.update(re.findall(r"(?<![a-z0-9])H([1235])(?![a-z0-9])", text, re.I))
    if levels:
        return "H" + max(levels)
    if (re.search(r"\bH\s*&?\s*R\b|\bH\d+\b|hit.and.run|保种|考核", text, re.I)
            or row.select_one('img[class*="hit"], .circle, [class*="hnr"]')):
        return None
    # Absence is meaningful only on a complete NexusPHP details page.
    if any(
            x.get_text(strip=True) in ("种子文件", "種子文件") for x in page.select("td.rowhead")):
        return "none"
    return None


def fetch(tid):
    import requests
    from app.sdk.network import SitesHelper
    if not re.fullmatch(r"[1-9][0-9]{0,11}", str(tid)):
        return None
    helper = SitesHelper()
    for host in HOSTS:
        site = helper.get_indexer(host)
        if not site or not site.get("cookie"):
            continue
        headers = {"Cookie": site["cookie"]}
        if site.get("ua"):
            headers["User-Agent"] = site["ua"]
        options = {}
        if site.get("proxy"):
            from app.sdk.config import settings
            options["proxies"] = settings.PROXY
        response = requests.get(f"https://{host}/details.php?id={tid}", headers=headers,
                                allow_redirects=False, timeout=(4, 8), **options)
        if response.status_code == 200:
            return parse(response.content, tid)
        return None
    return None


def enqueue(old, signal, tid):
    if isinstance(old, dict):
        record = dict(old)
        record["signal"] = hr.combine(old.get("signal"), signal)
        return record
    signal = hr.combine(hr.stored(old), signal)
    if not tid:
        return signal
    return {"id": tid, "signal": signal, "detail": None, "next": 0}


def completed(record, result, now):
    if result in ("none", "H1", "H2", "H3", "H5"):
        return dict(record, detail=result, next=0, tries=0)
    tries = min(6, record.get("tries", 0) + 1)
    return dict(record, tries=tries, next=now + min(3600, 120 * 2**(tries-1)))
