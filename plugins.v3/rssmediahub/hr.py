"""CHD per-torrent evidence. Release-group fallback applies only without HR evidence."""
import html
import re
from urllib.parse import urlsplit

CHD_HOST = re.compile(r"(?:^|\.)(?:(?:pt)?chdbits?\.[a-z0-9.-]+|rainbowisland\.co)$", re.I)
CHD_TAG = re.compile(r"彩虹[岛島]|(?<![a-z0-9])(?:pt)?chd(?:bits?)?(?![a-z0-9])", re.I)
HR = r"(?:h\s*&?\s*r|hit[ -]?and[ -]?run)"
NEGATIVE = re.compile(rf"(?:chd[ _-]*)?(?:no[ _-]*{HR}|[无無]\s*{HR}|{HR}\s*[:：=]\s*(?:[无無否]|no|false))", re.I)
LIMIT = {"H1": 24, "H2": 48, "pending": 120, "retry": 120, "verified": 0, "external": 0, "none": 0, "unknown": 120, "hr": 120, "H3": 72, "H5": 120, "legacy": 120}
LABEL = {"H1": "H1", "H2": "H2", "pending": "等待核验", "retry": "核验失败 · 自动重试", "verified": "详情页已核实 · 无 HR", "external": "非官组 · 未见 HR 标记", "none": "明确无 HR", "unknown": "未识别", "hr": "有 HR · 未分级",
         "H3": "H3", "H5": "H5", "legacy": "旧记录 · 未分级"}


def release_group(title):
    """Parse the final release suffix, ignoring media extensions and badges."""
    name = re.sub(r"\.(?:mkv|mp4|ts|m2ts|avi|iso)$", "", str(title).strip(), flags=re.I)
    name = re.sub(r"(?:\s*(?:\[[^\]]*\]|【[^】]*】))+$", "", name).strip()
    match = re.search(r"[-@]([A-Za-z][A-Za-z0-9_]{1,23})$", name)
    if not match:
        return ""
    group = match[1]
    if group.upper() in {"DL", "RIP", "HD", "MA", "DTS", "HDR", "AAC", "HEVC", "WEB",
                         "WEBDL", "WEBRIP", "RAY", "BLURAY", "REMUX", "H264", "H265", "X264",
                         "X265", "FLAC", "ATMOS", "TRUEHD", "PROPER", "REPACK", "COMPLETE",
                         "DV", "SDR", "HDR10", "HFR", "UHD", "HDTV", "MULTI", "IMAX"}:
        return ""
    return group


def group_policy(state, title):
    if state != "unknown":
        return state
    group = release_group(title)
    if not group or "CHD" in group.upper() or re.search(r"[-@]CHD\w*\b|【官[组組]】|\[官方\]", title, re.I):
        return "unknown"
    return "external"


def chd_url(url):
    try:
        return bool(CHD_HOST.search((urlsplit(str(url)).hostname or "").rstrip(".")))
    except ValueError:
        return False


def combine(*states):
    # An old numeric 120 could mean either H5 or a fallback. Do not shorten it.
    for state in ("H5", "legacy", "H3", "H2", "H1", "hr", "retry", "pending", "verified", "none", "unknown"):
        if state in states:
            return state
    return None


def evidence(value, *, structured=False):
    text = html.unescape(str(value)).replace("\xa0", " ")
    text = re.sub(r"<[^>]+>", " ", text).strip()
    if structured:
        if text.casefold() in ("0", "false", "no", "无", "無", "否"):
            return "none"
        if text.casefold() in ("1", "true", "yes", "是"):
            return "hr"
        if re.fullmatch(r"[1235](?:\s*(?:days?|d|天))?", text, re.I):
            return "H" + text[0]
        if re.fullmatch(r"(?:24|48|72|120)\s*(?:hours?|h|小时)?", text, re.I):
            return "H" + str(int(re.match(r"\d+", text)[0]) // 24)
    for level, limit in ((5, 120), (3, 72), (2, 48), (1, 24)):
        if re.search(rf"(?<![a-z0-9])h(?:&?r)?[-_ ]?{level}(?![a-z0-9])"
                     rf"|{HR}\s*[:：=-]?\s*{level}\s*(?:days?|d\b|天)"
                     rf"|{HR}\s*[:：=-]?\s*{limit}\s*(?:hours?|h\b|小时)", text, re.I):
            return f"H{level}"
    # Only a standalone flag or bracketed label is evidence of no HR.
    # In particular the account header H&R: 0 and freeleech are not evidence.
    if NEGATIVE.fullmatch(text):
        return "none"
    parts = re.split(r"[\[【]([^\]】]+)[\]】]", text)
    negative = False
    for i in range(1, len(parts), 2):
        if NEGATIVE.fullmatch(parts[i].strip()):
            parts[i] = ""
            negative = True
    text = " ".join(parts)
    text = re.sub(r"(?i)H&R\s*[:：]\s*0\b", "", text)
    if re.search(rf"(?<![a-z0-9]){HR}(?![a-z0-9])|三级置顶", text, re.I):
        return "hr"
    return "none" if negative else "unknown"


def hours(text):
    return {"H1": 24, "H2": 48, "H3": 72, "H5": 120, "hr": 120}.get(evidence(text), 0)


def rss_state(result, site, url):
    if not (CHD_TAG.search(str(site)) or any(chd_url(x) for x in
            (url, result.get("link"), result.get("enclosure")))):
        return None
    signals = [evidence(result[k], structured=True)
               for k in ("hr", "h_and_r", "hit_and_run", "is_hr") if k in result and result[k] is not None]
    for key in ("title", "subtitle", "description", "labels", "tags", "category"):
        value = result.get(key)
        if value:
            signals.extend(evidence(x) for x in (value if isinstance(value, (tuple, list, set)) else [value]))
    return combine(*signals) or "unknown"


def rss_hours(result, site, url):
    return LIMIT.get(group_policy(rss_state(result, site, url), result.get("title") or ""), 0)


def stored(value):
    if isinstance(value, dict):
        detail = value.get("detail")
        state = {"none": "verified", "H1": "H1", "H2": "H2", "H3": "H3", "H5": "H5"}.get(detail)
        state = state or ("retry" if value.get("tries") else "pending")
        return combine(state, value.get("signal"))
    if value == 120:
        return "legacy"
    if value == 72:
        return "H3"
    if not value:
        return None
    return value if isinstance(value, str) and value in LIMIT else "legacy"


def classify(item, records, confirmed_site=False):
    tags = item["tags"]
    note = item["comment"]
    saved = stored(records.get(item["id"].lower()))
    if not (confirmed_site or saved or CHD_TAG.search(" ".join(tags) + " " + note) or chd_url(item["tracker"])):
        return None
    state = combine(saved, evidence(note), evidence(item["name"]), *(evidence(tag) for tag in tags))
    # Apply only at evaluation time so a later H3/H5 tag always takes effect.
    return group_policy(state, item["name"])


def protection(item, downloader, records):
    seconds = item["actual_seed"]
    if seconds >= 120 * 3600:
        return ""
    state = classify(item, records)
    if state is None:
        try:
            trackers = downloader.get_trackers(item["id"])
            urls = [x for x in (trackers or []) if "://" in str(x)]
        except Exception:
            return "Tracker 查询异常"
        if not urls:
            return "Tracker 来源不明"
        if not any(chd_url(x) for x in urls):
            return ""
        state = classify(item, records, confirmed_site=True)
    limit = LIMIT[state]
    if seconds < limit * 3600:
        return f"CHD {LABEL[state]}，实际做种 {seconds / 3600:.1f} / {limit} 小时"
    return ""
