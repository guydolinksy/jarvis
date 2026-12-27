"""Authorize a single welcome and bind its native actions."""
from concurrent.futures import CancelledError
from secrets import token_urlsafe
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

from actions import invitation
from skills.callbacks.scripts.callbacks import digest
from skills.directory.scripts.directory import onboarding_target
from transport import cancel_event, identifier


def onboard(api, config):
    revision = config["revision"]
    job = api("/outbound?" + urlencode({"revision": revision}))
    if job is None:
        return
    path = "/outbound/" + quote(job["id"], safe="")

    def report(status):
        if "email" in job:
            # A retired worker may finish reporting its own claim, never send again.
            previous = cancel_event.set(None)
            try:
                api(path + "/result", dict(revision=revision, status=status), expected_status=204)
            finally:
                cancel_event.reset(previous)

    try:
        config, recipient, channel = onboarding_target(api, config, job)
        skills = job["skills"] if "email" in job else []
        if not isinstance(skills, list):
            raise ValueError("Expected an ordered list of onboarding skills")
        tokens = [token_urlsafe(32) for _ in skills]
        body = invitation(job["text"], skills, channel, api.actions.url, tokens)
        pending = [(digest(token), skill["name"]) for token, skill in zip(tokens, skills, strict=True)]
    except Exception:
        # Even a missing or ambiguous account has a claimed job. No post was attempted.
        report("failure")
        raise

    # Refreshing identities can advance the route revision after the claim.
    grant = dict(revision=revision, channel_id=channel, recipient=recipient)
    if "email" in job and config["revision"] != revision:
        grant["refreshed_revision"] = config["revision"]
    # A stale or rejected grant must not update a newer invitation.
    try:
        api(path, grant, expected_status=204)
    except CancelledError:
        report("failure")
        raise
    try:
        post = config["session"].publish(body)
    except CancelledError:
        # Transport cancellation happens before the request leaves the worker.
        report("failure")
        raise
    except HTTPError as error:
        if 400 <= error.code < 500 and error.code != 408:
            report("failure")
        raise
    # Ambiguous responses stay initiated. Never repeat the platform write.
    identifier(post["id"])
    if (post["channel_id"] != channel or post["user_id"] != config["user_id"]
            or post["message"] != body["message"] or post.get("delete_at") != 0):
        raise ValueError("Unconfirmed onboarding post")
    api.actions.save(pending, api, config, recipient, post)
    report("success")
