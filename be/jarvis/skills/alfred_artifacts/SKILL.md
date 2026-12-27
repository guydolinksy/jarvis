---
name: alfred-artifacts
description: Store and retrieve a paired device original under current owner grants.
---

The embedded connector supplies each generated artifact ID and its metadata
and data to scripts/artifacts.py in batch order. Require an active paired device
in this organization before, during and after publication. Store the JSON data
with its supplied provenance and grant access exclusively to the device owner.
Propagate uncertain writes to the batch host without retrying or minting IDs.

For reads, check the current owner grant and retention through the shared
authorized read path. For transcript submission also require the exact device.
Return the same unavailable response for expired, missing and foreign IDs.
