"""Keep existing issuer-specific LibreChat database names across upgrades."""
import hashlib
import json
import os
from urllib.parse import urlsplit

issuer = os.environ["JARVIS_ISSUER"]
url = urlsplit(issuer)
if (url.scheme not in ("http", "https") or not url.hostname
        or url.username is not None or url.port == 0 or "#" in issuer
        or "\\" in issuer or any(c.isspace() or ord(c) < 32 for c in issuer)):
    raise SystemExit("Invalid OIDC issuer URL")

if issuer == "https://oidcmock.dev":
    print("librechat_mock")
else:
    key = hashlib.sha256(json.dumps([issuer]).encode()).hexdigest()[:32]
    print("librechat_" + key)
