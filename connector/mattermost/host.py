"""Reconcile account revisions, resolve grants and run independent loops."""
from concurrent.futures import CancelledError
import re
from threading import Event, Lock, Thread
import time
from urllib.error import HTTPError

from jarvis_common.sessions import service_credential

from backend import backend_request
from skills.directory.scripts.directory import configuration
from skills.inbound.scripts.inbound import receive, refresh_groups
from skills.onboarding.scripts.onboarding import onboard
from skills.replies.scripts.replies import send_reply
from transport import Session, cancel_event


class Service:
    """One configuration's backend client and independent polling state."""

    def __init__(self, endpoint, config_id, revision, actions):
        self.endpoint = endpoint
        self.actions = actions
        self.config_id = config_id
        self.revision = revision
        self.stop = Event()
        self.discovery_lock = Lock()
        self.identity_lock = Lock()
        self.account_lock = Lock()
        self.identity_cache = None
        self.accepted_bindings = {}
        self.threads = []

    def __call__(self, path, body=None, *, expected_status=None):
        response = backend_request(self.endpoint + path, body,
                                   expected_status=expected_status, config_id=self.config_id)
        if path in ("", "/identities"):
            if response.get("config_id", self.config_id) != self.config_id:
                raise ValueError("Wrong Mattermost configuration")
            token = service_credential("mattermost", response["credential_id"])
            response["session"] = Session(response["base_url"], token)
        return response

    def start(self):
        # A history replay must not starve membership refresh or invitations.
        for action, interval in ((onboard, 10), (refresh_groups, 60), (receive, 10), (send_reply, 3)):
            thread = Thread(target=self.loop, args=(action, interval), daemon=True)
            thread.start()
            self.threads.append(thread)

    def loop(self, action, interval):
        cancel_event.set(self.stop)
        while not self.stop.is_set():
            try:
                action(self, configuration(self))
            except CancelledError:
                return
            except HTTPError as error:
                print("Service HTTP", error.code)
            except Exception as error:
                print("Service failed", type(error).__name__)
            self.stop.wait(interval)


def list_configs(endpoint):
    rows = backend_request(endpoint + "/configs")["configs"]
    if not isinstance(rows, list):
        raise ValueError("Incomplete Mattermost configuration list")
    configured = {}
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            print("Invalid Mattermost configuration entry")
            continue
        key, revision = row.get("config_id"), row.get("revision")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
            print("Invalid Mattermost configuration ID")
            continue
        if key in seen or not isinstance(revision, str) or not revision.strip():
            configured.pop(key, None)
            print("Ambiguous or invalid Mattermost configuration")
        else:
            configured[key] = revision
        seen.add(key)
    return configured


def poll(jarvis, services, actions):
    endpoint = jarvis + "/api/v1/internal/mattermost"

    while True:
        try:
            configured = list_configs(endpoint)
        except Exception as error:
            print("Configuration discovery failed", type(error).__name__)
            configured = {}

        for key, service in list(services.items()):
            if configured.get(key) != service.revision or service.stop.is_set():
                service.stop.set()
                # Drain in-flight requests without blocking unrelated accounts.
                if not any(thread.is_alive() for thread in service.threads):
                    del services[key]
        for key, revision in configured.items():
            if key not in services:
                service = Service(endpoint, key, revision, actions)
                services[key] = service
                try:
                    service.start()
                except RuntimeError:
                    service.stop.set()
                    print("Mattermost polling thread unavailable")
        time.sleep(10)
