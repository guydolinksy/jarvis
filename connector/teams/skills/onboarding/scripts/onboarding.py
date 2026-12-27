"""Validate, render and deliver a single ordered welcome."""
import re
from html import escape
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from backend import validate_origin
from skills.service.scripts.service import submit


class OnboardingSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    message: str


SKILL_LINK = re.compile(
    r'(?<![!\\])\[([^\[\]\r\n]+)\]\('
    r'(https?://(?:[^\s()<>"\\\x00-\x1f\x7f]|\([^\s()<>"\\\x00-\x1f\x7f]*\))+)\)',
    re.IGNORECASE,
)


def skill_anchor(label: str, url: str) -> str:
    if re.search(r'[\s<>"\\\x00-\x1f\x7f]', url):
        raise ValueError
    parts = urlsplit(url)
    validate_origin(f"{parts.scheme}://{parts.netloc}", "https?")
    return f'<a href="{escape(url)}">{escape(label)}</a>'


def skill_html(message: str) -> str | None:
    fragments = []
    start = 0
    for match in SKILL_LINK.finditer(message):
        label, url = match.groups()
        if not label.strip():
            continue
        try:
            anchor = skill_anchor(label, url)
        except ValueError:
            continue
        fragments.append(escape(message[start:match.start()]))
        fragments.append(anchor)
        start = match.end()
    if not fragments:
        return None
    fragments.append(escape(message[start:]))
    return "".join(fragments)


def onboarding_text(text: str, skills: list[OnboardingSkill],
                    skill_urls: list[str] | None = None) -> tuple[str, bool]:
    if skill_urls is not None and len(skill_urls) != len(skills):
        raise ValueError
    lines = [text] if text.strip() else []
    linked_lines = {}
    for index, skill in enumerate(skills):
        name = " ".join(skill.name.splitlines()).strip()
        message = " ".join(skill.message.splitlines()).strip()
        if not name or not message:
            raise ValueError
        rendered = skill_html(message)
        if skill_urls is not None or rendered is not None:
            label = skill_anchor(name, skill_urls[index]) if skill_urls is not None else escape(name)
            linked_lines[len(lines)] = f"{label} - {rendered or escape(message)}"
        lines.append(f"{name} - {message}")
    if not lines:
        raise ValueError
    if not linked_lines:
        return "\n".join(lines), False
    html_lines = [
        linked_lines[i] if i in linked_lines else escape(line)
        for i, line in enumerate(lines)
    ]
    return re.sub(r"\r\n?|\n", "<br>", "\n".join(html_lines)), True


class Onboarding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    email: str
    text: str
    instance: str
    account: str
    skills: list[OnboardingSkill]
    skill_urls: list[str] | None = None


async def invite(worker, body):
    invitation = Onboarding.model_validate_json(body)
    content, rich_text = onboarding_text(invitation.text, invitation.skills, invitation.skill_urls)
    receipt = await submit(worker, invitation.email, content, "onboarding",
                           (invitation.instance, invitation.account), rich_text=rich_text)
    return receipt if invitation.skill_urls else {}
