---
name: monitor
description: Report changes to the local paths selected in Alfred settings.
---

Run `scripts/scan.py` on the watcher thread. Compare each path's names, sizes and
nanosecond modification times against its prior in-memory snapshot. Establish
a baseline silently. Report the UTC time only on a subsequent difference.

Drop removed watches. Keep the last successful baseline when a path is unavailable.
Stop scanning on a settings change or shutdown and publish only to the matching
watch list. Never follow directory symlinks, read bodies or stage uploads.
