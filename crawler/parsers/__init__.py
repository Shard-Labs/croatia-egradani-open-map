"""Modular parser registry for Croatian public-sector portals."""

from __future__ import annotations

from typing import Any, Dict, List

from crawler.parsers.base import PageParser
from crawler.parsers.generic import GenericPublicPageParser
from crawler.parsers.govhr import GovHrParser
from crawler.parsers.zivotne_situacije import ZivotneSituacijeParser

_PARSERS: List[PageParser] = [
    GovHrParser(),
    ZivotneSituacijeParser(),
]
_FALLBACK_PARSER = GenericPublicPageParser()


def register_parser(parser: PageParser, *, prepend: bool = True) -> None:
    """Register a custom PageParser ahead of the fallback parser."""
    if prepend:
        _PARSERS.insert(0, parser)
    else:
        _PARSERS.append(parser)


def get_parser(final_url: str, parsers: List[PageParser] | None = None) -> PageParser:
    """Return the first matching PageParser for final_url, or the generic fallback."""
    candidates = _PARSERS if parsers is None else parsers
    for parser in candidates:
        if parser.can_parse(final_url):
            return parser
    return _FALLBACK_PARSER


def parse_public_page(
    url: str,
    final_url: str,
    html: str,
    hint_type: str = "",
    parsers: List[PageParser] | None = None,
) -> Dict[str, Any]:
    """Select the matching parser for final_url and extract structured page data."""
    parser = get_parser(final_url, parsers=parsers)
    return parser.parse(url=url, final_url=final_url, html=html, hint_type=hint_type)


__all__ = [
    "PageParser",
    "GovHrParser",
    "ZivotneSituacijeParser",
    "GenericPublicPageParser",
    "register_parser",
    "get_parser",
    "parse_public_page",
]
