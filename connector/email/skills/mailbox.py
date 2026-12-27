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
