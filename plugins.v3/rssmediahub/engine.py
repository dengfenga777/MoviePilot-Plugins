"""Pure policy and validated Emby-family HTTP queries; no MoviePilot state or side effects."""
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
import re
from typing import Callable
from urllib.parse import urlparse


def episode_title(title: str) -> str:
    """只调整交给 MetaInfo 的文本，原始 RSS 标题仍用于过滤、查重和通知。"""
    if not re.search(r'S\d{1,3}\s*E\d{1,4}', title, re.I):
        # 憨憨等站点在方括号内重复数字剧名，MP 会把重复的数字当成集号。
        # 仅将独立的“第08集”字段补到唯一的季号后，避免把范围或总集数改成单集。
        seasons = list(re.finditer(r'(?i)(?<![a-z0-9])S\d{1,3}(?![a-z0-9])', title))
        episodes = re.findall(r'(?:^|[\[【|｜])\s*第\s*(\d{1,4})\s*[集话話]\s*(?=$|[\]】|｜])', title)
        if (len(seasons) == 1 and len(episodes) == 1 and int(episodes[0]) > 0
                and not re.search(_EPISODE, title, re.I)
                and not re.search(r'全\s*\d+\s*集|\d+\s*[-~～至–—]\s*\d+\s*集|合集|整季', title)
                and len(re.findall(r'第\s*\d+\s*[集话話]', title)) == 1):
            pos = seasons[0].end()
            return f"{title[:pos]}E{int(episodes[0]):02d}{title[pos:]}"
        return title
    return re.sub(
        r'对应\s*(?:单季|单季版|总集数|绝对集数)\s*[:：]?\s*E\d+(?:\s*[-~～至–—]\s*(?:E?\d+)?)?',
        ' ', title, flags=re.I)


class UncertainLibrary(RuntimeError):
    pass


class UnsafeSelection(RuntimeError):
    pass


@dataclass
class Library:
    # All versions of an episode must participate in comparisons.
    episodes: dict = field(default_factory=dict)
    servers: tuple = ()
    # 无法确定季集的条目数（已忽略，不阻止整部剧）
    unplaced: int = 0

    @classmethod
    def staging_index(cls, root):
        """每轮只读扫描一次，按 TMDB 编号索引已整理、尚未上传的剧集。"""
        index = {}
        if not root:
            return index
        base = Path(root)
        if not base.is_absolute() or base == base.parent:
            raise UncertainLibrary("待上传目录必须为绝对路径且不能是根目录")

        def children(folder):
            try:
                return list(folder.iterdir())
            except FileNotFoundError:
                return []  # 上传过程中空目录会被移除
            except OSError as err:
                raise UncertainLibrary(f"无法读取待上传目录 {folder}: {err}") from err

        video_extensions = VIDEO | {".m4v", ".webm", ".mpg", ".mpeg", ".flv", ".rmvb"}
        for category in ("tv", "am", "zy"):
            folder = base / category
            if folder.is_symlink():
                continue
            for entry in children(folder):
                if entry.is_symlink() or not entry.is_dir():
                    continue
                # 支持分类下直接存剧，也支持中间有一层地区目录。
                shows = [entry] if re.search(r"\{tmdb-\d+\}", entry.name, re.I) else children(entry)
                for show in shows:
                    match = re.search(r"\{tmdb-(\d+)\}", show.name, re.I)
                    if not match or show.is_symlink() or not show.is_dir():
                        continue
                    for item in children(show):
                        if item.is_symlink():
                            continue
                        season_dir = re.fullmatch(r"Season[ ._-]*(\d+)", item.name, re.I)
                        default = int(season_dir[1]) if season_dir else None
                        for video in children(item) if season_dir and item.is_dir() else [item]:
                            if video.suffix.lower() not in video_extensions:
                                continue
                            if video.is_symlink() or not video.is_file() or is_variant_file(video.name):
                                continue
                            try:
                                if not video.stat().st_size:
                                    continue
                                season, episodes = file_scope(video.name, default)
                            except (FileNotFoundError, UnsafeSelection):
                                continue
                            if not season or (default is not None and season != default):
                                continue
                            for episode in episodes:
                                staged = index.setdefault(match[1], cls())
                                staged.episodes.setdefault((season, episode), []).append({"Path": video.name})
        return index

    def with_staging(self, staged):
        """合并仅供画质决策，不改变媒体库快照或下载任务的入库状态。"""
        if not staged:
            return self
        episodes = self.episodes.copy()
        for key, versions in staged.episodes.items():
            episodes[key] = episodes.get(key, []) + versions
        return Library(episodes, self.servers, self.unplaced)

    def coverage(self):
        result = {}
        for season, episode in self.episodes:
            result.setdefault(str(season), []).append(episode)
        return {s: sorted(set(e)) for s, e in result.items()}


