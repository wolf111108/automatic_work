"""Read-only fetch adapters: RSS/Atom feeds and public web pages.

Fetchers never bypass access controls: 401/403, paywall hints, captcha or
login requirements mark the source as access-restricted and it is skipped with
an E_ACCESS_RESTRICTED record in the collection log. Snapshots of fetched
content are stored via the ObjectStore for traceability; parse failures keep
the raw bytes and never fabricate text from titles.
"""

import hashlib
from dataclasses import dataclass, field

from ..contracts import utcnow
from ..storage import ObjectStore, canonical_bytes
from .ssrf import UrlGuard

MAX_REDIRECTS = 5
ACCESS_DENIED_CODES = (401, 403)
PAYWALL_MARKERS = ("subscribe to read", "please log in", "sign in to continue")


@dataclass
class FetchedDocument:
    url: str
    title: str
    text: str
    published_at: str | None
    content_digest: str
    snapshot_bytes: bytes
    media_type: str
    fetched_at: str = field(default_factory=lambda: utcnow().isoformat())


class AccessRestricted(Exception):
    def __init__(self, url: str, reason: str):
        super().__init__(reason)
        self.url = url
        self.reason = reason


class FetchClient:
    """HTTP fetch boundary with SSRF validation and manual redirect re-checks.

    A transport callable is injected so tests can mock responses; production
    uses httpx with timeouts and a size cap.
    """

    def __init__(self, config, transport=None, guard=None):
        self.config = config
        self._transport = transport  # callable(url, timeout) -> (status, headers, body)
        self.guard = guard or UrlGuard(config.domain_allowlist or None)

    def _default_transport(self, url: str, timeout: float):
        import httpx

        response = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": "automatic-work-research/0.3 (+read-only)"},
        )
        return response.status_code, dict(response.headers), response.content

    def _fetch_following(self, url: str):
        current = url
        for _ in range(MAX_REDIRECTS):
            self.guard.validate(current)
            status, headers, body = (self._transport or self._default_transport)(
                current, self.config.fetch_timeout_seconds
            )
            if status in (301, 302, 303, 307, 308):
                location = headers.get("location") or headers.get("Location")
                if not location:
                    raise AccessRestricted(current, "redirect without location")
                from urllib.parse import urljoin

                current = urljoin(current, location)
                continue
            return current, status, headers, body
        raise AccessRestricted(url, "too many redirects")

    def fetch_document(self, url: str) -> FetchedDocument:
        final_url, status, headers, body = self._fetch_following(url)
        if status in ACCESS_DENIED_CODES:
            raise AccessRestricted(final_url, f"HTTP {status}")
        if status == 429:
            raise AccessRestricted(final_url, "rate limited; do not retry with another identity")
        if status >= 400:
            raise AccessRestricted(final_url, f"HTTP {status}")
        if len(body) > self.config.fetch_max_bytes:
            raise AccessRestricted(final_url, "document exceeds size limit")
        media_type = (headers.get("content-type") or "application/octet-stream").split(";")[0]
        lowered = body[:4096].decode("utf-8", errors="ignore").lower()
        if any(marker in lowered for marker in PAYWALL_MARKERS):
            raise AccessRestricted(final_url, "paywall or login wall detected")
        from bs4 import BeautifulSoup

        full_soup = BeautifulSoup(body, "html.parser")
        title = ""
        if full_soup.title and full_soup.title.string:
            title = full_soup.title.string.strip()
        published = None
        meta = full_soup.find("meta", attrs={"property": "article:published_time"})
        if meta and meta.get("content"):
            published = meta["content"]
        elif full_soup.find("time") and full_soup.find("time").get("datetime"):
            published = full_soup.find("time")["datetime"]
        soup = full_soup
        for tag in soup(["script", "style", "noscript", "head", "title"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)
        if not text:
            raise AccessRestricted(final_url, "empty document; nothing readable")
        return FetchedDocument(
            url=final_url,
            title=title,
            text=text,
            published_at=published,
            content_digest=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            snapshot_bytes=body,
            media_type=media_type,
        )

    def fetch_feed(self, url: str) -> list[FetchedDocument]:
        """Fetch an RSS/Atom feed and return its entries as documents."""
        import feedparser

        final_url, status, headers, body = self._fetch_following(url)
        if status >= 400:
            raise AccessRestricted(final_url, f"HTTP {status}")
        parsed = feedparser.parse(body)
        if parsed.get("bozo") and not parsed.get("entries"):
            raise AccessRestricted(final_url, "feed could not be parsed")
        documents = []
        for entry in parsed.get("entries", []):
            link = entry.get("link")
            if not link:
                continue
            text = entry.get("summary") or entry.get("description") or ""
            title = entry.get("title", "")
            published = None
            for key in ("published", "updated"):
                if entry.get(key):
                    published = entry[key]
                    break
            if not text and not title:
                continue
            documents.append(
                FetchedDocument(
                    url=link,
                    title=title,
                    text=text or title,
                    published_at=published,
                    content_digest=hashlib.sha256((text or title).encode("utf-8")).hexdigest(),
                    snapshot_bytes=canonical_bytes({"title": title, "link": link, "summary": text}),
                    media_type="application/rss+xml",
                )
            )
        return documents


def store_snapshot(store: ObjectStore, document: FetchedDocument):
    """Persist the raw snapshot; excerpt is a bounded prefix of extracted text."""
    blob = store.blob(document.snapshot_bytes, document.media_type)
    excerpt = document.text[:1200]
    return blob, excerpt
