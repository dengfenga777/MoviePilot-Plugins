"""MoviePilot native form and page components. Never render feed data as HTML."""
from datetime import datetime
import re
import shutil
from urllib.parse import urlsplit
from . import hr

BORDER = "1px solid rgba(var(--v-theme-on-surface),.13)"
BOX = f"border:{BORDER};border-radius:14px;min-width:0;overflow:hidden;"
GRID = "display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(100%,245px),1fr));"
ROW = "display:flex;align-items:center;justify-content:space-between;gap:10px;min-width:0;"
SMALL = "font-size:12px;line-height:1.55;opacity:.76;overflow-wrap:anywhere;"
BOLD = "font-size:15px;font-weight:650;line-height:1.45;overflow-wrap:anywhere;"
ACCENTS = {"movie": "#41b6ab", "series": "#8396f7", "cleanup": "#e6a04b"}
TITLES = {"movie": "电影", "series": "剧集", "cleanup": "清理"}
ICONS = {"movie": "mdi-movie-outline", "series": "mdi-television-play", "cleanup": "mdi-harddisk"}
RULES = {
    "movie": "UBits 仅下载近三个自然年的电影。所有站点过滤印度出品及合拍作品。",
    "series": "UBits 单集照常追更。超过 50 GiB 或大小不明的多集包和无集号资源会跳过。所有站点过滤印度出品及合拍作品。",
    "cleanup": "明确无 HR 按普通规则清理。H3 保护 72 小时，H5 和未识别保护 120 小时。免费不代表无 HR。",
}


def node(tag, children=(), **props):
    obj = {"component": tag, "props": props}
    if isinstance(children, str):
        obj["text"] = children
    elif children:
        obj["content"] = list(children)
    return obj


def box(style, *children):
    return node("div", children, style=style)


def label(value, style=SMALL):
    return node("div", str(value), style=style)


def pill(text, rgb="42,167,151"):
    return node("span", text, style=f"font-size:12px;font-weight:600;background:rgba({rgb},.16);"
                "border-radius:20px;padding:4px 10px;white-space:nowrap;flex-shrink:0;")


def fold(title, note, children, opened=False):
    head = node("summary", [node("span", title, style=BOLD),
                           node("span", note, style=SMALL+"margin-inline-start:10px;")],
                style="padding:14px 16px;cursor:pointer;overflow-wrap:anywhere;")
    return node("details", [head, *children], style=BOX+"margin-top:12px;", **({"open": True} if opened else {}))


def fields(nodes):
    for item in nodes:
        if item.get("props", {}).get("model"):
            yield item
        yield from fields(item.get("content", []))


LABELS = dict(enabled="启用", onlyonce="保存后运行一次", address="订阅地址 · 每行一个",
              filter="应用 MP 订阅规则", proxy="使用代理", include="包含关键词或正则",
              exclude="排除关键词或正则", clear="下次检查时清空本模块历史", size_range="种子大小范围（GiB）",
              smart_quality="跨源优选", library_servers="查重媒体服务器", mode="下载策略",
              max_downloads="每集下载次数上限", target_quality="追更目标画质", site_priority="站点优先级",
              upgrade_policy="逐档升级条件", query_retries="查询重试（次）", absence_minutes="缺集复核（分钟）",
              pending_hours="重复保护（小时）", trigger_free_gb="开始清理（剩余 GiB）",
              target_free_gb="停止清理（剩余 GiB）", min_seed_hours="最短做种（小时）",
              check_path="磁盘检测目录", protect_unorganized="保护未整理任务", dry_run="试运行 · 只记录",
              exclude_tags="保护标签（逗号分隔）")


