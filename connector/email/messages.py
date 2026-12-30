"""Convert mail to searchable text and render safe HTML fragments."""
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate
from html import escape
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag in {"head", "script", "style", "template"}:
            self.hidden += 1
        if tag in {"br", "p", "div", "li", "tr"}:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in {"head", "script", "style", "template"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.chunks.append(data)


def parse_mail(raw):
    parts = 0

    def limited_message(**kwargs):
        nonlocal parts
        parts += 1
        if parts > 128:
            raise ValueError("Too many MIME parts")
        return EmailMessage(**kwargs)

    message = BytesParser(_class=limited_message, policy=policy.default).parsebytes(raw)

    part = message.get_body(preferencelist=("plain", "html"))
    body = ""
    if part and not part.get_filename():
        payload = part.get_payload(decode=True) or b""
        try:
            body = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except (LookupError, UnicodeError, ValueError):
            body = payload.decode("utf-8", errors="replace")
        if part.get_content_type() == "text/html":
            parser = VisibleText()
            parser.feed(body)
            parser.close()
            body = "".join(parser.chunks)
    return message, body


def extract(raw):
    message, body = parse_mail(raw)
    headers = {key: str(message.get(key, ""))[:2048] for key in ("Subject", "From", "Date", "Message-ID")}
    return headers, (headers["Subject"] + "\n" + body).strip()[:100_000]


LINK = re.compile(r"\[([^\]\r\n]{1,1024})\]\((https?://[^\s<>()\\]+)\)")


def valid_link(url):
    if not isinstance(url, str) or not url.isprintable() or re.search(r"[\s<>\\]", url):
        return False
    try:
        parsed = urlsplit(url)
        return (parsed.scheme in {"http", "https"} and bool(parsed.hostname)
                and parsed.username is None and parsed.port != 0)
    except ValueError:
        return False


def render(text):
    chunks = []
    start = 0
    for match in LINK.finditer(text):
        label, url = match.groups()
        if not valid_link(url):
            continue
        chunks.extend((escape(text[start:match.start()]), f'<a href="{escape(url)}">{escape(label)}</a>'))
        start = match.end()
    chunks.append(escape(text[start:]))
    return "".join(chunks).replace("\n", "<br>\n")


def multipart(sender, recipient, subject, plain, html, message_id, parent, references):
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = sender
    message["To"] = recipient
    if subject is not None:
        message["Subject"] = subject
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = message_id
    if parent:
        message["In-Reply-To"] = parent
        message["Auto-Submitted"] = "auto-replied"
    if references:
        message["References"] = " ".join(references)
    message.set_content(plain, cte="quoted-printable")
    message.add_alternative(html, subtype="html", cte="quoted-printable")
    # Preserve long RFC identifiers without encoded-word substitution.
    message.policy = policy.SMTP.clone(max_line_length=998)
    return message