class EmbyLibrary:
    """Treat only validated 2xx JSON responses as successful lookups.

    Search by provider ID, validate every hit and union duplicate Series IDs.
    A title fallback catches items without provider IDs, which are uncertain.
    """
    def __init__(self, request: Callable, page_size=200):
        self.request = request
        self.page_size = page_size

    @staticmethod
    def _describe(endpoint):
        """Endpoint kind for diagnostics; never includes host, token or query values."""
        return '剧集列表' if endpoint.endswith('/Episodes') else '剧集搜索'

    def all_items(self, endpoint, params):
        """One unpaged request, for per-series episode lists.

        With multiple versions per episode, TotalRecordCount may count episodes while Items lists
        every version, so paging by StartIndex against that count can stop early and silently drop
        versions. A single request avoids paging entirely. It is still uncertain if fewer items
        than reported come back (whatever the server counts, it must have returned at least that many).
        """
        kind = self._describe(endpoint)
        payload = self.request(endpoint, dict(params))
        if not isinstance(payload, dict) or not isinstance(payload.get('Items'), list):
            raise UncertainLibrary(f'媒体库{kind}响应缺少 Items 列表')
        total = payload.get('TotalRecordCount')
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise UncertainLibrary(f'媒体库{kind}响应缺少有效 TotalRecordCount')
        items = payload['Items']
        if any(not isinstance(item, dict) or not re.fullmatch(r'[A-Za-z0-9-]+', str(item.get('Id') or '')) for item in items):
            raise UncertainLibrary(f'媒体库{kind}返回无效条目')
        if len(items) < total:
            raise UncertainLibrary(f'媒体库{kind}返回不完整（取得 {len(items)} / 报告 {total}）')
        if len(items) > 20000:
            raise UncertainLibrary(f'媒体库{kind}超过保护上限')
        return items

    def items(self, endpoint, params):
        """Read every page and only fail when results may be *missing*.

        Emby/Jellyfin sometimes return more items than TotalRecordCount claims (estimated counts
        for searches, versions counted per episode) or ignore Limit and return everything at once.
        Extra items can only make an episode look present, never absent, so they are accepted.
        Fewer collected items than reported, a count change mid-way, or a server that ignores
        StartIndex (no new IDs on the next page) still mean the lookup is uncertain.
        """
        kind = self._describe(endpoint)
        all_items, seen = [], set()
        start = 0
        expected_total = None
        while True:
            payload = self.request(endpoint, {**params, 'StartIndex': start, 'Limit': self.page_size})
            if not isinstance(payload, dict) or not isinstance(payload.get('Items'), list):
                raise UncertainLibrary(f'媒体库{kind}响应缺少 Items 列表')
            total = payload.get('TotalRecordCount')
            if isinstance(total, bool) or not isinstance(total, int) or total < 0:
                raise UncertainLibrary(f'媒体库{kind}响应缺少有效 TotalRecordCount')
            if expected_total is not None and expected_total != total:
                raise UncertainLibrary(f'分页期间媒体库{kind}数量变化（{expected_total}→{total}）')
            expected_total = total
            items = payload['Items']
            if any(not isinstance(item, dict) or not re.fullmatch(r'[A-Za-z0-9-]+', str(item.get('Id') or '')) for item in items):
                raise UncertainLibrary(f'媒体库{kind}返回无效条目')
            # De-duplicate only against earlier pages (a server ignoring StartIndex repeats them).
            fresh = [item for item in items if str(item['Id']) not in seen]
            seen.update(str(item['Id']) for item in items)
            all_items.extend(fresh)
            start += len(items)
            # A short page ends the listing; a page with no new IDs means paging is ignored.
            if len(items) < self.page_size or not fresh:
                break
            if start > 20000:
                raise UncertainLibrary(f'媒体库{kind}超过分页保护上限')
        if len(all_items) < expected_total:
            raise UncertainLibrary(f'媒体库{kind}返回不完整（取得 {len(all_items)} / 报告 {expected_total}）')
        return all_items

    @staticmethod
    def identity(item, source):
        ids = item.get('ProviderIds')
        if not isinstance(ids, dict):
            return None
        aliases = {'tmdb': 'tmdb', 'imdb': 'imdb', 'tvdb': 'tvdb', 'douban': 'douban',
                   'bangumi': 'bangumi', 'anilist': 'anilist'}
        key = aliases.get(source.lower())
        if not key:
            raise UncertainLibrary('不支持的媒体来源')
        return next((str(value).strip() for name, value in ids.items()
                     if name.lower() == key and value is not None), None)

    def query(self, source, media_id, title, year):
        source = {'themoviedb': 'tmdb', 'thetvdb': 'tvdb'}.get(str(source).lower(), str(source).lower())
        common = {'IncludeItemTypes': 'Series', 'Recursive': 'true',
                  'Fields': 'ProviderIds,ProductionYear,Path', 'IsVirtual': 'false'}
        hits = self.items('Items', {**common, 'AnyProviderIdEquals': f'{source}.{media_id}'})
        matched = {}
        for hit in hits:
            if self.identity(hit, source) != str(media_id):
                raise UncertainLibrary('媒体库未正确执行媒体ID筛选')
            matched[str(hit['Id'])] = hit
        # Do not silently conclude absence when name-matching entries lack identity.
        named = self.items('Items', {**common, 'SearchTerm': title})
        for hit in named:
            if self.identity(hit, source) == str(media_id):
                matched[str(hit['Id'])] = hit
            elif (hit.get('Name') == title and (not year or str(hit.get('ProductionYear')) == str(year))
                  and self.identity(hit, source) is None):
                raise UncertainLibrary('同名同年份剧集缺少媒体ID，不能确认缺集')
        library = Library()
        for item_id in matched:
            episodes = self.all_items(f'Shows/{item_id}/Episodes', {
                'IsMissing': 'false', 'IsVirtual': 'false',
                'Fields': 'MediaSources,MediaStreams,Path,ProviderIds',
            })
            for item in episodes:
                if item.get('IsMissing') or item.get('IsVirtualItem'):
                    continue
                placed = episode_numbers(item)
                if placed is None:
                    # 一个条目认不出来只忽略它本身，不让整部剧的新集都下不了
                    library.unplaced += 1
                    continue
                season, numbers = placed
                for ep in numbers:
                    library.episodes.setdefault((season, ep), []).append(item)
        if library.unplaced and not library.episodes:
            # 全部认不出来更可能是媒体服务器返回异常，不能当成“一集都没有”去整季重下
            raise UncertainLibrary('媒体库剧集缺少可信季集编号')
        return library