def form(parts):
    tabs, panes, defaults = [], [], {"hub_section": "hub-movie"}
    for key, (_, part) in parts.items():
        nodes, values = part.get_form()
        defaults.update({key+"_"+k: v for k, v in values.items()})
        controls = {}
        for field in fields(nodes):
            props = field["props"]
            name = props["model"]
            props.update(model=key+"_"+name, density="comfortable", hideDetails="auto")
            if name in LABELS:
                props["label"] = LABELS[name]
            if field["component"] == "VSwitch":
                props.update(color="error" if name == "clear" else "primary", inset=True)
            if name == "mode":
                props["items"][0]["title"] = "追更优先"
            if name == "site_priority":
                props["hint"] = "每行一个域名关键词。画质与体积相同时按从上到下排序。"
            if name == "library_servers":
                props["placeholder"] = "逗号分隔，留空使用全部启用服务"
            if name == "check_path":
                props["placeholder"] = "留空使用种子保存目录"
            controls[name] = field

        def group(title, names, hint="", collapsed=False):
            body = [box(GRID, *(controls.pop(k) for k in names.split()))]
            if hint:
                body.append(label(hint, SMALL+"margin-top:10px;"))
            if collapsed:
                return fold(title, "", [box("padding:0 16px 16px;", *body)])
            return box(BOX+"padding:16px;margin-top:12px;",
                       label(title, BOLD+"margin-bottom:12px;"), *body)

        tabs.append(node("VTab", [node("VIcon", icon=ICONS[key], size=19, start=True),
                                  node("span", TITLES[key])], value="hub-"+key))
        body = [box(f"border-left:4px solid {ACCENTS[key]};padding:10px 14px;margin-top:12px;"
                    "background:rgba(var(--v-theme-on-surface),.04);border-radius:8px;", label(RULES[key]))]
        if key == "cleanup":
            body += [group("清理计划", "enabled dry_run cron downloaders"),
                     group("磁盘余量", "trigger_free_gb target_free_gb check_path max_delete",
                           "剩余空间低于开始值时触发，达到停止值后结束。停止值应不低于开始值。"),
                     group("保种条件", "min_seed_hours exclude_tags protect_unorganized notify"),
                     group("手动执行", "onlyonce", "关闭试运行后会删除 qB 任务和本地文件。", True)]
        else:
            body.append(group("订阅计划", "enabled onlyonce cron action"))
            if key == "series":
                body.append(group("画质与追更", "mode smart_quality target_quality max_downloads",
                                  "追更优先时先下载新集，再按目标画质升级。次数含首次下载，可选 1–5 次。"))
            body += [fold("订阅地址", "展开编辑", [box("padding:0 16px 16px;", controls.pop("address"))]),
                     group("筛选与保存", "filter proxy include exclude size_range save_path",
                           "大小留空不限，范围示例 1-20。保存目录留空时沿用下载器设置。", True)]
            if key == "series":
                body += [group("站点与升级", "upgrade_policy site_priority", collapsed=True),
                         group("媒体库与查重", "library_servers query_retries absence_minutes pending_hours",
                               "查询重试 1–5 次，复核间隔 1–120 分钟，重复保护 1–72 小时。", True)]
            defaults[key+"_display_limit"] = 30
            controls["display_limit"] = node("VSelect", model=key+"_display_limit", label="详情页展示条数",
                items=[{"title": "最近 30 条", "value": 30}, {"title": "最近 100 条", "value": 100},
                       {"title": "全部记录", "value": 1000}], hideDetails=True)
            body.append(group("历史维护", "display_limit clear", "清空后已处理的条目可能再次参与筛选。", True))
        if controls:
            body.append(group("其他设置", " ".join(controls)))
        panes.append(node("VWindowItem", body, value="hub-"+key, style="padding:0 2px 8px;"))
    return [node("VForm", [node("VTabs", tabs, model="hub_section", grow=True, color="primary"),
                           node("VWindow", panes, model="hub_section", touch=False)])], defaults


def meter(percent, color):
    return box("height:6px;border-radius:6px;overflow:hidden;background:rgba(128,142,155,.22);",
               box(f"height:100%;background:{color};width:{max(0,min(100,percent)):.1f}%;"))


