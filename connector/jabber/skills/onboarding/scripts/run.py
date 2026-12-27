"""Render a single private welcome for the verified directory recipient."""
import re
from urllib.parse import urlsplit

from skills.service_message.scripts.run import Payload, submit
from transport import xhtml


class OnboardingSkill(Payload):
    name: str
    message: str


class Onboarding(Payload):
    email: str
    text: str
    skills: list[OnboardingSkill]
    skill_urls: list[str] | None = None
    instance: str
    account: str


SKILL_LINK = re.compile(
    r'(?<![!\\])\[([^\[\]\r\n]+)\]\((https?://(?:[^\s()<>"\\]|\([^\s()<>"\\]*\))+)\)',
    re.IGNORECASE,
)


def valid_skill_url(url: str) -> bool:
    if re.search(r'[\s\x00-\x1f\x7f<>"\\\ufffe\uffff]', url):
        return False
    try:
        target = urlsplit(url)
        return (target.scheme in {"http", "https"} and bool(target.hostname)
                and target.username is None and target.port != 0)
    except ValueError:
        return False


def render_skill(name, message, action_url):
    fragments = [(name, action_url), (" - ", None)]
    plain = [name, " - "]
    start = 0
    for match in SKILL_LINK.finditer(message):
        label, url = match.groups()
        if not label.strip() or not valid_skill_url(url):
            continue
        before = message[start:match.start()]
        plain.extend((before, label, " - ", url))
        fragments.extend(((before, None), (label, url)))
        start = match.end()
    fragments.append((message[start:], None))
    plain.append(message[start:])
    return "".join(plain), fragments


async def onboarding(worker, payload: Onboarding) -> dict[str, str]:
    """Submit one backend-authorized invitation to a matched directory recipient."""
    text = payload.text
    lines = [text] if text.strip() else []
    paragraphs = [[(text, None)]] if lines else []
    urls = payload.skill_urls
    if urls is not None and len(urls) != len(payload.skills):
        return {"status": "failure"}
    for index, skill in enumerate(payload.skills):
        url = urls[index] if urls is not None else None
        name = " ".join(skill.name.splitlines()).strip()
        message = " ".join(skill.message.splitlines()).strip()
        if not name or not message or (url is not None and not valid_skill_url(url)):
            return {"status": "failure"}
        line, fragments = render_skill(name, message, url)
        lines.append(line)
        paragraphs.append(fragments)
    if not lines:
        return {"status": "failure"}
    rich = xhtml(paragraphs)
    return await submit(worker, None, "\n".join(lines), "onboarding",
                        payload.email, payload.instance, payload.account, rich,
                        include_route=bool(urls))
