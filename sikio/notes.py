# SPDX-License-Identifier: AGPL-3.0-or-later
"""Show notes, sanitised for rendering.

Notes are stored as the feed delivered them and sanitised at render time, so a changed rule
applies to entries stored earlier.
"""

import re

import nh3
from django.utils.html import urlize
from django.utils.safestring import SafeString, mark_safe

from sikio import pictures
from sikio.feeds import parser

TAGS = {
    "a",
    "b",
    "blockquote",
    "br",
    "code",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "i",
    "img",
    "li",
    "ol",
    "p",
    "pre",
    "strong",
    "ul",
}
# The CSP's img-src allows only 'self'; an image that cannot pass the picture view goes.
IMAGE_FALLBACK = "images/nothing.svg"
SOURCELESS_IMAGE = re.compile(r"<img(?![^>]*\ssrc=)[^>]*>")


def _attribute(element: str, attribute: str, value: str) -> str | None:
    if element == "img" and attribute == "src":
        return pictures.url([value], IMAGE_FALLBACK) if value.startswith("https://") else None
    return value


CLEANER = nh3.Cleaner(
    tags=TAGS,
    attributes={"a": {"href"}, "img": {"src", "alt"}},
    attribute_filter=_attribute,
    # Links open beside the player, so following one keeps it playing.
    set_tag_attribute_values={"a": {"target": "_blank"}, "img": {"loading": "lazy"}},
    url_schemes={"http", "https", "mailto"},
)


def render(description: str, kind: str) -> SafeString | None:
    """The notes as safe HTML, or None when neither text nor an image remains.

    `kind` is "html" or "text". Text keeps each non-blank line as a paragraph, with links.
    """

    if kind == "text":
        lines = (line.strip() for line in description.splitlines())
        description = "".join(f"<p>{urlize(line, autoescape=True)}</p>" for line in lines if line)

    cleaned = SOURCELESS_IMAGE.sub("", CLEANER.clean(description))
    if not parser.plain_text(cleaned).strip() and "<img" not in cleaned:
        return None
    return mark_safe(cleaned)  # noqa: S308 - nh3 sanitised it.