def clean(value):
    return re.sub(r"https?://\S+|(?:passkey|token|api_?key)=\S+", "〔链接已隐藏〕",
                  str(value or ""), flags=re.I)[:220]


def schedule(part):
    if not part.get_state():
        return "未启用"
    cron = part._cron or "*/30 * * * *"
    match = re.fullmatch(r"\*/(\d+) \* \* \* \*", cron)
    return f"每 {match[1]} 分钟" if match else cron


def overview(parts, history, now):
    metrics = []
    for key, (_, part) in parts.items():
        rows = history[key]
        count = sum(str(r.get("time")).startswith(now.date().isoformat()) for r in rows)
        name = TITLES[key] + ("执行" if key == "cleanup" else "记录")
        metrics.append(box("min-width:0;", label(name, SMALL+"color:#d8e3ef;"),
                           label(str(count), f"font-size:27px;font-weight:700;line-height:1.35;color:{ACCENTS[key]};"),
                           label(schedule(part), SMALL+"color:#f2f6fc;")))
    return box("background:linear-gradient(115deg,#132335,#223854);border-radius:16px;padding:18px 20px;color:#fff;",
               box(ROW, label("今日概览", BOLD+"color:white;"), label(now.strftime("%m 月 %d 日   %H:%M"))),
               box("display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:14px;", *metrics))


def release_group(title):
    """Use the release suffix only for display, never as a tracker signal."""
    name = re.sub(r"\.(?:mkv|mp4|ts|m2ts|avi|iso)$", "", str(title).strip(), flags=re.I)
    match = re.search(r"-([A-Za-z][A-Za-z0-9_]{1,23})(?:\s*\[[^\]]*\])*\s*$", name)
    if not match or match[1].upper() in {"DL", "RIP", "HD", "MA", "DTS", "HDR", "AAC", "HEVC"}:
        return "未识别"
    group = match[1]
    return "HHWEB（憨憨）" if group.upper() == "HHWEB" else group


def tracker_site(url):
    """Display the active tracker host without credentials, paths or queries."""
    try:
        host = (urlsplit(str(url)).hostname or "").lower().rstrip(".")
    except ValueError:
        return "未识别"
    if not re.fullmatch(r"[a-z0-9.-]+", host):
        return "未获取"
    if hr.chd_url(url):
        return f"彩虹岛（CHD） · {host}"
    if host == "hhanclub.net" or host.endswith(".hhanclub.net"):
        return f"憨憨 · {host}"
    return host


def inspection(part, records):
    """One read per configured downloader. Never fetch individual tracker URLs on a page view."""
    entries, path, problem = [], part._check_path, ""
    if not part._downloaders:
        return path, [], "尚未选择下载器"
    try:
        services = part.service_infos
        if not services:
            return path, [], "下载器未连接"
        for name, service in services.items():
            tasks, error = service.instance.get_torrents()
            if error or tasks is None:
                problem = "部分下载器读取失败"
                continue
            for task in tasks:
                item = part.build_item(name, task)
                if not item:
                    continue
                if not path:
                    path = item["save_path"]
                state = hr.classify(item, records)
                if state:
                    entries.append((hr.LIMIT[state]*3600-item["actual_seed"], state, item["name"],
                                    tracker_site(item["tracker"])))
    except Exception:
        problem = "未能完整读取下载器状态"
    return path, sorted(entries, reverse=True), problem


