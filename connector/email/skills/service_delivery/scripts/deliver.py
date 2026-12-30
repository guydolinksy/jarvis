"""Compose the ordered welcome and submit it once as the service mailbox."""
from html import escape

from messages import multipart, render, valid_link
from skills.mailbox import mailbox, checked_id, checked_references
from smtp_adapter import send_message


def invitation(job):
    sender = mailbox(job["username"])
    recipient = mailbox(job["recipient"])
    message_id = checked_id(job["message_id"])
    parent = job.get("in_reply_to")
    if parent is not None:
        checked_id(parent)
    references = checked_references(job.get("references", []))
    subject = job.get("subject")
    if subject is not None and (not isinstance(subject, str) or not subject.isprintable() or len(subject) > 998):
        raise ValueError("Invalid subject")
    plain = [job["text"]]
    html = ["<p>" + render(job["text"]) + "</p>"]
    skills = job["skills"]
    urls = job.get("skill_urls")
    if not isinstance(urls, list) or len(urls) != len(skills):
        urls = [None] * len(skills)
    for skill, url in zip(skills, urls):
        name, message = skill["name"], skill["message"]
        plain.append(name + "\n" + message)
        label = f'<a href="{escape(url)}">{escape(name)}</a>' if valid_link(url) else render(name)
        html.append(f"<p><strong>{label}</strong><br>{render(message)}</p>")
    return multipart(sender, recipient, subject, "\n\n".join(plain), "\n".join(html),
                     message_id, parent, references)


def deliver(job, password, context):
    message = invitation(job)
    send_message(job["smtp_host"], job["smtp_port"], job["username"], password,
                 job["recipient"], message, context)
