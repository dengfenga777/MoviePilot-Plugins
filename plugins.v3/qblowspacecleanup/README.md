# QbLowSpaceCleanup

MoviePilot V3 plugin: qB空间不足删种。

When free space on the download disk drops below a threshold, this plugin deletes qBittorrent tasks and their local files, starting from the task that has seeded the longest, until free space reaches the stop value.

## Behavior

- qBittorrent only.
- Default: start deleting below `1024` GB free, stop at `1124` GB free.
- Free space is measured on the configured check path, or on the first existing torrent save path.
- Tasks that share the same content path (cross-seeds) are deleted together; if any task in the group is protected, the whole group is skipped.
- Protected: downloading / checking / moving tasks, tasks with an excluded tag, MoviePilot tasks without the `已整理` tag, tasks seeded less than the minimum hours.
- At most `max_delete` groups per run (default `20`).
- Dry run is on by default and only logs what would be deleted.
- The plugin is disabled by default.
- Uses MoviePilot V3 stable SDK imports and requires MoviePilot 3.0.0 or newer.