def storage(part, path):
    dry = part._dry_run
    state = "未启用" if not part.get_state() else "仅试运行" if dry else "删除任务和文件"
    rows = [box(ROW, label("下载盘", BOLD), pill(state, "220,146,45" if not dry else "79,160,186"))]
    try:
        usage = shutil.disk_usage(path)
        free = usage.free / 2**30
        low = free < float(part._trigger_free_gb)
        rows += [label(f"剩余 {free:,.0f} GiB", "margin:13px 0 8px;font-size:20px;font-weight:600;"),
                 meter(100 * usage.used / usage.total, "#e69d42" if low else "#43b5ac"),
                 label(f"已用 {usage.used/usage.total:.0%} · 共 {usage.total/2**40:.2f} TiB",
                       SMALL+"margin-top:6px;")]
    except (OSError, TypeError, ValueError, ZeroDivisionError):
        rows.append(label("检测目录不可用，暂时无法读取余量", SMALL+"margin-top:10px;"))
    rows.append(label(f"低于 {part._trigger_free_gb} GiB 开始 · 达到 {part._target_free_gb} GiB 停止",
                      SMALL+"margin-top:10px;"))
    return box(BOX+"padding:16px;", *rows)


def protection(entries, problem):
    active = [row for row in entries if row[0]>0]
    badge = pill("数据不全", "220,146,45") if problem else pill(f"{len(active)} 个保护中")
    rows = [box(ROW, label("CHD 保种", BOLD), badge),
            label("H3 · 72 小时　 H5 / 未分级 · 120 小时", SMALL+"margin:12px 0 6px;")]
    if problem:
        rows.append(label(problem))
    if entries:
        counts = {key: sum(state == key for _, state, _, _ in entries) for key in hr.LIMIT}
        rows.append(label(" · ".join(f"{hr.LABEL[k]} {v} 个" for k,v in counts.items() if v)))
    elif not problem:
        rows.append(label("当前列表未识别到 CHD 任务"))
    rows.append(label("免费不代表无 HR。未识别时按 120 小时保护，仅统计 qB 列表中可识别的任务。", SMALL+"margin-top:8px;"))
    if entries:
        items = []
        for left, state, title, site in entries:
            limit = hr.LIMIT[state]
            detail = [label(clean(title), BOLD+"font-size:13px;margin-bottom:7px;")]
            for field, value in (("制作组", release_group(title)), ("Tracker 站点", site),
                                 ("HR 状态", hr.LABEL[state])):
                detail.append(box("display:grid;grid-template-columns:86px minmax(0,1fr);gap:6px;margin:3px 0;",
                                  label(field), label(value, "font-size:13px;overflow-wrap:anywhere;")))
            text = "按普通规则清理"
            if limit:
                done = limit - left/3600
                text = f"已做种 {done:.1f} / {limit} 小时"
                if left <= 0:
                    text += " · 已达时长"
            detail.append(label(text, SMALL+"margin:4px 0;"))
            if limit:
                detail.append(meter(100*done/limit, "#e6a04b" if state=="unknown" else "#41b6ab"))
            items.append(box(BOX+"padding:12px;margin:0 10px 12px;", *detail))
        rows.append(fold("保护明细", "", [box("max-height:440px;overflow:auto;", *items)]))
    return box(BOX+"padding:16px;", *rows)


def history_card(key, row):
    meta = [str(row.get("time") or "").replace("T", " ")[:16]]
    if row.get("site"):
        meta.append(clean(row["site"]))
    resolution = re.search(r"(?i)(?:2160|1080|720)p", str(row.get("rss_title")))
    if resolution:
        meta.append(resolution[0])
    eps = row.get("selected_episodes") or []
    if eps:
        meta.append(f"选中 {len(eps)} 集")
    parts = []
    poster = str(row.get("poster") or "")
    if poster.startswith(("https://", "http://", "/")) and "?" not in poster:
        parts.append(node("img", src=poster, loading="lazy", alt="", referrerpolicy="no-referrer",
                          style="width:42px;height:62px;border-radius:6px;object-fit:cover;flex:none;"))
    info = [label(clean(row.get("title")) or "未命名", BOLD), label(" · ".join(meta))]
    if eps:
        info.append(label("选集 " + episode_text(eps)))
    if row.get("upgrade_episodes"):
        info.append(label("升级 " + episode_text(row["upgrade_episodes"])))
    details = [label(clean(row.get("rss_title")))]
    if row.get("record_id"):
        btn = node("VBtn", "移除此条历史", size="small", variant="text", color="error")
        btn["events"] = {"click": {"api": f"plugin/RssMediaHub/{key}/delete_history",
                                   "method": "post", "params": {"record_id": row["record_id"]}}}
        details.append(btn)
    info.append(node("details", [node("summary", "资源详情", style=SMALL+"cursor:pointer;"), *details]))
    parts.append(box("min-width:0;flex:1;", *info))
    return box(ROW+"align-items:flex-start;padding:12px;border-radius:10px;background:rgba(var(--v-theme-on-surface),.045);", *parts)