def _valid_int(value, minimum):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def episode_numbers(item):
    """媒体库条目的 (季, 集号列表)。

    特别篇/先导集（第 0 集）返回空列表：不参与集数覆盖，也不算异常。
    元数据缺编号时退回文件名里的明确 SxxEyy；仍不明确返回 None。
    """
    season, episode = item.get('ParentIndexNumber'), item.get('IndexNumber')
    end = item.get('IndexNumberEnd', episode)
    if _valid_int(season, 0) and episode == 0 and end in (0, None) and not isinstance(episode, bool):
        return season, []
    if _valid_int(season, 0) and _valid_int(episode, 1) and _valid_int(end, 1) and episode <= end <= episode + 100:
        return season, list(range(episode, end + 1))
    path = str(item.get('Path') or '')
    if is_special(path):
        return None
    try:
        file_season, numbers = file_scope(path, None) if path else (None, set())
    except UnsafeSelection:
        return None
    if not _valid_int(file_season, 0) or not numbers:
        return None
    return file_season, sorted(numbers)


def is_special(name):
    """明确标为第 0 集（SxxE00）的特别篇/先导集。"""
    return re.search(r'(?i)\bS\d{1,3}E0+(?!\d)', str(name or '')) is not None


# 综艺的纯享/加更/先导等衍生版和正片共用集号（如“S04E03 Pure”），整理后会顶替正片的位置
_VARIANT = re.compile(r'(?:^|[ ._\[\]【】|/-])(?:纯享版?|加更版?|先导片?|彩蛋|花絮|幕后花絮)(?=[ ._\[\]【】|/-]|$)'
                      r'|(?i:\bS\d{1,3}E\d{1,4}[ ._-]+(?:Pure|Plus|Prologue|Extras?|Bonus|Behind|BTS|Preview)\b)')


