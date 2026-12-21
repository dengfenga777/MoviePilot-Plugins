"""CHDBits H&R. Never use elapsed time since completion as seeding time."""
import html
import re
from urllib.parse import urlsplit

CHD_HOST = re.compile(r"(?:^|\.)(?:pt)?chdbits?\.[a-z0-9.-]+$", re.I)
CHD_TAG = re.compile(r"彩虹[岛島]|(?<![a-z0-9])(?:pt)?chd(?:bits?)?(?![a-z0-9])", re.I)
HR = r"(?:h\s*&?\s*r|hit[ -]?and[ -]?run)"


def chd_url(url):
    try:
        return bool(CHD_HOST.search(urlsplit(str(url)).hostname or ""))
    except ValueError:
        return False


def hours(text):
    text = html.unescape(str(text)).replace("\xa0", " ")
    text = re.sub(r"<[^>]+>", " ", text)
    levels = set()
    for level, limit in ((3, 72), (5, 120)):
        if re.search(rf"(?<![a-z0-9])h(?:&?r)?[-_ ]?{level}(?![a-z0-9])"
                     rf"|{HR}\s*[:：=-]?\s*{level}\s*(?:days?|d\b|天)"
                     rf"|{HR}\s*[:：=-]?\s*{limit}\s*(?:hours?|h\b|小时)", text, re.I):
            levels.add(limit)
    if levels:
        return max(levels)
    if re.search(rf"(?<![a-z0-9]){HR}(?![a-z0-9])|三级置顶", text, re.I):
        return 120
    return 0


def rss_hours(result, site, url):
    if not (CHD_TAG.search(str(site)) or any(chd_url(x) for x in
            (url, result.get("link"), result.get("enclosure")))):
        return 0
    marker = result.get("hr") or result.get("h_and_r") or result.get("hit_and_run")
    text = " ".join(str(result.get(k) or "") for k in
                    ("title", "subtitle", "description", "labels", "tags", "category"))
    level = hours(text)
    if marker:
        explicit = hours(f"H&R: {marker}") if str(marker).lower() not in ("3", "5") else int(marker)*24
        level = max(level, explicit)
    return level or 120


def known_hours(item, records):
    tags = " ".join(item["tags"])
    note = item["comment"]
    saved = records.get(item["id"].lower(), 0)
    known = saved or CHD_TAG.search(tags + " " + note) or chd_url(item["tracker"])
    if not known:
        return 0
    return max(saved, hours(tags), hours(note), hours(item["name"])) or 120


def protection(item, downloader, records):
    """Return a blocking reason. Unknown CHD level gets the longer window."""
    seconds = item["actual_seed"]
    if seconds >= 120 * 3600:
        return ""
    limit = known_hours(item, records)
    if not limit:
        try:
            trackers = downloader.get_trackers(item["id"])
            urls = [x for x in (trackers or []) if "://" in str(x)]
        except Exception:
            return "Tracker 查询异常"
        if not urls:
            return "Tracker 来源不明"
        if not any(chd_url(x) for x in urls):
            return ""
        limit = max(hours(" ".join(item["tags"])), hours(item["comment"]), hours(item["name"])) or 120
    if seconds < limit * 3600:
        return f"CHD HR 保护，实际做种 {seconds / 3600:.1f} / {limit} 小时"
    return ""
