"""SSRF guard for read-only public fetches.

Every outbound URL is validated for scheme, resolved DNS addresses and
allowlist membership before the request; redirects are followed manually and
re-validated hop by hop. Loopback, private, link-local (including cloud
metadata), multicast and unspecified addresses are refused, as are non-HTTP
schemes. The resolver is injectable so transports with mocked DNS stay inside
the same validation path — production always uses socket.getaddrinfo.
"""

import ipaddress
from urllib.parse import urlparse

from ..errors import WorkflowError

BLOCKED_HOSTS = ("metadata.google.internal", "instance-data", "169.254.169.254")


def _forbidden_ip(address) -> bool:
    return (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def system_resolver(host: str) -> list[str]:
    import socket

    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise WorkflowError("E_ACCESS_RESTRICTED", f"Host cannot be resolved: {host}") from exc
    return sorted({info[4][0] for info in infos})


class UrlGuard:
    """Validates URLs against scheme, DNS result and optional domain allowlist."""

    def __init__(self, allowlist: list[str] | None = None, resolver=system_resolver):
        self.allowlist = [a.lower() for a in (allowlist or [])]
        self.resolver = resolver

    def validate(self, url: str) -> str:
        if not url or len(url) > 2048:
            raise WorkflowError("E_ACCESS_RESTRICTED", "URL is empty or too long")
        if url.startswith("data:") or url.startswith("javascript:"):
            raise WorkflowError("E_ACCESS_RESTRICTED", "URL scheme is not fetchable")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise WorkflowError("E_ACCESS_RESTRICTED", f"Scheme not allowed: {parsed.scheme}")
        host = (parsed.hostname or "").lower()
        if not host or any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS):
            raise WorkflowError("E_ACCESS_RESTRICTED", f"Host not allowed: {host}")
        if self.allowlist and not any(host == a or host.endswith("." + a) for a in self.allowlist):
            raise WorkflowError(
                "E_ACCESS_RESTRICTED", f"Host is not on the configured allowlist: {host}"
            )
        for raw in self.resolver(host):
            try:
                address = ipaddress.ip_address(raw.split("%")[0])
            except ValueError as exc:
                raise WorkflowError(
                    "E_ACCESS_RESTRICTED", f"Non-IP host resolution: {raw}"
                ) from exc
            if _forbidden_ip(address):
                raise WorkflowError(
                    "E_ACCESS_RESTRICTED", f"Resolved address is not public: {address}"
                )
        return url


def validate_url(url: str, allowlist: list[str] | None = None) -> str:
    """Convenience wrapper using the system resolver."""
    return UrlGuard(allowlist).validate(url)
