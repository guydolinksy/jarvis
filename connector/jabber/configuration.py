"""Configuration snapshots scoped by the host's per-account API client."""
import re

from slixmpp import JID


async def settings(api):
    response = await api.get("/api/v1/internal/jabber")
    response.raise_for_status()
    return validate_settings(response.json())


def validate_settings(config):
    if config.get("instance") != config["host"].lower():
        raise ValueError()
    if not config.get("revision"):
        raise ValueError()
    if "poll_interval_seconds" not in config:
        error = "Jabber settings missing required poll_interval_seconds."
        print(error, flush=True)
        raise ValueError(error)
    interval = config["poll_interval_seconds"]
    if type(interval) is not int or not 1 <= interval <= 120:
        error = "Jabber poll_interval_seconds must be an integer from 1 to 120."
        print(error, flush=True)
        raise ValueError(error)
    mode = config.setdefault("xmpp_transport", "starttls")
    port = config.setdefault("xmpp_port", 5222)
    if (mode not in ("starttls", "direct_tls", "plaintext")
            or type(port) is not int or not 1 <= port <= 65535):
        raise ValueError()
    search = config.get("search_jid") or ""
    if not isinstance(search, str):
        raise ValueError()
    search = search.lower()
    if search and JID(search).domain != search:
        raise ValueError()
    config["search_jid"] = search
    domains = config.get("muc_domains", [])
    if not isinstance(domains, list) or any(
        not isinstance(domain, str) or len(domain) > 253
        or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                   for label in domain.split("."))
        for domain in domains + ([search] if search else [])
    ):
        raise ValueError()
    config["muc_domains"] = frozenset(domain.lower() for domain in domains)
    credential_id = config.get("credential_id")
    if not isinstance(credential_id, str) or not credential_id.strip() or "password" in config:
        raise ValueError()
    return config


def same_config(a, b):
    # Directory timing can change without invalidating the session or pending sends.
    return all(a.get(k) == b.get(k) for k in ("revision", "directory", "jid", "host", "instance", "credential_id",
                                               "allowed_senders", "muc_domains", "search_jid",
                                               "sender_since", "receive_since", "xmpp_transport", "xmpp_port"))