def is_variant(name):
    """衍生版（纯享/加更/先导/花絮等）：与正片同集号，但不是正片。"""
    return _VARIANT.search(str(name or '')) is not None


# MoviePilot v3.3.1 起自带内容变体识别（加更、纯享、抢鲜、番外、特辑等，可在设置里补充识别词），由插件启动时注入。
# Uncut（未删减）也算变体，但剧集的未删减版就是正片，保留。
KEEP_VARIANTS = {'uncut'}
_host_variant = None


def set_host_variant(matcher):
    """注入宿主的内容变体识别：传入 name -> 标签（正片为空）的函数；None 表示只用本插件规则。"""
    global _host_variant
    _host_variant = matcher


def is_host_variant(label):
    return bool(label) and str(label).strip().lower() not in KEEP_VARIANTS


def is_variant_file(name):
    """种子里的文件是否衍生版。宿主识别只看文件名本身，目录名（如“全40集+番外”）不算。"""
    if is_variant(name):
        return True
    if _host_variant is None:
        return False
    try:
        return is_host_variant(_host_variant(PurePosixPath(str(name or '').replace('\\', '/')).name))
    except Exception:
        return False


# 站点在发布名后的方括号或副标题里写中文名，如“-CHDWEB[韩剧：代考风暴 第一季 第1-2集 /代考生(港)/대리수능 | ...]”。
# 英文名拼错或 TMDB 无英文名时，用它再识别一次。
_CN_PREFIX = re.compile(r'^[^：:\s\[\]/|]{1,6}[：:]\s*')
_CN_CUT = re.compile(r'[\s/|｜\[\]【】(（]|第[一二三四五六七八九十百\d]+[季集]|全\d+集')


def chinese_names(*texts, limit=3):
    """从发布名后的方括号和副标题中取中文剧名候选（含 / 分隔的别名）。"""
    names = []
    for text in texts:
        text = str(text or '')
        # 开头的方括号是站点分类（如 [TV Series/剧集(合集）]），不是剧名
        parts = re.findall(r'(?<=.)\[([^\[\]]+)', text) or [text]
        for part in parts:
            head = re.split(r'[|｜]', part, maxsplit=1)[0]
            for segment in head.split('/'):
                name = _CN_CUT.split(_CN_PREFIX.sub('', segment.strip()), 1)[0].strip(' ：:-')
                if (len(name) >= 2 and re.search(r'[\u4e00-\u9fff]', name)
                        and '字幕' not in name and name not in names):
                    names.append(name)
                if len(names) >= limit:
                    return names
    return names


@dataclass
class Plan:
    selected: set = field(default_factory=set)
    missing: set = field(default_factory=set)
    upgrades: set = field(default_factory=set)
    reasons: dict = field(default_factory=dict)


# Chase-mode targets: (minimum resolution, HDR/Dolby Vision required)
TARGETS = {'2160p': (2160, False), '2160p_hdr': (2160, True), '1080p': (1080, False)}


def meets_target(q, target):
    """True/False when known; None when the needed facts are unknown."""
    if q is None:
        return None
    resolution, need_hdr = target
    if q[0] < resolution:
        return False
    if need_hdr:
        if q[1] < 0:
            return None
        return q[1] == 1
    return True


