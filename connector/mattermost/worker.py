"""Run Mattermost mining, service routing and explicit sends."""
import os
import re
import time
from urllib.error import HTTPError
from threading import Thread

from jarvis_common.personal import start_personal_server
from jarvis_common.sessions import claim_credentials

from backend import backend_request
from host import poll, service_send
from listener import listen
from skills.collection.scripts.collection import mine
from skills.personal.scripts.personal import send_as_user
from transport import Session, origin


def handle(api, job, endpoint):
    job_id = job["job_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
        raise ValueError("Invalid job ID")

    def update(action, **fields):
        api(f"/{job_id}/{action}", {"lease": job["lease"], **fields})

    try:
        token = claim_credentials("mattermost", job)["token"]
        mine(job, update, Session(job["config"]["base_url"], token))
    except HTTPError as error:
        if error.code == 409 and error.url.startswith(endpoint + "/"):
            return
        retry = error.code in (408, 425, 429) or error.code >= 500
    except (ValueError, TypeError, KeyError):
        retry = False
    except OSError:
        retry = True
    else:
        update("finish", success=True, retryable=False)
        return
    update("finish", success=False, retryable=retry)


def run():
    jarvis = origin(os.environ["JARVIS_URL"])
    endpoint = jarvis + "/api/v1/workers/mattermost"
    services = {}
    start_personal_server("mattermost", send_as_user,
                          service_handler=lambda payload: service_send(services, payload))
    actions = listen(services)
    Thread(target=poll, args=(jarvis, services, actions), daemon=True).start()

    def api(path, body):
        return backend_request(endpoint + path, body)

    while True:
        try:
            claimed = api("/claim", {})
            if claimed:
                try:
                    handle(api, claimed, endpoint)
                finally:
                    del claimed
                continue
        except Exception as error:
            print("Worker request failed", type(error).__name__, getattr(error, "code", ""))
        time.sleep(5)


if __name__ == "__main__":
    run()
