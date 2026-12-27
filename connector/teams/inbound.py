"""Decode Teams Web message bodies without executing markup."""
from html.parser import HTMLParser


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div", "li"):
            self.parts.append("\n")


def content(item):
    if item.get("properties", {}).get("deletetime"):
        return ""
    body = item.get("content") or ""
    if item.get("messagetype") == "Text":
        return body.strip()
    if item.get("messagetype") == "RichText/Html":
        parser = PlainText()
        parser.feed(body)
        parser.close()
        return "".join(parser.parts).strip()
    return ""