def decide(requested, season, library, candidate_quality, quality_of, mode='missing', upgrade_axes=(0,),
           target=None):
    plan = Plan()
    for ep in sorted(set(requested)):
        versions = library.episodes.get((season, ep), [])
        if not versions:
            plan.selected.add(ep)
            plan.missing.add(ep)
            plan.reasons[str(ep)] = '缺集'
            continue
        if mode == 'chase':
            # Speed first, quality second: an existing episode is only replaced once, straight to
            # the target tier. Intermediate tiers are never downloaded.
            if target is None:
                raise ValueError('追更优先模式缺少目标画质')
            reached = [meets_target(quality_of(item), target) for item in versions]
            if any(value is True for value in reached):
                plan.reasons[str(ep)] = '已达到目标画质'
                continue
            if any(value is None for value in reached):
                plan.reasons[str(ep)] = '已有版本画质未知，保留已有版本'
                continue
            if meets_target(candidate_quality, target) is not True:
                plan.reasons[str(ep)] = '候选未达到目标画质，等待更高画质'
                continue
            plan.selected.add(ep)
            plan.upgrades.add(ep)
            plan.reasons[str(ep)] = '升级到目标画质'
            continue
        if mode != 'upgrade':
            plan.reasons[str(ep)] = '媒体库已有'
            continue
        qualities = [quality_of(item) for item in versions]
        # Any unknown version prevents upgrade. No guessed comparison from download history.
        if candidate_quality is None or any(q is None for q in qualities) or any(
                q[axis] < 0 or (axis == 2 and q[axis] == 0)
                for q in [candidate_quality] + [q for q in qualities if q is not None]
                for axis in upgrade_axes):
            plan.reasons[str(ep)] = '实际画质未知，保留已有版本'
            continue
        def project(q):
            return tuple(q[axis] for axis in upgrade_axes)
        # Component-wise dominance prevents a resolution increase from losing HDR, etc.
        current = [project(q) for q in qualities]
        candidate = project(candidate_quality)
        if all(all(a >= b for a, b in zip(candidate, old)) for old in current) and any(
                all(a >= b for a, b in zip(candidate, old)) and candidate != old for old in current
        ) and candidate not in current:
            plan.selected.add(ep)
            plan.upgrades.add(ep)
            plan.reasons[str(ep)] = '实际版本升级'
        else:
            plan.reasons[str(ep)] = '同档或降级，保留已有版本'
    return plan


def _title_quality(title):
    """Single source of truth for resolution/HDR/source parsed from a release name."""
    title = title or ''
    resolution = next((value for pattern, value in [(r'\b(?:2160[pi]|4k|uhd)\b', 2160),
                        (r'\b1080[pi]\b', 1080), (r'\b720[pi]\b', 720)]
                       if re.search(pattern, title, re.I)), 0)
    hdr = int(bool(re.search(r'\b(?:hdr\w*|dv|dovi)\b|dolby[ ._-]?vision', title, re.I)))
    source = 4 if re.search(r'\bremux\b', title, re.I) else (3 if re.search(r'blu[ ._-]?ray|\bb[dr]rip\b', title, re.I)
             else 2 if re.search(r'web[ ._-]?dl', title, re.I) else 1 if re.search(r'web[ ._-]?rip|\bhdtv\b', title, re.I) else 0)
    return resolution, hdr, source


def rank(title, priority=0):
    """Cross-RSS ordering key: MP rule priority first, then the same quality facts used for upgrades.

    Size is deliberately excluded; callers may use it only as a final tie-breaker.
    """
    resolution, hdr, source = _title_quality(title)
    name = title or ''
    fps = int(bool(re.search(r'(?i)\b(?:60|50|120)\s*fps\b', name)))
    hevc = int(bool(re.search(r'(?i)(?:[hx][ ._-]?265|hevc)', name)))
    try:
        priority = int(priority or 0)
    except (TypeError, ValueError):
        priority = 0
    return priority, resolution, source, hdr, fps, hevc


def _hosts(*urls):
    names = set()
    for url in urls:
        try:
            host = urlparse(str(url or '')).hostname
        except ValueError:
            host = None
        if host:
            names.add(host.lower())
    return names


def site_score(urls, priorities, feed_index):
    """Higher is better.

    With a configured list (one domain keyword per line, top = highest), the first keyword found
    in the RSS address, details link or download link decides; unlisted sites rank lowest.
    Without a list, the order of RSS addresses is the priority (first line = highest).
    Returns (score, label) where label names the matched site for logs and history.
    """
    names = _hosts(*urls)
    keys = [str(key).strip().lower() for key in (priorities or []) if str(key).strip()]
    if keys:
        for index, key in enumerate(keys):
            if any(key in host for host in names):
                return len(keys) - index, key
        return 0, next(iter(sorted(names)), '')
    first = _hosts(urls[0]) if urls else set()
    return -int(feed_index), next(iter(sorted(first or names)), '')


