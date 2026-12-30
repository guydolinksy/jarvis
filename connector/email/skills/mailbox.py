"""Verified email workflows accept only real ASCII mailbox addresses."""
from email.headerregistry import Address


def mailbox(value):
    if not value.isascii() or not value.isprintable() or len(value) > 254:
        raise ValueError("Invalid address")
    address = Address(addr_spec=value)
    if (not address.domain or not address.username or address.addr_spec != value
            or address.domain.lower().rstrip(".") == "telegram.jarvis.invalid"):
        raise ValueError("Invalid address")
    return address


def checked_id(value):
    if (not isinstance(value, str) or len(value) > 900 or not value.isascii()
            or not value.isprintable() or not value.startswith("<") or not value.endswith(">")
            or value.count("@") != 1):
        raise ValueError("Invalid Message-ID")
    for field in value[1:-1].split("@"):
        if (not all(field.split(".")) or any(c in ' ()<>[]:;@\\,"' for c in field)):
            raise ValueError("Invalid Message-ID")
    return value


def checked_references(values):
    if not isinstance(values, list):
        raise ValueError("Invalid References")
    return [checked_id(item) for item in values]
