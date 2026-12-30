---
name: jabber-send-message
description: Check destination freshness for an explicit assistant send.
---

# Send as Jarvis

[Workflow implementation](scripts/run.py)

Use only the backend-authorized configuration and canonical bare JID. Reject personal sends.
Serialize with other explicit submissions. Check the bound service and current settings.
Revalidate the directory peer or registered, joined room and its full membership.

Require TLS and a recent archive entry proving the destination has history.
Read the destination archive independently of ingestion. Include both directions, every
thread and the whole cutoff second. Block on any later message. Require complete,
stable, precisely timed results across pages. Fail closed on uncertainty. Check that
the session and destination remain active, then queue one plain stanza. Do not
retry an uncertain write or redirect the message. Automatic replies stay private.
