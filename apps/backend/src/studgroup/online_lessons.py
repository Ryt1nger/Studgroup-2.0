from urllib.parse import urlsplit


def joining_url(url):
    if len(url) > 2048 or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return False
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.path in ("", "/") or parsed.path.casefold().endswith(
        (".pdf", ".pptx", ".docx", ".xlsx", ".zip", ".exe")
    ):
        return False
    for domain, paths in {
        "mts-link.ru": ("/j/",),
        "webinar.ru": ("/",),
        "zoom.us": ("/j/", "/my/"),
        "meet.google.com": ("/",),
        "teams.microsoft.com": ("/l/meetup-join/",),
        "telemost.yandex.ru": ("/j/",),
        "ranepa.ru": ("/mod/bigbluebuttonbn/", "/mod/webinar/"),
    }.items():
        if (host == domain or host.endswith("." + domain)) and parsed.path.startswith(paths):
            return True
    return False
