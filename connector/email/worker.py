"""Independent Jarvis queues for inbox mining and one-shot email delivery."""
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import imaplib
import json
import os
import re
import ssl
from threading import Thread
import time
from urllib.parse import urlsplit

from jarvis_common.personal import start_personal_server
from jarvis_common.sessions import claim_credentials

from skills.inbox_sync.scripts.sync import sync
from skills.personal_send.scripts.submit import send_authorized
from skills.service_inbox.scripts.receive import receive
from skills.service_delivery.scripts.deliver import deliver
from transport import trust


class BackendError(Exception):
    def __init__(self, status):
        self.status = status


def backend():
    url = urlsplit(os.environ["JARVIS_URL"])
    if (url.scheme != "http" or not url.hostname or url.username is not None
            or url.port == 0 or url.path.strip("/") or url.query or url.fragment):
        raise ValueError("Invalid Jarvis origin")

    def post(path, body):
        with closing(HTTPConnection(url.hostname, url.port, timeout=20)) as connection:
            connection.request("POST", "/api/v1/workers/email/" + path, json.dumps(body).encode(),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status == 204:
                return None
            if response.status != 200 or not path.endswith("claim"):
                raise BackendError(response.status)
            data = response.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                raise ValueError("Oversized lease")
            return json.loads(data)

    return post


def outbound_job(job, update, context):
    success = False
    try:
        deliver(job, claim_credentials("email", job)["password"], context)
        success = True
    except Exception as error:
        print("Email delivery did not complete cleanly", type(error).__name__)
    # Never resubmit SMTP DATA, even if reporting the result fails.
    update("result", success=success)


def service_inbox_job(job, update, context):
    if any(not isinstance(job.get(key), str) or not job[key].strip() for key in ("user_id", "config_id")):
        raise ValueError("Missing service mailbox binding")
    password = claim_credentials("email", job)["password"]
    receive(job["config"], job["checkpoint"], password, update, context)


def inbox_job(job, update, context):
    try:
        if "user_id" not in job:
            raise ValueError("Missing inbox owner")
        password = claim_credentials("email", job)["password"]
        sync(job["config"], job["checkpoint"], password, update, context)
    except BackendError as error:
        if error.status == 409:
            return
        retryable = error.status in (408, 425, 429) or error.status >= 500
    except Exception as error:
        print("Inbox sync failed", type(error).__name__)
        retryable = isinstance(error, (OSError, HTTPException, imaplib.IMAP4.abort)) and not isinstance(
            error, ssl.SSLCertVerificationError)
    else:
        update("finish", success=True)
        return
    update("finish", success=False, retryable=retryable)


def process(post, prefix, handler, context):
    job = post(prefix + "claim", {})
    if job is None:
        return False
    identifier = job["job_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", identifier) or not job["lease"]:
        raise ValueError("Invalid job lease")

    def update(action, **fields):
        post(f"{prefix}{identifier}/{action}", {"lease": job["lease"], **fields})

    handler(job, update, context)
    return True


def poll(post, prefix, handler, context):
    while True:
        try:
            if process(post, prefix, handler, context):
                continue
        except Exception as error:
            print("Email worker request failed", handler.__name__, type(error).__name__,
                  getattr(error, "status", ""))
        time.sleep(5)


if __name__ == "__main__":
    tls = trust()
    api = backend()
    start_personal_server("email", lambda payload: send_authorized(payload, tls, "me"),
                          service_handler=lambda payload: send_authorized(payload, tls, "assistant"))
    Thread(target=poll, args=(api, "inbox/", service_inbox_job, tls), daemon=True).start()
    Thread(target=poll, args=(api, "", inbox_job, tls), daemon=True).start()
    poll(api, "outbound/", outbound_job, tls)
