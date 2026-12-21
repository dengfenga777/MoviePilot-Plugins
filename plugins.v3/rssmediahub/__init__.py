from threading import RLock
import re
from app.sdk.plugin import _PluginBase
from app.sdk.logging import logger
from . import movie, series, cleanup


class RssMediaHub(_PluginBase):
    plugin_name = "RSS 影视与保种管理"
    plugin_desc = "电影订阅、剧集优选与 qB 低空间清理，内置 CHD H3 / H5 保种保护。"
    plugin_icon = "rss.png"
    plugin_version = "1.0.0"
    plugin_author = "misaya"
    author_url = "https://github.com/dengfenga777"
    plugin_config_prefix = "rssmediahub_"
    plugin_order = 23
    auth_level = 2

    def __init__(self):
        super().__init__()
        self._mutex = RLock()
        self._settings = {}
        self._parts = self._new_parts()

    def _new_parts(self):
        return {
            "movie": ("电影订阅", movie.RssSubscribeMovieNoNotify(self, "movie")),
            "series": ("剧集优选", series.RssEpisodeQuality(self, "series")),
            "cleanup": ("qB 空间不足删种", cleanup.QbLowSpaceCleanup(self, "cleanup")),
        }

    def init_plugin(self, config=None):
        self.stop_service()
        self._settings = dict(config or {})
        self._parts = self._new_parts()
        for key, (_, part) in self._parts.items():
            prefix = key + "_"
            part.init_plugin({k[len(prefix):]: v for k, v in self._settings.items() if k.startswith(prefix)})

    def patch_settings(self, prefix, changes):
        with self._mutex:
            self._settings.update({prefix + k: v for k, v in changes.items()})
            self.update_config(dict(self._settings))

    def remember_hr(self, torrent_hash, hours):
        key = str(torrent_hash).lower()
        if not hours or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", key):
            return
        try:
            with self._mutex:
                records = self.get_data("chd_hr_v1") or {}
                records[key] = max(records.get(key, 0), hours)
                self.save_data("chd_hr_v1", records)
            logger.info(f"CHD 保种保护 {key[:8]}，至少 {hours} 小时")
        except Exception:
            logger.warning("CHD 记录保存失败，清理时依据 Tracker 与 qB 标签判断")

    def get_state(self):
        return any(p.get_state() for _, p in self._parts.values())

    @staticmethod
    def get_command():
        return []

    def get_service(self):
        return [dict(job, id="RssMediaHub_" + key) for key, (_, part) in self._parts.items()
                for job in part.get_service() or []]

    def get_api(self):
        return [dict(route, path="/" + key + route["path"]) for key, (_, part) in self._parts.items()
                for route in part.get_api() or []]

    def stop_service(self):
        for _, part in self._parts.values():
            part.stop_service()

    @staticmethod
    def _form_item(node, prefix):
        if isinstance(node, list):
            return [RssMediaHub._form_item(x, prefix) for x in node]
        if not isinstance(node, dict):
            return node
        return {k: prefix + v if k == "model" and isinstance(v, str)
                else RssMediaHub._form_item(v, prefix) for k, v in node.items()}

    def get_form(self):
        content, defaults = [], {}
        for key, (title, part) in self._parts.items():
            nodes, values = part.get_form()
            content.append({"component": "h3", "props": {"class": "my-3"}, "text": title})
            if key == "cleanup":
                content.append({"component": "VAlert", "props": {"type": "info", "variant": "tonal",
                                "class": "mb-3"}, "text": "CHD 正常下载。H3 保护 72 小时，H5 和未知等级保护 120 小时。按 qB 实际做种时间判断，同一组共用文件同时保护。"})
            for node in nodes:
                rows = node["content"] if node["component"] == "VForm" else [node]
                content.extend(self._form_item(rows, key + "_"))
            defaults.update({key + "_" + k: v for k, v in values.items()})
        return [{"component": "VForm", "content": content}], defaults

    def get_page(self):
        page = []
        for title, part in self._parts.values():
            page.append({"component": "h3", "props": {"class": "my-3"}, "text": title})
            page.extend(part.get_page() or [])
        return page
