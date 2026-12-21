"""MoviePilot structured notifications and the matching preview samples."""
try:
    from app.sdk.notification import (NotificationBlock, NotificationContent, NotificationField,
                                      PluginNotificationSample, PluginNotificationType)
except ImportError:
    NotificationContent = None


def message(kind, title, facts=(), body="", detail=""):
    text = "\n".join([f"{name}  {value}" for name, value in facts] +
                     [part for part in (body, detail) if part])
    payload = dict(title=title, text=text)
    if NotificationContent is not None:
        blocks = [NotificationBlock(text=body)] if body else []
        if detail:
            blocks.append(NotificationBlock(title="详细信息", text=detail, collapsed=True))
        payload.update(notice_type=kind, rich_content=NotificationContent(
            fields=[NotificationField(label=name, value=str(value)) for name, value in facts],
            blocks=blocks, footer="RSS 影视与保种管理"))
    return payload


def cleanup(dry_run, count, size, before, target):
    title = "🔎 清理预演 · 未删除文件" if dry_run else "🧹 qB 清理完成"
    return message("cleanup", title, (
        ("计划清理" if dry_run else "已清理", f"{count} 组"), ("涉及文件", size),
        ("执行前可用", before), ("目标余量", target)),
        "文件大小按共用组估算，硬链接可能使实际释放空间更少。")


def health(down, detail=""):
    if down:
        return message("library_down", "⚠️ 媒体库查询失败",
                       body="剧集下载已暂缓。连续多次查库失败，恢复后会自动继续。",
                       detail=detail)
    return message("library_up", "✅ 媒体库已恢复", body="查重恢复正常，剧集优选已继续运行。")


def config_error(name):
    return message("config_error", "⚙️ 筛选配置异常", (("模块", name),),
                   "请检查正则表达式和种子大小范围，详情见插件日志。")


def types():
    if NotificationContent is None:
        return []
    samples = [("空间清理", cleanup(False, 3, "86 GiB", "998 GiB", "1124 GiB")),
               ("查库失败", health(True, "媒体库响应超时")),
               ("查库恢复", health(False)), ("配置异常", config_error("电影订阅"))]
    return [PluginNotificationType(type=item["notice_type"], name=name,
            sample=PluginNotificationSample(title=item["title"], text=item["text"],
                                            content=item["rich_content"])) for name, item in samples]
