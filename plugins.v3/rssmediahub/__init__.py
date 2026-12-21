from threading import RLock
import re
from app.sdk.plugin import _PluginBase
from app.sdk.logging import logger
from . import movie, series, cleanup, ui, hr, notices


class RssMediaHub(_PluginBase):
    plugin_name = "RSS 影视与保种管理"
    plugin_desc = "电影订阅、剧集优选与 qB 低空间清理，内置 CHD H3 / H5 保种保护。"
    plugin_icon = "rss.png"
    plugin_version = "1.2.1"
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

    def remember_hr(self, torrent_hash, state):
        key = str(torrent_hash).lower()
        if not state or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", key):
            return
        try:
            with self._mutex:
                records = self.get_data("chd_hr_v1") or {}
                records[key] = hr.combine(hr.stored(records.get(key)), state)
                self.save_data("chd_hr_v1", records)
            logger.info(f"CHD {key[:8]}，{hr.LABEL[records[key]]}")
        except Exception:
            logger.warning("CHD 记录保存失败，清理时依据 Tracker 与 qB 标签判断")

    def get_state(self):
        return any(p.get_state() for _, p in self._parts.values())

    @staticmethod
    def get_command():
        return []

    def get_notification_types(self):
        return notices.types()

    def get_service(self):
        return [dict(job, id="RssMediaHub_" + key) for key, (_, part) in self._parts.items()
                for job in part.get_service() or []]

    def get_api(self):
        return [dict(route, path="/" + key + route["path"]) for key, (_, part) in self._parts.items()
                for route in part.get_api() or []]

    def stop_service(self):
        for _, part in self._parts.values():
            part.stop_service()

    def get_form(self):
        return ui.form(self._parts)

    def get_page(self):
        return ui.page(self._parts, self.get_data, self._settings)
