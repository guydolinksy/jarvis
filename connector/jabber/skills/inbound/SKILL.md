---
name: jabber-inbound
description: Ingest live and archived direct messages through the same ordered receiver.
---

# Receive private messages

[Workflow implementation](scripts/run.py)

Start one `Receiver.run` for the bound account. Buffer live stanzas during archive recovery. Exclude service echoes, rooms, forwarded wrappers, other domains and messages before the applicable read boundary. Use the service stanza or archive ID, then client ID, then a short live deduplication window. Verify each sender through the current snapshot or two-way discovery.

Read stable pages of at most 50. Deliver in order and advance the compare-and-set cursor only after processing the whole page. Retry transient backend failures with bounded backoff. Reconnect on overflow. Continue live reception when archives are unavailable. Send a walk-in error once only on an accepted direct event, to its sender and thread. Duplicate receipts do not authorize another send.