def quality(title, item=None):
    """Resolution/HDR/source from stream facts and filename. Unknown is never low quality."""
    title = title or ''
    resolution, hdr, source = _title_quality(title)
    if item is not None:
        streams = list(item.get('MediaStreams') or [])
        for media_source in item.get('MediaSources') or []:
            streams.extend(media_source.get('MediaStreams') or [])
        video = [s for s in streams if s.get('Type') == 'Video']
        heights = [s.get('Height', 0) or 0 for s in video]
        if heights:
            height = max(heights)
            width = max((s.get('Width', 0) or 0 for s in video), default=0)
            resolution = 2160 if height > 1080 or width > 1920 else 1080 if height > 720 or width > 1280 else 720 if height > 480 else 480
        hdr_known = bool(hdr) or bool(re.search(r'\bsdr\b', title, re.I))
        for stream in video:
            hdr_known |= bool(stream.get('VideoRangeType') or stream.get('VideoRange') or stream.get('DoviProfile'))
            hdr |= int(any(token in str(stream.get('VideoRangeType') or stream.get('VideoRange') or '').lower()
                           for token in ('hdr', 'dolby', 'dovi')) or bool(stream.get('DoviProfile')))
        if not hdr_known:
            hdr = -1
    return (resolution, hdr, source) if resolution else None


VIDEO = {'.mkv', '.mp4', '.avi', '.ts', '.m2ts', '.mov', '.wmv'}
SUBTITLES = {'.srt', '.ass', '.ssa', '.vtt', '.sup'}


# "E05", "EP05", "EP.05", "S01EP05". The separator is only allowed after "EP" so that tokens
# such as "E-AC3" or "HE 10" are never read as episodes.
_EPISODE = r'(?:\b|(?<=\d))(?:EP[ ._]?|E)(\d{1,4})(?!\d)'
_EPISODE_RANGE = r'(?:\b|(?<=\d))(?:EP[ ._]?|E)(\d{1,4})[ ._]*-[ ._]*(?:EP[ ._]?|E)?(\d{1,4})(?!\d)'
# Fansub style, only consulted when nothing explicit matched: "Show - 05 [1080p]", "[Group][Show][05][1080p]".
_ANIME_DASH = r'(?:^|\s)-\s?(\d{1,3})(?:v\d)?(?=\s|\[|\(|\.|$)'
_ANIME_BRACKET = r'\[(\d{1,3})(?:v\d)?(?:\s?(?:END|FIN|完))?\]'
_NOT_EPISODE = {480, 576, 720}


def _episodes_in(text):
    """Explicit episode numbers in one path component (file stem or directory name)."""
    episodes = {int(v) for v in re.findall(r'(?i)' + _EPISODE, text)}
    for begin, end in re.findall(r'(?i)' + _EPISODE_RANGE, text):
        begin, end = int(begin), int(end)
        if end < begin or end - begin > 100:
            raise UnsafeSelection('文件集数范围异常')
        episodes.update(range(begin, end + 1))
    if not episodes:
        episodes = {int(v) for v in re.findall(r'第\s*(\d{1,4})\s*[集话話]', text)}
    if not episodes:
        anime = {int(v) for v in re.findall(_ANIME_DASH, text)} or {
            int(v) for v in re.findall(r'(?i)' + _ANIME_BRACKET, text)}
        anime -= _NOT_EPISODE
        # Several bare numbers in one name are ambiguous (e.g. "[01][1080][02]"); refuse to guess.
        if len(anime) == 1:
            episodes = anime
    return episodes


def file_scope(name, default_season):
    """Only explicit filename episodes count; pack/directory ranges never supply coverage."""
    path = PurePosixPath(name.replace('\\', '/'))
    filename = path.name
    seasons = {int(value) for match in re.findall(r'(?i)\bS(\d{1,3})(?=E|\b)|season[ ._-]*(\d{1,3})', str(path)) for value in match if value}
    if len(seasons) > 1:
        raise UnsafeSelection('文件包含冲突季号')
    season = next(iter(seasons), default_season)
    stem = filename[:-len(path.suffix)] if path.suffix else filename
    episode_numbers = _episodes_in(stem)
    if 0 in episode_numbers:
        raise UnsafeSelection('不支持第0集编号')
    return season, episode_numbers


def subtitle_scope(name, default_season):
    """Subtitles inside a per-episode folder ("Subs/Show.S01E05/2_English.srt") take that folder's episode.

    Only a single explicit episode qualifies; a range folder never supplies coverage.
    """
    season, episodes = file_scope(name, default_season)
    if episodes:
        return season, episodes
    for parent in reversed(PurePosixPath(name.replace('\\', '/')).parent.parts):
        found = _episodes_in(parent)
        if found:
            return season, (found if len(found) == 1 and 0 not in found else set())
    return season, set()


