"""Native Mattermost Markdown and interactive attachment formatting."""
import re
from urllib.parse import urlsplit

LINK = re.compile(
    r"(?<![!\\])\[([^\[\]\r\n]+)\]\((https?://[^\s<>\\()]+(?:\([^\s<>\\()]*\)[^\s<>\\()]*)*)\)",
    re.IGNORECASE,
)


def literal(value):
    value = " ".join(value.splitlines())
    value = re.sub(r"(?<![\w.])@(?=[\w-])", "@\u200b", value)
    return re.sub(r"([\\*\x60~\[\]<>])", r"\\\1", value)


def skill_message(value):
    parts = []
    start = 0
    for match in LINK.finditer(value):
        label, target = match.groups()
        try:
            parsed = urlsplit(target)
            if not label.strip() or not parsed.hostname or parsed.username is not None or parsed.port == 0:
                continue
        except ValueError:
            continue
        if re.search(r"[\x00-\x1f\x7f]", target):
            continue
        parts.append(literal(value[start:match.start()]))
        target = target.replace("(", "%28").replace(")", "%29").replace("@", "%40")
        parts.append(f"[{literal(label)}]({target})")
        start = match.end()
    parts.append(literal(value[start:]))
    return "".join(parts)


def invitation(text, skills, channel, url, tokens):
    if not isinstance(text, str) or not (text.strip() or skills):
        raise ValueError("Empty onboarding invitation")
    body = dict(channel_id=channel, message=text)
    if not skills:
        return body
    lines, buttons = [], []
    for skill, token in zip(skills, tokens, strict=True):
        name, message = skill["name"], skill["message"]
        if not isinstance(name, str) or not name.strip() or not isinstance(message, str):
            raise ValueError("Invalid onboarding skill")
        lines.append(f"- {literal(name)} - {skill_message(message)}")
        buttons.append(dict(id=f"skill{len(buttons)}", type="button", name=name,
                            integration=dict(url=url, context=dict(token=token))))
    body["message"] = (text.rstrip() + "\n\n" if text.strip() else "") + "\n".join(lines)
    body["props"] = dict(attachments=[dict(actions=buttons)])
    return body


def reply_body(channel, text, root):
    text = text.replace("@", "@\u200b")
    if len(text) > 16000:
        text = text[:15999] + "…"
    body = dict(channel_id=channel, message=text)
    if root:
        body["root_id"] = root
    return body
