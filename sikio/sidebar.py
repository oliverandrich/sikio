# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sidebar of member pages: the lists, tags and subscriptions, each with its count."""

from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from sikio import library, paths, pictures
from sikio.library import Filters
from sikio.models import Subscription, SubscriptionsShown, Tag, User

# The library's lists: status, label, icon, and whether the sidebar shows a count.
VIEWS = [
    ("inbox", _("Inbox"), "inbox", True),
    ("queue", _("Queue"), "list-ordered", True),
    ("heard", _("History"), "history", False),
    ("favourites", _("Favourites"), "star", False),
    ("", _("All items"), "library", False),
]
CHOICES = [(SubscriptionsShown.NEW, _("New")), (SubscriptionsShown.ALL, _("All"))]


def list_title(filters: Filters) -> str:
    """The name of the list `filters` selects, outside a feed or tag."""
    return next(str(label) for status, label, _, _ in VIEWS if status == filters.status)


def sidebar(user: User, filters: Filters, counts: library.Tally) -> dict:
    """The sidebar's links, each with its count and whether it is the page's place.

    `counts` is `library.tally(user, Filters())`, so they ignore the page's filters: a list
    counts all its items, a feed or tag its unfinished ones.
    """
    within = filters.feed is None and filters.tag is None
    views = [
        {
            "id": f"view-{status or 'all'}",
            "status": status,
            "label": label,
            "icon": icon,
            "url": paths.library_path(Filters(status=status)),
            "count": counts.lists[status or "all"] if counted else 0,
            "active": within and filters.status == status,
        }
        for status, label, icon, counted in VIEWS
    ]
    tags = [
        {
            "id": f"tag-{tag.pk}",
            "label": tag.name,
            "icon": "tag",
            "url": paths.library_path(Filters(status="open", tag=tag.pk), name=tag.name),
            "count": counts.tags.get(tag.pk, 0),
            "active": filters.tag == tag.pk,
        }
        for tag in Tag.objects.filter(user=user).order_by(Lower("name"))
    ]
    subscriptions = sorted(
        Subscription.objects.filter(user=user).select_related("feed"),
        key=lambda subscription: str(subscription).casefold(),
    )
    shown = user.subscriptions_shown
    rows = []
    for subscription in subscriptions:
        feed, name = subscription.feed, str(subscription)
        count = counts.sources.get(feed.pk, 0)
        active = filters.feed == feed.pk
        if shown == SubscriptionsShown.NEW and not (count or feed.last_error or active):
            continue
        icons = pictures.source_icons(feed)
        rows.append(
            {
                "id": f"source-{feed.pk}",
                "label": name,
                "image": pictures.url(icons) if icons else "",
                "url": paths.library_path(Filters(status="open", feed=feed.pk), name=name),
                "count": count,
                "active": active,
                "problem": feed.last_error,
            }
        )
    return {
        "views": views,
        "tags": tags,
        "subscriptions": rows,
        "shown": shown,
        "choices": CHOICES,
        "subscribed": bool(subscriptions),
    }
