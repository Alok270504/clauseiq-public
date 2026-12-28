"""Which browser requests the API accepts: the local console's, and nobody else's.

Listening on 127.0.0.1 keeps other machines out. It does nothing about the browser on this
one, where any website that is open can send requests to a local address. There is no login
to stop it, so this does.

CORS headers alone are not enough. They stop a website from reading a reply, but a form post
is still delivered, and one is all it takes to upload a file. A site can also point its own
domain name at 127.0.0.1, after which the browser considers the two the same origin.

Programs that are not browsers, such as curl and the console's own HTTP client, send none of
the headers used here and are not affected.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from urllib.parse import urlsplit


def refusal(
    method: str, headers: Mapping[str, str], *,
    allowed_origins: Collection[str], allowed_hosts: Collection[str] | None,
) -> str | None:
    """Say why this request is refused, or return None to accept it.

    ``allowed_hosts`` is None on the public demo, whose address is not known in advance and
    which holds nothing that is not already public.
    """
    host = headers.get("host", "")
    if allowed_hosts is not None and _hostname(host) not in allowed_hosts:
        return "this API does not answer to that address; see api.allowed_hosts in config.yaml"

    origin = headers.get("origin")
    if origin is not None:
        # The API's own documentation page is the one other page that may call it.
        if origin in allowed_origins or urlsplit(origin).netloc == host:
            return None
        return "requests from other websites are not accepted; see api.allowed_origins"

    # An image or a script loaded by another page carries no Origin, but browsers say where
    # it came from. Following a link to the API is fine: the other page cannot see the result.
    opened_as_a_page = (
        method == "GET" and headers.get("sec-fetch-mode") == "navigate"
        and headers.get("sec-fetch-dest") == "document"
    )
    if headers.get("sec-fetch-site") in ("cross-site", "same-site") and not opened_as_a_page:
        return "requests from other websites are not accepted; see api.allowed_origins"
    return None


def _hostname(host: str) -> str:
    """The name in a Host header, without the port. IPv6 addresses come in brackets."""
    return (urlsplit(f"//{host}").hostname or "").lower()
