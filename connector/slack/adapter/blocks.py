"""Encode Slack rich text, action blocks and message edits."""
import re
from urllib.parse import urlsplit

from .web import InvalidJob, digest


SKILL_LINK = re.compile(
    r'(?<![!\\])\[([^\[\]\r\n]+)\]\((https?://(?:[^\s<>()\\|"`\x00-\x1f\x7f]|\([^\s<>()\\|"`\x00-\x1f\x7f]*\))+)\)',
    re.IGNORECASE,
)


ACTION = "jarvis.skill."
BUTTON_TOKEN = re.compile(r"[A-Za-z0-9_-]{44}")


def action_blocks(route, buttons):
    elements = []
    seen = set()
    for button in buttons:
        name, token = button["text"], button["callback_data"]
        if (not isinstance(name, str) or not name.strip()
                or not BUTTON_TOKEN.fullmatch(token) or token in seen):
            raise InvalidJob
        seen.add(token)
        label = " ".join(name.splitlines()).strip()
        if len(label) > 75:
            label = label[:74] + "…"
        elements.append(dict(type="button", text=dict(type="plain_text", text=label, emoji=False),
                             action_id=ACTION + route + "." + digest(token), value=token))
    if len(elements) > 49 * 25:
        raise InvalidJob
    return [dict(type="actions", elements=elements[i:i + 25]) for i in range(0, len(elements), 25)]


def invitation_body(text, skills, tokens, route):
    if not isinstance(text, str) or not isinstance(skills, list):
        raise InvalidJob
    # Keep all author-supplied prose in literal text elements, including Slack
    # mention syntax. Only a validated skill link creates a rich text link.
    elements = []

    def literal(value):
        if value:
            elements.append(dict(type="text", text=value))

    if text.strip():
        literal(text)
    for skill in skills:
        if not isinstance(skill, dict):
            raise InvalidJob
        name, message = skill["name"], skill["message"]
        if not all(isinstance(part, str) and part.strip() for part in (name, message)):
            raise InvalidJob
        name, message = (" ".join(part.strip().splitlines()) for part in (name, message))
        literal(("\n" if elements else "") + f"{name} - ")
        start = 0
        for match in SKILL_LINK.finditer(message):
            label, url = match.groups()
            try:
                target = urlsplit(url)
                if not label.strip() or not target.hostname or target.username is not None:
                    continue
                _ = target.port  # Reject malformed or out-of-range ports.
            except ValueError:
                continue
            literal(message[start:match.start()])
            elements.append(dict(type="link", url=url, text=label))
            start = match.end()
        literal(message[start:])
    if not elements:
        raise InvalidJob
    fallback = "".join(e["text"] if e["type"] == "text" else f'{e["text"]} ({e["url"]})'
                       for e in elements)
    body = dict(text=fallback.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                mrkdwn=False, parse="none", link_names=False, unfurl_links=False, unfurl_media=False)
    if not isinstance(tokens, list) or len(tokens) != len(skills):
        raise InvalidJob
    if tokens or any(e["type"] == "link" for e in elements):
        section = dict(type="rich_text_section", elements=elements)
        body["blocks"] = [dict(type="rich_text", elements=[section])]
    if tokens:
        if not route:
            raise InvalidJob
        buttons = [dict(text=skill["name"], callback_data=token)
                   for skill, token in zip(skills, tokens, strict=True)]
        body["blocks"].extend(action_blocks(route, buttons))
    return body


async def edit_buttons(slack, route, channel, ts, post, buttons):
    content = [dict(type="rich_text", elements=b["elements"]) for b in post["blocks"]
               if b["type"] == "rich_text"]
    body = dict(channel=channel, ts=ts, text=post["text"],
                blocks=content + action_blocks(route, buttons), mrkdwn=False, parse="none",
                unfurl_links=False, unfurl_media=False)
    response = await slack.post("chat.update", json=body)
    response.raise_for_status()
    result = response.json()
    if (result.get("ok") is not True or result["channel"] != body["channel"]
            or result["ts"] != body["ts"]):
        raise InvalidJob
