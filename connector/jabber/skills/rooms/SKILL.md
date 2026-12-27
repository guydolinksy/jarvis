---
name: jabber-rooms
description: Discover trusted rooms and submit live events with authoritative membership.
---

# Process invited rooms

[Workflow implementation](scripts/run.py)

Start `Rooms.run` only for configured conference domains. Join saved or invited members-only, nonanonymous rooms without history. Map occupants to real JIDs. Require a stable message identifier, verified sender and complete member, admin and owner lists including the service. Ignore echoes and delayed messages.

Serialize events per room. Republish membership on changes and periodically. Set the opt-in flag only during discovery. Recheck membership on retries and discard the event if the audience changed. Withdraw membership on loss or invalid evidence. Request session refresh on overflow or stale configuration. Publish no answers in the room.
