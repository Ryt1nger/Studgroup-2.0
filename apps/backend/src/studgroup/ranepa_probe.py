from html.parser import HTMLParser
from urllib.parse import urlencode
from uuid import UUID

SCHEDULE_URL = "https://my.ranepa.ru/schedule/"


def public_group_url(internal_group_uuid: UUID) -> str:
    """Canonical link observed in the academic-group public schedule UI."""
    params = {"type": "schedule", "by": "group", "f": str(internal_group_uuid)}
    return SCHEDULE_URL + "?" + urlencode(params)


class SourceAccessError(RuntimeError):
    """A conservative, unambiguous reason that the page cannot be used as source."""


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "svg", "noscript"}:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "svg", "noscript"}:
            self._skip = max(0, self._skip - 1)

    def handle_data(self, data):
        if not self._skip:
            self.chunks.append(data)
