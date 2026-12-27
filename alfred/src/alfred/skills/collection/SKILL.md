---
name: collection
description: Stage a collector page and checkpoint for one confirmed pairing.
---

Use `scripts/collector.py` to lock the component directory before recovery.
Mark interrupted sends uncertain. Core serializes actions and pulls per collector
and checks its enabled schedule after taking the lock. Give a pull only its
pairing-scoped checkpoint and staging interface.

Commit the new checkpoint together with all page items. Ignore an existing
source revision within the pairing, including one already uploaded. Roll back
the page on failure. Retain pending data when the pairing is forgotten.
Keep source-specific cursors and recovery inside the collector.
