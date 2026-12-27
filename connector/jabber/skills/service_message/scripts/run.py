"""Authorize and submit an explicit service-account message."""
import re
from uuid import uuid4

from pydantic import BaseModel, ConfigDict
from slixmpp import JID

from configuration import same_config, settings
from skills.directory.scripts.run import lookup, mail, publish
from transport import bare, chat, session_matches


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Message(Payload):
    recipient: str
    text: str
    thread: str = "onboarding"


async def submit(worker, recipient, text, thread, email=None, instance=None, account=None, rich=None,
                 *, include_route=False) -> dict[str, str]:
    try:
        if (not text.strip() or not thread.strip() or len(thread) > 1024
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text + thread)):
            raise ValueError()
        async with worker.send_lock:
            current = worker.active
            if not current:
                raise ConnectionError()
            api, config, xmpp, stopped = current
            latest = await settings(api)
            sender = bare(latest["jid"])
            # A newly discovered user can arrive before the next periodic refresh.
            expected = config
            if recipient is None:
                expected = dict(config, directory=latest["directory"])
                if not same_config(expected, latest):
                    raise ValueError()
                target = mail(email)
                if not target or account != sender or instance != latest["instance"]:
                    raise ValueError()
                verified = config["verified"]
                if latest["directory"] != config["directory"]:
                    latest = await publish(worker, api, xmpp, latest)
                    expected = latest
                    verified = latest["verified"]
                address = await lookup(xmpp, latest, target)
                if not address or verified.get(address, (None, None))[1] != target:
                    raise ValueError()
                latest = await settings(api)
            else:
                address = bare(recipient)
            if (JID(address).domain in latest["muc_domains"] or current is not worker.active
                    or not worker.current()
                    or stopped.is_set() or not same_config(expected, latest)
                    or not session_matches(xmpp, sender, config["xmpp_transport"]) or address == sender):
                raise ValueError()
            message = chat(xmpp, address, text, thread, rich)
            result = {"status": "success"}
            if include_route:
                stanza_id = uuid4().hex
                message["id"] = stanza_id
                result.update(recipient=address, channel_id=address, message_id=stanza_id)
            try:
                message.send()
            except Exception:
                # The stanza may already be queued.
                return {"status": "unconfirmed"}
            return result
    except Exception:
        return {"status": "failure"}
