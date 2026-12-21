import datetime
import os
import shutil
import threading
from typing import Any, Dict, List, Optional, Tuple

import pytz
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.services import DownloaderHelper
from app.sdk.utilities import StringUtils
from .feature import Feature
from . import hr
from app.schemas import NotificationType, ServiceInfo

lock = threading.Lock()

GB = 1024 ** 3
# 下载中、校验中、移动中等状态的任务不能删
BUSY_STATES = {
    "allocating", "checkingdl", "checkingup", "checkingresumedata", "downloading",
    "forceddl", "metadl", "forcedmetadl", "moving", "queueddl", "stalleddl",
    "pauseddl", "stoppeddl", "error", "missingfiles", "unknown"
}


class QbLowSpaceCleanup(Feature):
    # 插件名称
    plugin_name = "qB空间不足删种"
    # 插件描述
    plugin_desc = "下载盘剩余空间低于阈值时，从做种时间最长的任务开始删除种子和本地文件。"
    # 插件图标
    plugin_icon = "delete.jpg"
    # 插件版本
    plugin_version = "1.0.1"
    # 插件作者
    plugin_author = "misaya"
    # 作者主页
    author_url = "https://github.com/dengfenga777"
    # 插件配置项ID前缀
    plugin_config_prefix = "qblowspacecleanup_"
    # 加载顺序
    plugin_order = 23
    # 可使用的用户级别
    auth_level = 2

    _scheduler: Optional[BackgroundScheduler] = None
    _event = threading.Event()

    _enabled: bool = False
    _onlyonce: bool = False
    _notify: bool = False
    _downloaders: List[str] = []
    _cron: str = ""
    _check_path: str = ""
    _trigger_free_gb: str = "1024"
    _target_free_gb: str = "1124"
    _min_seed_hours: str = "0"
    _exclude_tags: str = ""
    _protect_unorganized: bool = True
    _max_delete: str = "20"
    _dry_run: bool = True

    def init_plugin(self, config: dict = None):
        self.stop_service()

        if config:
            self._enabled = config.get("enabled")
            self._onlyonce = config.get("onlyonce")
            self._notify = config.get("notify")
            self._downloaders = config.get("downloaders") or []
            self._cron = config.get("cron")
            self._check_path = config.get("check_path") or ""
            self._trigger_free_gb = str(config.get("trigger_free_gb") or "1024")
            self._target_free_gb = str(config.get("target_free_gb") or "1124")
            self._min_seed_hours = str(config.get("min_seed_hours") or "0")
            self._exclude_tags = config.get("exclude_tags") or ""
            self._protect_unorganized = config.get("protect_unorganized", True)
            self._max_delete = str(config.get("max_delete") or "20")
            self._dry_run = config.get("dry_run", True)

        if self.get_state() or self._onlyonce:
            if self._onlyonce:
                self._scheduler = BackgroundScheduler(timezone=settings.TZ)
                logger.info("qB空间不足删种服务启动，立即运行一次")
                self._scheduler.add_job(
                    func=self.cleanup,
                    trigger="date",
                    run_date=datetime.datetime.now(
                        tz=pytz.timezone(settings.TZ)
                    ) + datetime.timedelta(seconds=3)
                )
                self._onlyonce = False
                self.__update_config()
                if self._scheduler.get_jobs():
                    self._scheduler.print_jobs()
                    self._scheduler.start()

    def get_state(self) -> bool:
        return bool(self._enabled and self._cron and self._downloaders)

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    def get_api(self) -> List[Dict[str, Any]]:
        return []

    def get_service(self) -> List[Dict[str, Any]]:
        if self.get_state():
            return [{
                "id": "QbLowSpaceCleanup",
                "name": "qB空间不足删种服务",
                "trigger": CronTrigger.from_crontab(self._cron),
                "func": self.cleanup,
                "kwargs": {}
            }]
        return []

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        qb_items = [
            {"title": config.name, "value": config.name}
            for config in DownloaderHelper().get_configs().values()
            if config.type == "qbittorrent"
        ]
        return [
            {
                "component": "VForm",
                "content": [
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [{
                                    "component": "VSwitch",
                                    "props": {"model": "enabled", "label": "启用插件"}
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [{
                                    "component": "VSwitch",
                                    "props": {"model": "onlyonce", "label": "立即运行一次"}
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [{
                                    "component": "VSwitch",
                                    "props": {"model": "notify", "label": "发送通知"}
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [{
                                    "component": "VSwitch",
                                    "props": {"model": "dry_run", "label": "试运行（只记录不删除）"}
                                }]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [{
                                    "component": "VCronField",
                                    "props": {
                                        "model": "cron",
                                        "label": "执行周期",
                                        "placeholder": "*/30 * * * *"
                                    }
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [{
                                    "component": "VSelect",
                                    "props": {
                                        "multiple": True,
                                        "chips": True,
                                        "clearable": True,
                                        "model": "downloaders",
                                        "label": "qB下载器",
                                        "items": qb_items
                                    }
                                }]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [{
                                    "component": "VTextField",
                                    "props": {
                                        "model": "trigger_free_gb",
                                        "label": "剩余低于此值开始删（GB）",
                                        "placeholder": "1024"
                                    }
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [{
                                    "component": "VTextField",
                                    "props": {
                                        "model": "target_free_gb",
                                        "label": "删到剩余达到此值停止（GB）",
                                        "placeholder": "1124"
                                    }
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [{
                                    "component": "VTextField",
                                    "props": {
                                        "model": "check_path",
                                        "label": "检测目录（留空用种子保存目录）",
                                        "placeholder": "/downloads"
                                    }
                                }]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [{
                                    "component": "VTextField",
                                    "props": {
                                        "model": "min_seed_hours",
                                        "label": "最少做种小时（不足不删）",
                                        "placeholder": "0"
                                    }
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [{
                                    "component": "VTextField",
                                    "props": {
                                        "model": "max_delete",
                                        "label": "单次最多删除组数",
                                        "placeholder": "20"
                                    }
                                }]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [{
                                    "component": "VTextField",
                                    "props": {
                                        "model": "exclude_tags",
                                        "label": "排除标签（逗号分隔）",
                                        "placeholder": "保种,H&R"
                                    }
                                }]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [{
                            "component": "VCol",
                            "props": {"cols": 12, "md": 6},
                            "content": [{
                                "component": "VSwitch",
                                "props": {
                                    "model": "protect_unorganized",
                                    "label": "保护 MoviePilot 未整理的任务"
                                }
                            }]
                        }]
                    },
                    {
                        "component": "VRow",
                        "content": [{
                            "component": "VCol",
                            "props": {"cols": 12},
                            "content": [{
                                "component": "VAlert",
                                "props": {
                                    "type": "warning",
                                    "variant": "tonal",
                                    "text": (
                                        "会删除 qB 任务和本地文件。剩余空间低于阈值时，按做种时间从长到短删除，"
                                        "删到剩余达到停止值为止。共用同一份文件的辅种任务会一起删除；"
                                        "组内只要有一个任务受保护（下载中、带排除标签、MP 未整理），整组都不删。"
                                    )
                                }
                            }]
                        }]
                    }
                ]
            }
        ], {
            "enabled": False,
            "onlyonce": False,
            "notify": False,
            "downloaders": [],
            "cron": "*/30 * * * *",
            "check_path": "",
            "trigger_free_gb": "1024",
            "target_free_gb": "1124",
            "min_seed_hours": "0",
            "exclude_tags": "",
            "protect_unorganized": True,
            "max_delete": "20",
            "dry_run": True
        }

    def get_page(self) -> List[dict]:
        history = self.get_data("history") or []
        if not history:
            return [{
                "component": "div",
                "text": "暂无删种记录",
                "props": {"class": "text-center"}
            }]

        contents = []
        for item in history[:30]:
            contents.append({
                "component": "VCard",
                "content": [
                    {
                        "component": "VCardTitle",
                        "props": {"class": "text-subtitle-1"},
                        "text": f"{item.get('time')} {item.get('mode')}"
                    },
                    {
                        "component": "VCardText",
                        "text": (
                            f"删除前剩余：{item.get('free_before')}，"
                            f"删除：{item.get('deleted_count')} 组，"
                            f"释放约：{item.get('deleted_size')}"
                        )
                    }
                ]
            })
        return [{
            "component": "div",
            "props": {"class": "grid gap-3 grid-info-card"},
            "content": contents
        }]

    def stop_service(self):
        try:
            if self._scheduler:
                self._scheduler.remove_all_jobs()
                if self._scheduler.running:
                    self._event.set()
                    self._scheduler.shutdown()
                    self._event.clear()
                self._scheduler = None
        except Exception as e:
            logger.error(f"qB空间不足删种服务停止失败：{str(e)}")

    @property
    def service_infos(self) -> Dict[str, ServiceInfo]:
        services = DownloaderHelper().get_services(
            type_filter="qbittorrent",
            name_filters=self._downloaders
        )
        if not services:
            logger.warning("qB空间不足删种：未获取到可用 qB 下载器")
            return {}

        active_services = {}
        for service_name, service_info in services.items():
            if service_info.instance.is_inactive():
                logger.warning(f"qB空间不足删种：下载器 {service_name} 未连接，停止清理")
                return {}
            else:
                active_services[service_name] = service_info
        if set(self._downloaders) - set(active_services):
            return {}
        return active_services

    def cleanup(self):
        """
        剩余空间低于阈值时，按做种时间从长到短删除种子和文件，直到剩余空间达到停止值。
        """
        trigger_bytes = int(self.__to_float(self._trigger_free_gb, 1024) * GB)
        target_bytes = int(self.__to_float(self._target_free_gb, 1124) * GB)
        if trigger_bytes <= 0:
            logger.warning("qB空间不足删种：开始删种阈值无效，跳过")
            return
        # 停止值不能低于开始值，否则删一组就停、下次又触发
        target_bytes = max(target_bytes, trigger_bytes)

        if not self._downloaders:
            return
        services = self.service_infos
        if not services:
            return

        with lock:
            torrents = []
            for downloader_name, service_info in services.items():
                result, error = service_info.instance.get_torrents()
                if error:
                    # 少一个下载器的列表就可能把它共用的文件当成无人使用，宁可不删
                    logger.error(f"qB空间不足删种：获取 {downloader_name} 种子失败，本次不删除")
                    return
                for torrent in result or []:
                    item = self.__build_item(downloader_name, torrent)
                    if item:
                        torrents.append(item)

            check_path = self.__resolve_check_path(torrents)
            if not check_path:
                logger.warning("qB空间不足删种：找不到可检测的目录，请在配置里填写检测目录")
                return

            free_bytes = shutil.disk_usage(check_path).free
            logger.info(
                f"qB空间不足删种：{check_path} 剩余 {StringUtils.str_filesize(free_bytes)}，"
                f"开始删种阈值 {StringUtils.str_filesize(trigger_bytes)}"
            )
            if free_bytes >= trigger_bytes:
                return

            groups = self.__build_groups(torrents)
            if not groups:
                logger.warning("qB空间不足删种：剩余空间不足，但没有可删除的任务")
                return

            max_delete = max(1, self.__to_int(self._max_delete, 20))
            projected_free = free_bytes
            deleted_count = 0
            deleted_bytes = 0
            hr_records = self.owner.get_data("chd_hr_v1") or {}
            for group in groups:
                if self._event.is_set():
                    logger.info("qB空间不足删种服务停止")
                    break
                if projected_free >= target_bytes or deleted_count >= max_delete:
                    break
                # Check every member before deleting even the first cross-seeded task.
                for item in group["items"]:
                    reason = hr.protection(item, services[item["downloader"]].instance, hr_records)
                    if reason:
                        logger.info(f"共用文件整组跳过：{item['name']}，{reason}")
                        break
                else:
                    if self.__delete_group(group, services):
                        deleted_count += 1
                        deleted_bytes += group["size"]
                        projected_free += group["size"]

            if projected_free < target_bytes:
                logger.warning(
                    f"qB空间不足删种：本次删除 {deleted_count} 组后预计剩余 "
                    f"{StringUtils.str_filesize(projected_free)}，仍未达到停止值 "
                    f"{StringUtils.str_filesize(target_bytes)}"
                )

            if not deleted_count:
                return
            mode = "试运行" if self._dry_run else "删除文件"
            self.__save_history({
                "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "mode": mode,
                "free_before": StringUtils.str_filesize(free_bytes),
                "deleted_count": deleted_count,
                "deleted_size": StringUtils.str_filesize(deleted_bytes)
            })
            if self._notify:
                self.post_message(
                    mtype=NotificationType.SiteMessage,
                    title="【qB空间不足删种】",
                    text=(
                        f"剩余 {StringUtils.str_filesize(free_bytes)} 低于阈值，"
                        f"{mode} {deleted_count} 组，约 {StringUtils.str_filesize(deleted_bytes)}"
                    )
                )

    def __build_groups(self, torrents: List[dict]) -> List[dict]:
        """
        按文件路径把共用数据的任务（辅种）合成一组，过滤掉含受保护任务的组，按做种时间从长到短排序。
        """
        min_seed_seconds = int(self.__to_float(self._min_seed_hours, 0) * 3600)
        exclude_tags = set(self.__split_tags(self._exclude_tags))

        # 路径互相包含的任务也共用文件：整季包（.../剧名.S01）和同目录的单集种子（.../剧名.S01/E01.mkv）
        # 只按完全相同的路径分组会单独删掉单集文件，留下文件残缺、qB 却仍显示做种的整季包
        keys = {item["content_key"] for item in torrents}
        parent: Dict[str, str] = {key: key for key in keys}

        def find(key: str) -> str:
            while parent[key] != key:
                parent[key] = parent[parent[key]]
                key = parent[key]
            return key

        for key in keys:
            up = os.path.dirname(key)
            while up and up != os.path.dirname(up):
                if up in keys:
                    parent[find(key)] = find(up)
                up = os.path.dirname(up)

        grouped: Dict[str, List[dict]] = {}
        for item in torrents:
            grouped.setdefault(find(item["content_key"]), []).append(item)

        groups = []
        for key, items in grouped.items():
            reason = None
            for item in items:
                reason = self.__protect_reason(item, exclude_tags, min_seed_seconds)
                if reason:
                    break
            if reason:
                continue
            groups.append({
                "key": key,
                "items": items,
                # 辅种共用同一份文件，释放空间按最大的那个算
                "size": max(item["size"] for item in items),
                # 组内最久的做种时间决定删除顺序
                "seed_seconds": max(item["seed_seconds"] for item in items)
            })
        groups.sort(key=lambda group: group["seed_seconds"], reverse=True)
        return groups

    def __protect_reason(self, item: dict, exclude_tags: set, min_seed_seconds: int) -> Optional[str]:
        if str(item["state"]).lower() in BUSY_STATES or item["progress"] < 0.9999:
            return "未完成或忙碌"
        if exclude_tags & set(item["tags"]):
            return "排除标签"
        if self._protect_unorganized and "MOVIEPILOT" in item["tags"] and "已整理" not in item["tags"]:
            return "MP未整理"
        if item["seed_seconds"] < min_seed_seconds:
            return "做种时间不足"
        return None

    def __delete_group(self, group: dict, services: Dict[str, ServiceInfo]) -> bool:
        names = "；".join(sorted({item["name"] for item in group["items"]}))
        text_item = (
            f"{names} 共 {len(group['items'])} 个任务 "
            f"大小：{StringUtils.str_filesize(group['size'])} "
            f"做种：{self.__format_duration(group['seed_seconds'])} "
            f"路径：{group['key']}"
        )
        if self._dry_run:
            logger.info(f"qB空间不足删种试运行：将删除种子及文件：{text_item}")
            return True

        by_downloader: Dict[str, List[str]] = {}
        for item in group["items"]:
            by_downloader.setdefault(item["downloader"], []).append(item["id"])
        success = True
        for downloader_name, ids in by_downloader.items():
            service = services.get(downloader_name)
            if not service or not service.instance.delete_torrents(delete_file=True, ids=ids):
                success = False
        if success:
            logger.info(f"qB空间不足删种：已删除种子及文件：{text_item}")
        else:
            logger.error(f"qB空间不足删种：删除失败：{text_item}")
        return success

    def __build_item(self, downloader_name: str, torrent: Any) -> Optional[dict]:
        torrent_id = self.__torrent_attr(torrent, "hash")
        if not torrent_id:
            return None
        name = self.__torrent_attr(torrent, "name", "") or ""
        save_path = self.__torrent_attr(torrent, "save_path", "") or ""
        content_path = self.__torrent_attr(torrent, "content_path", "") or os.path.join(save_path, name)
        return {
            "downloader": downloader_name,
            "id": torrent_id,
            "name": name,
            "size": self.__to_int(self.__torrent_attr(torrent, "size", 0), 0),
            "save_path": save_path,
            "content_key": os.path.normpath(content_path),
            "progress": self.__to_float(self.__torrent_attr(torrent, "progress", 0), 0),
            "state": self.__torrent_attr(torrent, "state", "") or "",
            "tags": self.__split_tags(self.__torrent_attr(torrent, "tags", "")),
            "actual_seed": max(0, self.__to_int(self.__torrent_attr(torrent, "seeding_time", 0), 0)),
            "tracker": self.__torrent_attr(torrent, "tracker", "") or "",
            "comment": self.__torrent_attr(torrent, "comment", "") or "",
            "seed_seconds": self.__seed_seconds(torrent)
        }

    def __resolve_check_path(self, torrents: List[dict]) -> Optional[str]:
        paths = [self._check_path] if self._check_path else []
        paths += sorted({item["save_path"] for item in torrents if item["save_path"]})
        for path in paths:
            if os.path.isdir(path):
                return path
        return None

    def __update_config(self):
        self.update_config({
            "enabled": self._enabled,
            "onlyonce": self._onlyonce,
            "notify": self._notify,
            "downloaders": self._downloaders,
            "cron": self._cron,
            "check_path": self._check_path,
            "trigger_free_gb": self._trigger_free_gb,
            "target_free_gb": self._target_free_gb,
            "min_seed_hours": self._min_seed_hours,
            "exclude_tags": self._exclude_tags,
            "protect_unorganized": self._protect_unorganized,
            "max_delete": self._max_delete,
            "dry_run": self._dry_run
        })

    def __save_history(self, item: dict):
        history = self.get_data("history") or []
        history.insert(0, item)
        self.save_data("history", history[:50])

    @staticmethod
    def __split_tags(value: Any) -> List[str]:
        if isinstance(value, (list, tuple, set)):
            return [str(tag).strip() for tag in value if str(tag).strip()]
        return [tag.strip() for tag in str(value or "").split(",") if tag.strip()]

    @staticmethod
    def __torrent_attr(torrent: Any, name: str, default: Any = None) -> Any:
        if isinstance(torrent, dict):
            return torrent.get(name, default)
        return getattr(torrent, name, default)

    def __seed_seconds(self, torrent: Any) -> int:
        seeding_time = self.__to_int(self.__torrent_attr(torrent, "seeding_time", 0), 0)
        if seeding_time > 0:
            return seeding_time

        completion_on = self.__to_int(self.__torrent_attr(torrent, "completion_on", 0), 0)
        if completion_on <= 0:
            return 0
        return max(0, int(datetime.datetime.now().timestamp()) - completion_on)

    @staticmethod
    def __format_duration(seconds: int) -> str:
        days = seconds // 86400
        hours = (seconds % 86400) // 3600
        if days:
            return f"{days}天{hours}小时"
        return f"{hours}小时"

    @staticmethod
    def __to_int(value: Any, default: int = 0) -> int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def __to_float(value: Any, default: float = 0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
