"""从 MoviePilot 搜索结果（Context 列表）里为某一集挑候选。纯函数，不依赖 MoviePilot。"""
from __future__ import annotations

import math
import re
from typing import Any, List, Optional


def episodes_of(ctx: Any) -> Optional[List[int]]:
    """种子包含的集数；None 表示整季包或认不出集数。"""
    meta = getattr(ctx, "meta_info", None)
    eps = list(getattr(meta, "episode_list", None) or [])
    if eps:
        return sorted(eps)
    b, e = getattr(meta, "begin_episode", None), getattr(meta, "end_episode", None)
    if b:
        return list(range(b, (e or b) + 1))
    title = getattr(getattr(ctx, "torrent_info", None), "title", "") or ""
    m = re.search(r"S\d{1,2}E(\d{1,4})(?:-?E(\d{1,4}))?", title, re.I)
    if m:
        a = int(m.group(1))
        return list(range(a, int(m.group(2) or a) + 1))
    return None


def season_of(ctx: Any) -> Optional[int]:
    return getattr(getattr(ctx, "meta_info", None), "begin_season", None)


# MoviePilot v3.3.1 起识别结果带 content_variant：加更、纯享、抢鲜、花絮、番外等衍生内容会标出来，正片为空。
# 综艺的纯享版、加更版和正片集号相同，不能当正片下。旧版 MoviePilot 没有这个字段，取不到就当正片。
# Uncut（未删减）也会被标成变体，但电视剧、电影的未删减版本身就是正片，保留。
_KEEP_VARIANTS = {"uncut"}


def is_variant(ctx: Any) -> bool:
    variant = getattr(getattr(ctx, "meta_info", None), "content_variant", None)
    return bool(variant) and str(variant).strip().lower() not in _KEEP_VARIANTS


def covers(ctx: Any, episode: int) -> bool:
    eps = episodes_of(ctx)
    return eps is None or episode in eps


# 做种数分档：同一画质下按档比较，档内再看是否免费，避免 50 和 60 做种这种差别压过免费
_SEED_TIERS = (100, 30, 10, 3)


def _seed_tier(seeders: int) -> int:
    for i, n in enumerate(_SEED_TIERS):
        if seeders >= n:
            return len(_SEED_TIERS) - i
    return 0


def episode_size(ctx: Any, episode: Optional[int], season_eps: Optional[int] = None) -> Optional[float]:
    """每集大约多大（字节）。电影 / 整季请求按整个种子算；整季包认不出集数又不知道总集数时返回 None。"""
    size = getattr(getattr(ctx, "torrent_info", None), "size", 0) or 0
    if not size:
        return None
    if episode is None:
        return float(size)
    eps = episodes_of(ctx)
    n = len(eps) if eps else season_eps
    return size / n if n else None


def _size_tier(size: Optional[float]) -> int:
    """大小翻一倍升一档（256MB 起算），差不多大的算同一档，再比做种和免费。"""
    base = 256 * 1024 ** 2
    if not size or size < base:
        return 0
    return min(10, int(math.log2(size / base)) + 1)


def pick(results: List[Any], season: Optional[int], episode: Optional[int],
         allow_pack: bool = True, min_seeders: int = 1, low_seeders: int = 3,
         limit: int = 3, season_eps: Optional[int] = None) -> List[Any]:
    """兼顾速度和画质的排序：

    1. 做种数少于 low_seeders 的排到最后（下不动）
    2. 画质：MoviePilot 规则组匹配等级 pri_order，越高越好
    3. 同画质下每集越大越好（按档，大小翻倍算一档）
    4. 做种多的优先（按档）
    5. 单集 > 多集包 > 整季包（包只勾选需要的集，差别不大，放最后）
    6. 做种数、MoviePilot 原始顺序兜底
    是否免费不参与排序。加更、纯享等衍生内容直接不要。
    """
    scored = []
    for idx, ctx in enumerate(results):
        if is_variant(ctx):
            continue
        torrent = getattr(ctx, "torrent_info", None)
        seeders = getattr(torrent, "seeders", 0) or 0
        if seeders < min_seeders:
            continue
        s = season_of(ctx)
        if season is not None and s is not None and s != season:
            continue
        kind = 0
        if episode is not None:
            eps = episodes_of(ctx)
            if eps is None:
                if not allow_pack:
                    continue
                kind = 2
            elif eps == [episode]:
                kind = 0
            elif episode in eps:
                kind = 1
            else:
                continue
        key = (seeders < low_seeders, -(getattr(torrent, "pri_order", 0) or 0),
               -_size_tier(episode_size(ctx, episode, season_eps)), -_seed_tier(seeders),
               kind, -seeders, idx)
        scored.append((key, ctx))
    scored.sort(key=lambda x: x[0])
    return [c for _, c in scored[:limit]]


_FILE_EP = [re.compile(r"S\d{1,2}E(\d{1,4})(?:-?E(\d{1,4}))?", re.I),
            re.compile(r"(?<![A-Za-z])EP?(\d{1,4})(?:-EP?(\d{1,4}))?(?![\dA-Za-z])", re.I),
            re.compile(r"第(\d{1,4})集")]


def file_episodes(name: str) -> List[int]:
    """从种子里的文件名认集数，认不出返回空列表。"""
    base = re.split(r"[\\/]", name or "")[-1]
    for p in _FILE_EP:
        m = p.search(base)
        if m:
            a = int(m.group(1))
            b = int(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else a
            return list(range(a, b + 1))
    return []


def files_to_enable(files: List[Any], episodes) -> List[Any]:
    """已在下载器里的种子：返回本次需要、但当前被设为不下载（priority 0）的文件 id。"""
    wanted = set(episodes)
    ids = []
    for f in files or []:
        get = f.get if isinstance(f, dict) else (lambda k, _f=f: getattr(_f, k, None))
        eps = file_episodes(get("name") or "")
        if eps and set(eps) <= wanted and not get("priority"):
            ids.append(get("id") if get("id") is not None else get("index"))
    return ids


# 标题末尾的发布组后缀（如 -XXWEB、@XXWEB），很多是站点自制组，会暴露来源站点
_GROUP_SUFFIX = re.compile(r"[-@]([A-Za-z0-9]+)$")
_NOT_GROUP = {"dl", "rip", "hd", "hdr", "sdr", "dv", "4k", "10bit", "x264", "x265", "h264", "h265", "hevc", "avc"}


def clean_title(title: str) -> str:
    """去掉资源标题末尾的发布组后缀，避免在群里暴露站点。"""
    title = (title or "").strip()
    m = _GROUP_SUFFIX.search(title)
    if m and m.group(1).lower() not in _NOT_GROUP:
        title = title[:m.start()].rstrip(" .-_")
    return title


def brief(ctx: Any) -> str:
    t = getattr(ctx, "torrent_info", None)
    size = getattr(t, "size", 0) or 0
    gb = f"{size / 1024 ** 3:.2f}G" if size else "?"
    eps = episodes_of(ctx)
    if eps is None:
        tag = "整季"
    elif len(eps) == 1:
        tag = f"E{eps[0]:02d}"
    else:
        tag = f"E{eps[0]:02d}-E{eps[-1]:02d}"
    dvf = getattr(t, "downloadvolumefactor", None)
    free = " 🆓" if dvf == 0 else (f" {int(dvf * 100)}%" if dvf is not None and dvf < 1 else "")
    return f"{tag} {gb} ⬆{getattr(t, 'seeders', 0) or 0}{free}\n{clean_title(getattr(t, 'title', ''))}"
