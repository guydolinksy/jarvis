"""Private workflow host transport."""
from transport import exchange


def backend_request(url, body=None, *, expected_status=None, config_id=None):
    headers = {"X-Jarvis-Config-Id": config_id} if config_id is not None else {}
    return exchange(url, body, headers, expected_status)
