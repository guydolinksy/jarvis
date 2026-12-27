"""Validate the complete welcome and pair each offered skill with its action."""
import re
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from bot import BUTTONS_PER_POST, keyboard
from skills.buttons.scripts.workflow import ACTION
from skills.delivery.scripts.workflow import Message, submit


class OnboardingSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    message: str


# Only recognize inline web links. Keep all other text outside any parse mode.
SKILL_LINK = re.compile(
    r"(?<![!\\])\[((?:[^\[\]\\]|\\[\[\]\\])+)\]"
    r'\((https?://(?:[^\s()<>\\"]|\([^\s()<>\\"]*\))+)\)', re.I | re.ASCII)


def web_link(url):
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return False
    try:
        parsed = urlsplit(url)
        return bool(parsed.hostname and parsed.username is None and parsed.port != 0)
    except ValueError:
        return False


def onboarding_text(text: str, skills: list[OnboardingSkill]):
    parts, links = [], []
    offset = 0

    def append(value):
        nonlocal offset
        parts.append(value)
        offset += len(value.encode("utf-16-le")) // 2

    if text.strip():
        append(text)
    for skill in skills:
        name = " ".join(skill.name.splitlines()).strip()
        message = " ".join(skill.message.splitlines()).strip()
        if not name or not message:
            raise ValueError
        if parts:
            append("\n")
        append(f"{name} - ")
        previous = 0
        for match in SKILL_LINK.finditer(message):
            label = re.sub(r"\\([\[\]\\])", r"\1", match[1]).strip()
            url = match[2]
            if not label or len(label.encode("utf-16-le")) > 8192 or not web_link(url):
                continue
            append(message[previous:match.start()])
            start = offset
            append(label)
            links.append(dict(type="text_link", offset=start, length=offset - start, url=url))
            previous = match.end()
        append(message[previous:])
    if not parts:
        raise ValueError
    return "".join(parts), links


class Onboarding(Message):
    skills: list[OnboardingSkill]
    callback_data: list[str]


def onboarding_sections(data):
    buttons = [dict(text=skill.name, callback_data=token)
               for skill, token in zip(data.skills, data.callback_data, strict=True)]
    if (len(set(data.callback_data)) != len(data.callback_data)
            or any(not ACTION.fullmatch(token) for token in data.callback_data)):
        raise ValueError
    # Validate every batch before submitting the first welcome.
    sections = []
    for start in range(0, len(buttons), BUTTONS_PER_POST):
        end = start + BUTTONS_PER_POST
        body, links = onboarding_text(data.text if start == 0 else "", data.skills[start:end])
        sections.append((body, links, keyboard(buttons[start:end])))
    if not sections:
        sections.append((*onboarding_text(data.text, []), None))
    return sections


async def welcome(worker, payload):
    data = Onboarding.model_validate(payload)
    return await submit(worker, data.recipient, data.instance, data.account, onboarding_sections(data))