PACK_BYTES = 300 * 1024**3
PACK_EPISODES = 100


def pack_guard(size, pack_count, selected_count):
    """Size applies to a whole pack. Count only the episodes being submitted."""
    if selected_count >= PACK_EPISODES:
        return f"超大合集保护：一次选中 {selected_count} 集，达到 {PACK_EPISODES} 集"
    try:
        size = int(size or 0)
    except (ValueError, TypeError, OverflowError):
        size = 0  # The actual torrent size is checked again before submission.
    if pack_count > 1 and size >= PACK_BYTES:
        return f"超大合集保护：整包 {size / 1024**3:.2f} GiB，达到 300 GiB"
    return ""


def torrent_guard(torrent, requested=(), selected=None):
    """Unknown-scope fallback downloads all videos, including unnumbered ones."""
    videos = [f for f in torrent.files if PurePosixPath(f.name).suffix.lower() in VIDEO]
    count = max(len(videos), len(requested))
    if selected is None:
        # Direct download: count multiple episodes in a single file as well.
        total = 0
        for f in videos:
            try:
                numbers = _episodes_in(PurePosixPath(f.name).stem)
            except UnsafeSelection:
                return "超大合集保护：无法安全确认整包集数"
            total += max(1, len(numbers))
        count = max(count, total)
        if not videos and len(torrent.files) > 1:
            count = max(count, len(torrent.files))
    return pack_guard(torrent.total_size, count, count if selected is None else len(selected))


def select_files(files, season, selected):
    if not selected or not files:
        raise UnsafeSelection('选集清单或文件列表为空')
    enabled, disabled, covered = [], [], set()
    seen = set()
    for file in files:
        file_id, name = file.get('id'), file.get('name')
        if isinstance(file_id, bool) or not isinstance(file_id, int) or file_id < 0 or file_id in seen or not isinstance(name, str):
            raise UnsafeSelection('文件ID或文件名异常')
        seen.add(file_id)
        path = PurePosixPath(name.replace('\\', '/'))
        if path.is_absolute() or '..' in path.parts:
            raise UnsafeSelection('文件路径异常')
        suffix = path.suffix.lower()
        if suffix not in VIDEO | SUBTITLES or is_special(name) or is_variant_file(name) or re.search(r'(?i)(?:^|[/ ._-])(?:sample|trailer)(?:[/ ._-]|$)', name):
            disabled.append(file_id)
            continue
        file_season, episodes = (file_scope if suffix in VIDEO else subtitle_scope)(name, season)
        if suffix in VIDEO and not episodes:
            raise UnsafeSelection('视频文件无法识别明确集数')
        relevant = file_season == season and bool(episodes & selected)
        if relevant and not episodes.issubset(selected):
            raise UnsafeSelection('同一文件混有已有集数与缺集，无法拆分')
        if relevant:
            enabled.append(file_id)
            if suffix in VIDEO:
                covered.update(episodes)
        else:
            disabled.append(file_id)
    if covered != selected:
        raise UnsafeSelection('种子文件不能完整覆盖指定集数')
    return enabled, disabled


def verified_episodes(torrent, season, requested, selected):
    """预检原选集。只允许同季、唯一正片、明确 SxxExx 的单集纠偏，绝不扩选整包。"""
    files = [{'id': i, 'name': f.name} for i, f in enumerate(torrent.files)]
    try:
        select_files(files, season, selected)
        return requested
    except UnsafeSelection:
        videos = [PurePosixPath(f['name']) for f in files if PurePosixPath(f['name']).suffix.lower() in VIDEO]
        if len(requested) != 1 or len(videos) != 1:
            raise
        stem = videos[0].stem
        matches = re.findall(r'(?i)(?<![a-z0-9])S(\d{1,3})E(\d{1,4})(?!\d)', stem)
        if len(matches) != 1:
            raise
        actual_season, actual_episode = map(int, matches[0])
        if actual_season != season or actual_episode in requested or actual_episode <= 0:
            raise
        # 同一视频含多集、花絮或季号冲突等情况仍须拒绝。
        select_files(files, season, {actual_episode})
        return [actual_episode]
