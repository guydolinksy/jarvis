import re

import httpx

from access import resolve_recipient
from adapter.blocks import invitation_body
from adapter.web import InvalidJob, digest, open_dm, send, timestamp


async def onboarding(be, slack, cfg):
    revision = cfg["revision"]
    response = await be.get("slack/outbound", params={"revision": revision})
    if response.status_code == 204:
        return
    if response.status_code != 200:
        raise InvalidJob
    job = response.json()
    if "email" not in job:
        # Explicit admin text sends have no offered skills.
        job.setdefault("skills", [])
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job["id"]):
        raise InvalidJob
    try:
        tokens = job.get("callback_data", [])
        body = invitation_body(job["text"], job["skills"], tokens,
                               digest(be.headers["X-Jarvis-Config-Id"]))
        channel = await prepare_invitation(be, slack, cfg, job)
    except httpx.TimeoutException:
        raise
    except (InvalidJob, KeyError, TypeError, ValueError, AttributeError, httpx.HTTPError):
        # No message submission was attempted.
        if "email" in job:
            await report_invitation(be, job["id"], revision, "failure")
        raise

    # Never replay a submission or infer its outcome from a transport error.
    sent = await send(slack, dict(channel=channel, **body))
    if 400 <= sent.status_code < 500 and sent.status_code != 408:
        accepted = False
    else:
        sent.raise_for_status()
        receipt = sent.json()
        accepted = receipt["ok"]
        if accepted is True:
            if receipt.get("channel") != channel:
                raise InvalidJob
            timestamp(receipt["ts"])
            if tokens:
                binding = dict(revision=revision, channel_id=channel, message_id=receipt["ts"],
                               callback_data=tokens)
                bound = await be.post("slack/buttons/bind", json=binding)
                if bound.status_code != 204:
                    raise InvalidJob
        elif (accepted is not False or not isinstance(receipt.get("error"), str)
              or receipt["error"] in ("", "request_timeout", "internal_error", "fatal_error")):
            raise InvalidJob
    if "email" in job:
        await report_invitation(be, job["id"], revision, "success" if accepted else "failure")
    if not accepted:
        raise InvalidJob


async def report_invitation(be, job_id, revision, status):
    response = await be.post(f"slack/outbound/{job_id}/result",
                             json=dict(revision=revision, status=status))
    response.raise_for_status()


async def prepare_invitation(be, slack, cfg, job):
    recipient = resolve_recipient(cfg, job)
    channel = await open_dm(slack, recipient)
    mapped = await be.post(f"slack/outbound/{job['id']}",
                           json=dict(revision=cfg["revision"], channel_id=channel, recipient=recipient))
    if mapped.status_code != 204:
        raise InvalidJob
    return channel
