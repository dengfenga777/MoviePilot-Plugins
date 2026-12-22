from threading import RLock
import re
import time
from . import chd
from app.sdk.plugin import _PluginBase
from app.sdk.logging import logger
from . import movie, series, cleanup, ui, hr, notices


class RssMediaHub(_PluginBase):
    plugin_name = "RSS 影视与保种管理"
    plugin_desc = "电影订阅、剧集优选与 qB 低空间清理，内置 CHD H1 / H2 / H3 / H5 保种保护。"
    plugin_icon = "rss.png"
    plugin_version = "1.3.1"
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

    def remember_hr(self, torrent_hash, state, *urls):
        key = str(torrent_hash).lower()
        if not state or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", key):
            return
        try:
            with self._mutex:
                records = self.get_data("chd_hr_v1") or {}
                records[key] = chd.enqueue(records.get(key), state, chd.torrent_id(*urls))
                self.save_data("chd_hr_v1", records)
            logger.info(f"CHD {key[:8]}，{hr.LABEL[hr.stored(records[key])]}")
        except Exception:
            logger.warning("CHD 记录保存失败，清理时依据 Tracker 与 qB 标签判断")

    def verify_hr(self):
        # Never hold the configuration lock across network requests.
        records = self.get_data("chd_hr_v1") or {}
        due = [(v.get("next", 0), k, v["id"]) for k, v in records.items()
               if isinstance(v, dict) and v.get("id") and not v.get("detail")
               and v.get("next", 0) <= time.time()]
        for index, (_, key, tid) in enumerate(sorted(due)[:3]):
            if index:
                time.sleep(2)
            try:
                verdict = chd.fetch(tid)
            except Exception as exc:
                logger.warning(f"CHD 详情请求异常：{type(exc).__name__}")
                verdict = None
            with self._mutex:
                current = self.get_data("chd_hr_v1") or {}
                old = current.get(key)
                if not isinstance(old, dict) or old.get("id") != tid or old.get("detail"):
                    continue
                current[key] = chd.completed(old, verdict, time.time())
                self.save_data("chd_hr_v1", current)
            logger.info(f"CHD 详情核验 #{tid} {key[:8]} · {hr.LABEL[hr.stored(current[key])]}")

    def get_state(self):
        return any(p.get_state() for _, p in self._parts.values())

    @staticmethod
    def get_command():
        return []

    def get_notification_types(self):
        return notices.types()

    def get_service(self):
        jobs = [dict(job, id="RssMediaHub_" + key) for key, (_, part) in self._parts.items()
                for job in part.get_service() or []]
        if self.get_state():
            jobs.append(dict(id="RssMediaHub_chd", name="CHD 详情核验",
                             trigger=cleanup.CronTrigger.from_crontab("* * * * *"),
                             func=self.verify_hr, kwargs={}))
        return jobs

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
