"""Dependency-free RSS and Atom reader."""

from __future__ import annotations

import asyncio
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from smart_hub.models import NewsFeed, NewsSettings
from smart_hub.time_utils import UTC

TAG_RE = re.compile(r"<[^>]+>")


class NewsService:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def get_headlines(self, settings: NewsSettings) -> dict[str, Any]:
        feeds = [feed for feed in settings.feeds if feed.enabled]
        if not feeds:
            return {
                "configured": False,
                "headlines": [],
                "updated_at": datetime.now(UTC).isoformat(),
            }

        results = await asyncio.gather(
            *(self._fetch_feed(feed) for feed in feeds),
            return_exceptions=True,
        )
        feed_headlines: list[list[dict[str, Any]]] = []
        errors: list[str] = []
        for feed, result in zip(feeds, results, strict=True):
            if isinstance(result, Exception):
                exc = result
                errors.append(f"{feed.name}: {type(exc).__name__}")
                continue
            feed_headlines.append(sorted(result, key=_published_sort_key, reverse=True))

        return {
            "configured": True,
            "headlines": _round_robin_headlines(
                feed_headlines, settings.headline_limit
            ),
            "errors": errors,
            "updated_at": datetime.now(UTC).isoformat(),
        }

    async def _fetch_feed(self, feed: NewsFeed) -> list[dict[str, Any]]:
        response = await self.client.get(
            str(feed.url),
            headers={
                "User-Agent": "SmartHub/0.1 (+local dashboard)",
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
            },
        )
        response.raise_for_status()
        headlines = parse_feed(response.content, feed.name)
        if not headlines:
            raise ValueError("Feed contained no headlines")
        return headlines


def _round_robin_headlines(
    feed_headlines: list[list[dict[str, Any]]], limit: int
) -> list[dict[str, Any]]:
    """Mix feeds fairly so a busy source cannot hide every other source."""
    mixed: list[dict[str, Any]] = []
    if not feed_headlines:
        return mixed

    position = 0
    seen: set[str] = set()
    while len(mixed) < limit:
        found_item = False
        for headlines in feed_headlines:
            if position >= len(headlines):
                continue
            found_item = True
            item = headlines[position]
            identity = item["url"] or item["title"].casefold()
            if identity in seen:
                continue
            seen.add(identity)
            mixed.append(item)
            if len(mixed) == limit:
                break
        if not found_item:
            break
        position += 1
    return mixed


def parse_feed(content: bytes, source: str) -> list[dict[str, Any]]:
    root = ET.fromstring(content)
    items = root.findall(".//item")
    if items:
        return [_parse_rss_item(item, source) for item in items if _text(item, "title")]

    atom_items = root.findall("{http://www.w3.org/2005/Atom}entry")
    return [_parse_atom_item(item, source) for item in atom_items]


def _parse_rss_item(item: ET.Element, source: str) -> dict[str, Any]:
    return {
        "title": clean_text(_text(item, "title")),
        "summary": clean_text(_text(item, "description")),
        "url": _text(item, "link").strip(),
        "source": source,
        "published_at": normalize_date(_text(item, "pubDate")),
    }


def _parse_atom_item(item: ET.Element, source: str) -> dict[str, Any]:
    namespace = "{http://www.w3.org/2005/Atom}"
    link = item.find(f"{namespace}link")
    return {
        "title": clean_text(_text(item, f"{namespace}title")),
        "summary": clean_text(
            _text(item, f"{namespace}summary") or _text(item, f"{namespace}content")
        ),
        "url": link.attrib.get("href", "") if link is not None else "",
        "source": source,
        "published_at": normalize_date(
            _text(item, f"{namespace}published") or _text(item, f"{namespace}updated")
        ),
    }


def _text(element: ET.Element, tag: str) -> str:
    child = element.find(tag)
    return child.text or "" if child is not None else ""


def clean_text(value: str, limit: int = 500) -> str:
    value = TAG_RE.sub(" ", html.unescape(value or ""))
    return " ".join(value.split())[:limit]


def normalize_date(value: str) -> str | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _published_sort_key(item: dict[str, Any]) -> str:
    return item.get("published_at") or ""
