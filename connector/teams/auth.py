"""Single-account web authorization. Interactive challenges are terminal."""
import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit

LOGIN = "https://login.microsoftonline.com"
WEB = "https://teams.cloud.microsoft"
CALLBACK = WEB + "/v2"
CLIENT = "5e3ce6c0-2b1f-4285-8d4b-75ee78787346"
OAUTH = LOGIN + "/organizations/oauth2/v2.0/"
USERS = "https://api.spaces.skype.com"
CHATS = "https://ic3.teams.office.com"
ROSTER = "https://chatsvcagg.teams.microsoft.com"


class InteractionRequired(Exception):
    pass


class LoginForm(HTMLParser):
    """Accept a single password/username form. Reject additional interactive inputs."""

    def __init__(self):
        super().__init__()
        self.action = None
        self.fields = {}
        self.inside = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            if self.action is not None or attrs.get("method", "").lower() != "post":
                raise InteractionRequired
            self.action = attrs.get("action", "")
            self.inside = True
        elif self.inside and tag == "input":
            name = attrs.get("name")
            kind = attrs.get("type", "text").lower()
            if kind == "submit":
                return
            if not name or name in self.fields:
                raise InteractionRequired
            if kind == "hidden":
                self.fields[name] = attrs.get("value", "")
            elif (name in ("login", "loginfmt") and kind in ("email", "text")) or (
                    name == "passwd" and kind == "password"):
                self.fields[name] = None
            else:
                raise InteractionRequired

    def handle_endtag(self, tag):
        if tag == "form":
            self.inside = False


def sign_in_form(page):
    form = LoginForm()
    markers = list(re.finditer(r"\$Config\s*=\s*", page))
    if not markers:
        form.feed(page)
        form.close()
        return form
    if len(markers) != 1:
        raise InteractionRequired
    # Read data only. Never evaluate script, follow a skip link or submit an interrupt.
    try:
        config, _ = json.JSONDecoder().raw_decode(page, markers[0].end())
        if (config["pgid"] != "ConvergedSignIn" or config.get("arrUserProofs")
                or config.get("sErrorCode") not in (None, "", "0", "50058")
                or config.get("iErrorCode") not in (None, 0, 50058)
                or config.get("fIsPasswordless") or config.get("fShowCaptcha")):
            raise InteractionRequired
        form.action = config["urlPost"]
        form.fields = dict(ctx=config["sCtx"], flowToken=config["sFT"], canary=config["canary"],
                           client_id=CLIENT)
        if not all(isinstance(v, str) and v for v in [form.action, *form.fields.values()]):
            raise InteractionRequired
        form.fields.update(login=None, loginfmt=None, passwd=None)
    except (KeyError, TypeError, ValueError):
        raise InteractionRequired from None
    return form


def login_url(base, path):
    target = urljoin(str(base), path)
    parts = urlsplit(target)
    if parts.scheme != "https" or parts.netloc != "login.microsoftonline.com" or parts.fragment:
        raise InteractionRequired
    return target


def scope(resource):
    return resource + "/.default openid profile offline_access"


class Session:
    def __init__(self, http):
        self.http = http
        self.refresh = None
        self.cache = {}
        self.lock = asyncio.Lock()
        self.blocked = False

    async def login(self, username, password):
        state = secrets.token_urlsafe(32)
        self.nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode()).digest()
        response = await self.http.get(OAUTH + "authorize", params=dict(
            client_id=CLIENT, redirect_uri=CALLBACK, response_mode="fragment",
            response_type="code", scope=scope(USERS), login_hint=username, state=state, nonce=self.nonce,
            code_challenge=base64.urlsafe_b64encode(digest).decode().rstrip("="),
            code_challenge_method="S256"))
        submitted = set()
        for _ in range(8):
            if response.status_code in (302, 303):
                target = urljoin(str(response.url), response.headers["location"])
                if target.partition("#")[0] == CALLBACK:
                    fields = parse_qs(urlsplit(target).fragment)
                    if ("error" in fields or fields.get("state") != [state]
                            or len(fields.get("code", [])) != 1 or "passwd" not in submitted):
                        raise InteractionRequired
                    await self.exchange(USERS, grant_type="authorization_code",
                                        code=fields["code"][0], code_verifier=verifier,
                                        redirect_uri=CALLBACK)
                    return
                response = await self.http.get(login_url(response.url, target))
                continue
            if response.status_code != 200:
                raise InteractionRequired
            form = sign_in_form(response.text)
            inputs = {k for k, v in form.fields.items() if v is None}
            if (not form.action or form.inside or not inputs or inputs & submitted
                    or "passwd" in submitted):
                raise InteractionRequired
            action = login_url(response.url, form.action)
            if not re.fullmatch(r"/[a-zA-Z0-9.-]+/login", urlsplit(action).path):
                raise InteractionRequired
            submitted.update(inputs)
            for key in inputs:
                form.fields[key] = password if key == "passwd" else username
            response = await self.http.post(action, data=form.fields)
        raise InteractionRequired

    async def exchange(self, resource, **grant):
        reply = await self.http.post(OAUTH + "token", headers={"Origin": WEB},
                                     data=dict(client_id=CLIENT, scope=scope(resource), **grant))
        if reply.status_code in (400, 401, 403):
            self.blocked = True
            raise InteractionRequired
        body = reply.raise_for_status().json()
        if grant["grant_type"] == "authorization_code":
            # ID token comes directly from the fixed TLS token endpoint.
            claims = json.loads(base64.urlsafe_b64decode(body["id_token"].split(".")[1] + "==="))
            if (claims["aud"] != CLIENT or claims["nonce"] != self.nonce or claims["exp"] <= time.time()
                    or claims["iss"] != LOGIN + "/" + claims["tid"] + "/v2.0"):
                raise InteractionRequired
            self.owner = "8:orgid:" + claims["oid"].lower()
            self.tenant = claims["tid"].lower()
        self.refresh = body.get("refresh_token", self.refresh)
        if not self.refresh or body["token_type"].lower() != "bearer":
            raise InteractionRequired
        self.cache[resource] = (body["access_token"], time.monotonic() + int(body["expires_in"]) - 90)

    async def token(self, resource):
        async with self.lock:
            if self.blocked:
                raise InteractionRequired
            if self.cache.get(resource, (None, 0))[1] <= time.monotonic():
                await self.exchange(resource, grant_type="refresh_token", refresh_token=self.refresh)
            return self.cache[resource][0]
