"""Compose the ordered welcome and submit it once as the service mailbox."""
from html import escape

from messages import multipart, render, valid_link
from skills.mailbox import mailbox
from smtp_adapter import send_message


def invitation(job):
    sender = mailbox(job["username"])
    recipient = mailbox(job["recipient"])
    if not job["subject"].isprintable():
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
    return multipart(sender, recipient, job["subject"], "\n\n".join(plain), "\n".join(html))


def deliver(job, password, context):
    message = invitation(job)
    send_message(job["smtp_host"], job["smtp_port"], job["username"], password,
                 job["recipient"], message, context)
