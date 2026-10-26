"""qB空间不足删种：阈值、删除顺序、辅种整组、保护规则、试运行（MoviePilot 用桩替换）。"""
import importlib
import logging
import sys
import types
import unittest
from enum import Enum
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

PLUGINS_DIR = Path(__file__).resolve().parents[1] / "plugins.v3"
GB = 1024 ** 3


class _Downloader:
    def __init__(self, torrents, error=False):
        self.torrents = torrents
        self.error = error
        self.deleted = []

    def is_inactive(self):
        return False

    def get_torrents(self):
        return self.torrents, self.error

    def delete_torrents(self, delete_file, ids):
        assert delete_file is True
        self.deleted.append(list(ids))
        return True


def _stub_moviepilot(services):
    class NotificationType(Enum):
        SiteMessage = "站点消息"

    class _PluginBase:
        def __init__(self):
            self._data = {}

        def get_data(self, key):
            return self._data.get(key)

        def save_data(self, key, value):
            self._data[key] = value

        def update_config(self, config, plugin_id=None):
            pass

        def post_message(self, **kw):
            pass

    helper = NS(
        get_services=lambda type_filter=None, name_filters=None: services,
        get_configs=lambda: {},
    )
    logger = logging.getLogger("qblowspace-test")
    plugins_pkg = types.ModuleType("app.plugins")
    plugins_pkg.__path__ = [str(PLUGINS_DIR)]
    plugins_pkg._PluginBase = _PluginBase
    mods = {
        "app": {},
        "app.schemas": {"NotificationType": NotificationType, "ServiceInfo": object},
        "app.sdk": {},
        "app.sdk.config": {"settings": NS(TZ="Asia/Shanghai")},
        "app.sdk.logging": {"logger": logger},
        "app.sdk.services": {"DownloaderHelper": lambda: helper},
        "app.sdk.utilities": {"StringUtils": NS(str_filesize=lambda n: f"{n / GB:.0f}G")},
    }
    for name, attrs in mods.items():
        module = types.ModuleType(name)
        module.__path__ = []
        for key, value in attrs.items():
            setattr(module, key, value)
        sys.modules[name] = module
    sys.modules["app.plugins"] = plugins_pkg


def _t(h, gb, days, path=None, state="stalledUP", tags="", progress=1.0):
    return {
        "hash": h, "name": h, "size": gb * GB, "save_path": "/downloads",
        "content_path": path or f"/downloads/{h}", "progress": progress, "state": state,
        "tags": tags, "seeding_time": days * 86400,
    }


class QbLowSpaceCleanupTest(unittest.TestCase):
    def _run(self, torrents, free_gb, dry_run=False, **cfg):
        downloader = _Downloader(torrents)
        services = {"下载器1": NS(instance=downloader)}
        _stub_moviepilot(services)
        sys.modules.pop("app.plugins.qblowspacecleanup", None)
        module = importlib.import_module("app.plugins.qblowspacecleanup")
        plugin = module.QbLowSpaceCleanup()
        plugin.init_plugin({
            "enabled": True, "cron": "*/30 * * * *", "downloaders": ["下载器1"],
            "check_path": "/", "dry_run": dry_run, **cfg,
        })
        with mock.patch.object(module.shutil, "disk_usage", return_value=NS(free=free_gb * GB)):
            plugin.cleanup()
        return downloader, plugin

    def test_enough_space_deletes_nothing(self):
        downloader, _ = self._run([_t("a", 100, 30)], free_gb=1500)
        self.assertEqual(downloader.deleted, [])

    def test_longest_seeding_first_until_target(self):
        torrents = [_t("new", 200, 1), _t("old", 100, 30), _t("mid", 100, 10)]
        downloader, plugin = self._run(torrents, free_gb=900)
        # 900 + 100(old) + 100(mid) = 1100 < 1124，再删 new 才达到停止值
        self.assertEqual(downloader.deleted, [["old"], ["mid"], ["new"]])
        self.assertEqual(plugin.get_data("history")[0]["deleted_count"], 3)

    def test_stops_once_target_reached(self):
        torrents = [_t("old", 300, 30), _t("mid", 100, 10)]
        downloader, _ = self._run(torrents, free_gb=900)
        self.assertEqual(downloader.deleted, [["old"]])

    def test_cross_seeds_deleted_together_and_counted_once(self):
        torrents = [_t("a1", 100, 30, path="/downloads/A"), _t("a2", 100, 5, path="/downloads/A"),
                    _t("b", 100, 20)]
        downloader, _ = self._run(torrents, free_gb=1000)
        self.assertEqual(downloader.deleted[0], ["a1", "a2"])
        # 共用文件只算释放 100G，所以还要删 b
        self.assertEqual(downloader.deleted[1], ["b"])

    def test_protected_member_skips_whole_group(self):
        torrents = [_t("a1", 100, 30, path="/downloads/A"),
                    _t("a2", 100, 1, path="/downloads/A", tags="MOVIEPILOT"),
                    _t("dl", 100, 40, state="downloading", progress=0.5),
                    _t("keep", 100, 50, tags="保种"),
                    _t("ok", 100, 2, tags="MOVIEPILOT, 已整理")]
        downloader, _ = self._run(torrents, free_gb=1000, exclude_tags="保种")
        self.assertEqual(downloader.deleted, [["ok"]])

    def test_min_seed_hours_and_max_delete(self):
        torrents = [_t("a", 10, 30), _t("b", 10, 20), _t("c", 10, 10), _t("young", 10, 0)]
        downloader, _ = self._run(torrents, free_gb=100, min_seed_hours="24", max_delete="2")
        self.assertEqual(downloader.deleted, [["a"], ["b"]])

    def test_dry_run_does_not_delete(self):
        downloader, plugin = self._run([_t("a", 200, 30)], free_gb=900, dry_run=True)
        self.assertEqual(downloader.deleted, [])
        self.assertEqual(plugin.get_data("history")[0]["mode"], "试运行")

    def test_list_error_aborts(self):
        downloader = _Downloader([_t("a", 200, 30)], error=True)
        _stub_moviepilot({"下载器1": NS(instance=downloader)})
        sys.modules.pop("app.plugins.qblowspacecleanup", None)
        module = importlib.import_module("app.plugins.qblowspacecleanup")
        plugin = module.QbLowSpaceCleanup()
        plugin.init_plugin({"enabled": True, "cron": "*/30 * * * *", "downloaders": ["下载器1"],
                            "check_path": "/", "dry_run": False})
        with mock.patch.object(module.shutil, "disk_usage", return_value=NS(free=10 * GB)):
            plugin.cleanup()
        self.assertEqual(downloader.deleted, [])


if __name__ == "__main__":
    unittest.main()
