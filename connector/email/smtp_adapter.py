"""Local SMTP sessions and envelope operations over implicit TLS."""
from contextlib import closing, suppress
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from smtplib import SMTPAuthenticationError, SMTPDataError, quoteaddr

from transport import PersonalSender, Sender


def send_message(host, port, username, password, recipient, message, context):
    smtp = Sender(host, port, timeout=15, context=context)
    try:
        smtp.login(username, password)
        smtp.send_message(message, from_addr=username, to_addrs=[recipient])
    finally:
        # Closing the socket cannot undo an accepted DATA reply.
        with suppress(Exception):
            smtp.close()


def plain_message(sender, recipient, text):
    if any(quoteaddr(a.addr_spec) != f"<{a.addr_spec}>" for a in (sender, recipient)):
        raise ValueError("Invalid envelope address")
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = sender
    message["To"] = recipient
    message["Date"] = formatdate(usegmt=True)
    message_id = make_msgid(domain=sender.domain)
    message["Message-ID"] = message_id
    message.set_content(text, cte="quoted-printable")
    return message_id, message.as_bytes()


def authenticate_once(smtp, username, password):
    # login() can retry with another mechanism or accept an existing session.
    methods = smtp.esmtp_features.get("auth", "").upper().split()
    method = next((name for name in ("CRAM-MD5", "PLAIN", "LOGIN") if name in methods), None)
    if not method:
        return None
    smtp.user, smtp.password = username, password
    auth = getattr(smtp, "auth_" + method.lower().replace("-", "_"))
    return smtp.auth(method, auth)[0]


def submit_once(host, port, sender, password, recipient, content, context, *, before_data):
    """Return the SMTP stage and reply code. None means no reply at that stage."""
    stage = "connect"
    try:
        with closing(PersonalSender(host, port, timeout=15, context=context)) as smtp:
            if smtp.ehlo()[0] != 250:
                return "ehlo", None
            code = authenticate_once(smtp, sender, password)
            if code != 235:
                return "auth", code
            code, _ = smtp.mail(sender)
            if code != 250:
                return "mail", code
            code, _ = smtp.rcpt(recipient)
            if code != 250:  # Only accept the exact envelope recipient, no 251 forwarding.
                return "rcpt", code
            stage = "check"
            if not before_data():
                return stage, None
            stage = "data"
            code, _ = smtp.data(content)
            return stage, code
    except (SMTPAuthenticationError, SMTPDataError) as error:
        return "rejected", error.smtp_code
    except Exception:
        return stage, None
