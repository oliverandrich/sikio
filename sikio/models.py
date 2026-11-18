# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib.auth.models import AbstractUser
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

# Feed URLs are normalised and capped at this length before they are stored.
URL_LENGTH = 2048


# Choices live at module level: a model's Meta cannot see classes nested in the model.
class FeedKind(models.TextChoices):
    PODCAST = "podcast", _("Podcast")
    YOUTUBE = "youtube", "YouTube"
    PEERTUBE = "peertube", "PeerTube"
    MEDIATHEK = "mediathek", _("Mediathek")


class DescriptionFormat(models.TextChoices):
    HTML = "html", "HTML"
    TEXT = "text", _("Text")


class User(AbstractUser):
    """The account model. It exists before the first migration, so it can gain fields later."""


class Feed(models.Model):
    """A source that Sikio polls. Shared by every account that subscribes to it."""

    url = models.URLField(max_length=URL_LENGTH, unique=True)
    title = models.CharField(max_length=512)
    kind = models.CharField(max_length=16, choices=FeedKind)
    page_url = models.URLField(max_length=URL_LENGTH, blank=True)
    icon_url = models.URLField(max_length=URL_LENGTH, blank=True)
    # Validators for a conditional GET, as the server sent them.
    etag = models.TextField(blank=True)
    last_modified = models.TextField(blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True)
    next_check_at = models.DateTimeField(null=True, blank=True)
    # Set while a refresh task owns the feed, so no second refresh starts.
    refresh_claimed_at = models.DateTimeField(null=True, blank=True)
    artwork_checked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(kind__in=FeedKind.values), name="feed_kind_valid"),
        ]

    def __str__(self) -> str:
        return self.title


class FeedAlias(models.Model):
    """Another URL under which a feed was fetched, such as before a redirect."""

    feed = models.ForeignKey(Feed, on_delete=models.CASCADE, related_name="aliases")
    url = models.URLField(max_length=URL_LENGTH, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "feed aliases"

    def __str__(self) -> str:
        return self.url


class Entry(models.Model):
    """An episode or video of a feed. Holds no per-account state."""

    feed = models.ForeignKey(Feed, on_delete=models.CASCADE, related_name="entries")
    # The feed's guid, "yt:video:<id>" for YouTube, or page URL and title for the Mediathek.
    external_id = models.TextField()
    title = models.CharField(max_length=512)
    published_at = models.DateTimeField(null=True, blank=True)
    duration = models.PositiveIntegerField(null=True, blank=True, help_text=_("In seconds."))
    media_url = models.URLField(max_length=URL_LENGTH, blank=True)
    audio_url = models.URLField(max_length=URL_LENGTH, blank=True)
    video_id = models.CharField(max_length=32, blank=True)
    embed_url = models.URLField(max_length=URL_LENGTH, blank=True)
    page_url = models.URLField(max_length=URL_LENGTH, blank=True)
    image_url = models.URLField(max_length=URL_LENGTH, blank=True)
    # Stored as the publisher sent it; sanitised when rendered.
    description = models.TextField(blank=True)
    description_format = models.CharField(
        max_length=8, choices=DescriptionFormat, default=DescriptionFormat.HTML
    )
    excerpt = models.TextField(blank=True)
    # A list of {"at": seconds, "title": text}. None until loaded; [] when the file had none.
    chapters = models.JSONField(null=True, blank=True)
    chapters_url = models.URLField(max_length=URL_LENGTH, blank=True)
    # Title, excerpt and plain notes in lower case, for substring search.
    search_text = models.TextField(blank=True)
    short = models.BooleanField(default=False, help_text=_("A YouTube Short."))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "entries"
        constraints = [
            models.UniqueConstraint(fields=["feed", "external_id"], name="entry_unique_per_feed"),
            models.CheckConstraint(
                condition=Q(description_format__in=DescriptionFormat.values),
                name="entry_description_format_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["feed", "-published_at"], name="entry_feed_published"),
            # Serves search_text__contains, which compiles to LIKE '%…%'.
            GinIndex(
                fields=["search_text"], opclasses=["gin_trgm_ops"], name="entry_search_text_trgm"
            ),
        ]

    def __str__(self) -> str:
        return self.title


class BlockedEntry(models.Model):
    """An entry an administrator removed. A refresh does not bring it back."""

    feed = models.ForeignKey(Feed, on_delete=models.CASCADE, related_name="blocked_entries")
    external_id = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "blocked entries"
        constraints = [
            models.UniqueConstraint(fields=["feed", "external_id"], name="blocked_entry_unique"),
        ]

    def __str__(self) -> str:
        return self.external_id