def episode_text(values):
    nums = sorted({int(v) for v in values if str(v).isdigit()})
    result = []
    for i, n in enumerate(nums):
        if not i or n != nums[i-1]+1:
            result.append(f"E{n:02}")
        elif i+1 == len(nums) or nums[i+1] != n+1:
            result[-1] += f"–E{n:02}"
    return "、".join(result)


def recent(rows, key):
    if not rows:
        return [label("暂无记录", SMALL+"padding:0 16px 16px;")]
    style = "max-height:480px;overflow:auto;padding:0 14px 14px;"
    if key == "cleanup":
        return [box(style, *(box(f"border-top:{BORDER};padding:10px 0;",
                    box(ROW, label(r.get("time","")), pill(r.get("mode","清理"),"220,146,45")),
                    label(f"执行前剩余 {r.get('free_before','—')} · {r.get('deleted_count',0)} 组 · 预计释放 {r.get('deleted_size','—')}"))
                    for r in rows))]
    return [box(GRID+style, *(history_card(key, r) for r in rows))]


def decisions(rows):
    states = {"failed":"失败","submitted":"已提交","deferred":"暂缓","skipped":"跳过"}
    items = []
    for r in reversed(rows):
        if not isinstance(r, dict) or r.get("status") not in states:
            continue
        reason = r.get("reason") or "、".join(dict.fromkeys(map(str, (r.get("reasons") or {}).values())))
        items.append(box(f"border-top:{BORDER};padding:10px 0;",
                         box(ROW, label(str(r.get("time","")).replace("T"," ")[:19]),
                             pill(states[r["status"]],"224,115,87" if r["status"]=="failed" else "68,167,171")),
                         label(clean(r.get("title")), BOLD), label(clean(reason))))
        if len(items) >= 30:
            break
    return fold("剧集下载判断", "最近的处理结果", [box("padding:0 16px 12px;max-height:400px;overflow:auto;",
                *(items or [label("暂无判断记录")]))])


def page(parts, get_data, settings):
    history = {}
    for key, (_, part) in parts.items():
        rows = part.get_data("history") or []
        history[key] = sorted((x for x in rows if isinstance(x,dict)), key=lambda r:str(r.get("time","")), reverse=True)
    cleanup = parts["cleanup"][1]
    path, entries, problem = inspection(cleanup, get_data("chd_hr_v1") or {})
    cards = [overview(parts, history, datetime.now()),
             box(GRID+"margin-top:12px;", storage(cleanup, path), protection(entries, problem))]
    for key, title in (("movie","电影历史"), ("series","剧集历史"), ("cleanup","清理记录")):
        rows = history[key]
        limit = settings.get(key+"_display_limit", 30) if key != "cleanup" else 50
        if limit not in (30, 50, 100, 1000):
            limit = 30
        note = f"最近 {limit} 条 / 共 {len(rows)} 条" if len(rows)>limit else f"{len(rows)} 条"
        cards.append(fold(title, note, recent(rows[:limit],key), opened=key=="movie" and bool(rows)))
        if key=="series":
            cards.append(decisions(get_data("series_decisions_v1") or []))
    return [box("min-width:0;width:100%;padding:2px;", *cards)]
