# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.contrib.postgres.indexes import GinIndex
from django.db import models

from ithibati.validators import ADDRESS_PATTERN, AddressValidator, UsernameValidator
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# Feed URLs are normalised and capped at this length before they are stored.
URL_LENGTH = 2048


# Choices live at module level: a model's Meta cannot see classes nested in the model.
class FeedKind(models.TextChoices):
    PODCAST = "podcast", _("Podcast")
    YOUTUBE = "youtube", "YouTube"
    PEERTUBE = "peertube", "PeerTube"
    MEDIATHEK = "mediathek", _("Mediathek")
    DJANGOTV = "djangotv", "DjangoTV"
    CCC = "ccc", "media.ccc.de"


# Kinds whose entries play in a <video> with Sikio's controls.
NATIVE_VIDEO_KINDS = (FeedKind.PEERTUBE, FeedKind.MEDIATHEK, FeedKind.CCC)


class DescriptionFormat(models.TextChoices):
    HTML = "html", "HTML"
    TEXT = "text", _("Text")


class Delivery(models.TextChoices):
    INBOX = "inbox", _("Inbox")
    QUEUE = "queue", _("Queue")
    SKIP = "skip", _("Skip")


class PlaybackStatus(models.TextChoices):
    NEW = "new", _("New")
    IN_PROGRESS = "in_progress", _("In progress")
    HEARD = "heard", _("Heard")
    ARCHIVED = "archived", _("Archived")


# Positions and durations in seconds, at most a year.
LONGEST = 31_536_000


class StartView(models.TextChoices):
    QUEUE = "queue", _("Queue")
    INBOX = "inbox", _("Inbox")


class SubscriptionsShown(models.TextChoices):
    ALL = "all", _("All")
    NEW = "new", _("With new items")


class SubscriptionOrder(models.TextChoices):
    NAME = "name", _("By name")
    ADDED = "added", _("By date added")


# The database checks the forms ithibati's validators check; normalize_username() lowers both.
USERNAME_PATTERN = UsernameValidator.regex


def concrete_field(model: type[models.Model], name: str) -> models.Field:
    """The model's field `name`, which a reverse relation cannot be."""

    field = model._meta.get_field(name)
    if not isinstance(field, models.Field):
        raise TypeError(f"{model.__name__}.{name} is a reverse relation, not a field.")
    return field


class User(AbstractUser):
    """An account, with its preferences and its starred and saved entries."""

    # ACCOUNT_IDENTITY names the field that identifies an account; the other stays empty.
    # Both are nullable, unlike AbstractUser's, so either can be absent and still unique.
    username = models.CharField(
        _("username"),
        max_length=30,
        unique=True,
        null=True,
        blank=True,
        validators=[UsernameValidator()],
        error_messages={"unique": _("This account exists already.")},
    )
    email = models.EmailField(
        _("email address"),
        unique=True,
        null=True,
        blank=True,
        validators=[AddressValidator()],
        error_messages={"unique": _("This account exists already.")},
    )

    play_on = models.BooleanField(
        _("play on"), default=True, help_text=_("Plays the next queued item when one ends.")
    )
    start_view = models.CharField(
        _("start page"), max_length=8, choices=StartView.choices, default=StartView.QUEUE
    )
    # Opens the library on this tag instead of start_view.
    start_tag = models.ForeignKey(
        "Tag",
        verbose_name=_("start tag"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Empty follows the browser's language.
    locale = models.CharField(_("language"), max_length=8, choices=settings.LANGUAGES, blank=True)
    subscriptions_shown = models.CharField(
        _("subscriptions shown"),
        max_length=8,
        choices=SubscriptionsShown.choices,
        default=SubscriptionsShown.ALL,
    )
    subscriptions_order = models.CharField(
        _("order of subscriptions"),
        max_length=8,
        choices=SubscriptionOrder.choices,
        default=SubscriptionOrder.NAME,
    )
    favourites = models.ManyToManyField(
        "Entry", verbose_name=_("starred entries"), blank=True, related_name="favoured_by"
    )
    # Single items kept without a subscription to their feed.
    saved = models.ManyToManyField(
        "Entry", verbose_name=_("saved entries"), blank=True, related_name="saved_by"
    )

    class Meta(AbstractUser.Meta):
        constraints = [
            models.CheckConstraint(
                # PostgreSQL's regular expressions know \A and \Z as well.
                condition=Q(username__isnull=True) | Q(username__regex=USERNAME_PATTERN),
                name="user_username_valid",
            ),
            models.CheckConstraint(
                condition=Q(email__isnull=True)
                | Q(email__regex=ADDRESS_PATTERN, email=Lower("email")),
                name="user_email_valid",
            ),
            models.CheckConstraint(
                condition=Q(start_view__in=StartView.values), name="user_start_view_valid"
            ),
            models.CheckConstraint(
                condition=Q(locale__in=["", *(code for code, _name in settings.LANGUAGES)]),
                name="user_locale_valid",
            ),
            models.CheckConstraint(
                condition=Q(subscriptions_shown__in=SubscriptionsShown.values),
                name="user_subscriptions_shown_valid",
            ),
            models.CheckConstraint(
                condition=Q(subscriptions_order__in=SubscriptionOrder.values),
                name="user_subscriptions_order_valid",
            ),
        ]

    USERNAME_FIELD = "email" if settings.ACCOUNT_IDENTITY == "email" else "username"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = []

    @classmethod
    def normalize_username(cls, username):
        if not isinstance(username, str):
            return username
        return super().normalize_username(username).strip().lower() or None

    @property
    def is_administrator(self) -> bool:
        return self.is_active and self.is_staff and self.is_superuser

    def clean(self) -> None:
        super().clean()

        # AbstractUser.clean() turns a missing address into "", which the unique field refuses.
        # django-stubs keeps AbstractUser's non-null type for the field.
        self.email = self.email or None  # ty: ignore[invalid-assignment]
        if not self.get_username():
            # An account without it cannot sign in, and ithibati.E002 stops the next migrate.
            raise ValidationError({self.USERNAME_FIELD: _("This field is required.")})
        if self.pk is None or self.is_administrator:
            return

        administrators = User.objects.filter(is_active=True, is_staff=True, is_superuser=True)
        if (
            administrators.filter(pk=self.pk).exists()
            and not administrators.exclude(pk=self.pk).exists()
        ):
            raise ValidationError(_("The last administrator keeps the role."))

    def save(self, *args, **kwargs):
        # clean() normalises only in forms; accounts also come from the shell and commands.
        self.username = self.normalize_username(self.username)
        self.email = self.normalize_username(self.email)
        super().save(*args, **kwargs)


class Feed(models.Model):
    """A source that Sikio polls. Shared by every account that subscribes to it."""

    url = models.URLField(_("URL"), max_length=URL_LENGTH, unique=True)
    title = models.CharField(_("title"), max_length=512)
    kind = models.CharField(_("kind"), max_length=16, choices=FeedKind.choices)
    page_url = models.URLField(_("website"), max_length=URL_LENGTH, blank=True)
    icon_url = models.URLField(_("icon URL"), max_length=URL_LENGTH, blank=True)
    # Validators for a conditional GET, as the server sent them.
    etag = models.TextField(_("ETag"), blank=True)
    last_modified = models.TextField(_("Last-Modified"), blank=True)
    last_checked_at = models.DateTimeField(_("last checked"), null=True, blank=True)
    last_error = models.CharField(_("last error"), max_length=255, blank=True)
    next_check_at = models.DateTimeField(_("next check"), null=True, blank=True)
    # Set while a refresh task owns the feed, so no second refresh starts.
    refresh_claimed_at = models.DateTimeField(_("refresh started"), null=True, blank=True)
    artwork_checked_at = models.DateTimeField(_("artwork checked"), null=True, blank=True)
    # Set while a fetch_artwork task owns the feed, so no store enqueues a second one.
    # After an unreachable directory it stays until it expires, as the retry delay.
    artwork_claimed_at = models.DateTimeField(_("artwork search started"), null=True, blank=True)
    # Set while items of a DjangoTV import may be missing, which its feed left out: items newer
    # than `overflow_after`, noticed at `overflow_at`. See sikio.feeds.overflow.
    overflow_after = models.DateTimeField(_("items missing since"), null=True, blank=True)
    overflow_at = models.DateTimeField(_("missing items noticed"), null=True, blank=True)
    created_at = models.DateTimeField(_("created"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated"), auto_now=True)

    class Meta:
        verbose_name = _("feed")
        verbose_name_plural = _("feeds")
        constraints = [
            models.CheckConstraint(condition=Q(kind__in=FeedKind.values), name="feed_kind_valid"),
        ]

    def __str__(self) -> str:
        return self.title

    @property
    def channel_id(self) -> str | None:
        """The YouTube channel a feed follows whole, from its URL; None for any other feed."""

        if self.kind != FeedKind.YOUTUBE:
            return None
        return parse_qs(urlsplit(self.url).query).get("channel_id", [None])[0]


class FeedAlias(models.Model):
    """Another URL under which a feed was fetched, such as before a redirect."""

    feed = models.ForeignKey(
        Feed, verbose_name=_("feed"), on_delete=models.CASCADE, related_name="aliases"
    )
    url = models.URLField(_("URL"), max_length=URL_LENGTH, unique=True)
    created_at = models.DateTimeField(_("created"), auto_now_add=True)

    class Meta:
        verbose_name = _("feed alias")
        verbose_name_plural = _("feed aliases")

    def __str__(self) -> str:
        return self.url


class Entry(models.Model):
    """An episode or video of a feed. Holds no per-account state."""

    feed = models.ForeignKey(
        Feed, verbose_name=_("feed"), on_delete=models.CASCADE, related_name="entries"
    )
    # The feed's guid, "yt:video:<id>" for YouTube, or page URL and title for the Mediathek.
    # DjangoTV's guid is the video's page; media.ccc.de names a talk's id beside its guid.
    external_id = models.TextField(_("external ID"))
    title = models.CharField(_("title"), max_length=512)
    published_at = models.DateTimeField(_("published"), null=True, blank=True)
    duration = models.PositiveIntegerField(
        _("duration"), null=True, blank=True, help_text=_("In seconds.")
    )
    media_url = models.URLField(_("media URL"), max_length=URL_LENGTH, blank=True)
    audio_url = models.URLField(_("audio URL"), max_length=URL_LENGTH, blank=True)
    video_id = models.CharField(_("video ID"), max_length=32, blank=True)
    embed_url = models.URLField(_("embed URL"), max_length=URL_LENGTH, blank=True)
    page_url = models.URLField(_("page URL"), max_length=URL_LENGTH, blank=True)
    image_url = models.URLField(_("image URL"), max_length=URL_LENGTH, blank=True)
    # Stored as the publisher sent it; sanitised when rendered.
    description = models.TextField(_("description"), blank=True)
    description_format = models.CharField(
        _("description format"),
        max_length=8,
        choices=DescriptionFormat.choices,
        default=DescriptionFormat.HTML,
    )
    excerpt = models.TextField(_("excerpt"), blank=True)
    # A list of {"at": seconds, "title": text}. None until loaded; [] when the file had none.
    chapters = models.JSONField(_("chapters"), null=True, blank=True)
    chapters_url = models.URLField(_("chapters URL"), max_length=URL_LENGTH, blank=True)
    # Title, excerpt and plain notes in lower case, for substring search.
    search_text = models.TextField(_("search text"), blank=True)
    short = models.BooleanField(_("Short"), default=False, help_text=_("A YouTube Short."))
    created_at = models.DateTimeField(_("created"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated"), auto_now=True)

    # Per account, annotated by sikio.library.visible(); declarations for the type checker only.
    source_name: str
    followed: bool
    favourite: bool
    state_status: str
    state_position: float | None
    state_duration: float | None
    state_queue_rank: float | None
    state_completed_at: datetime | None

    class Meta:
        verbose_name = _("entry")
        verbose_name_plural = _("entries")
        constraints = [
            models.UniqueConstraint(fields=["feed", "external_id"], name="entry_unique_per_feed"),
            models.CheckConstraint(
                condition=Q(description_format__in=DescriptionFormat.values),
                name="entry_description_format_valid",
            ),
        ]
        # Both follow library._ordering(): newest first, undated last, the id breaking ties.
        indexes = [
            models.Index(
                F("published_at").desc(nulls_last=True), F("id").desc(), name="entry_published"
            ),
            models.Index(
                "feed",
                F("published_at").desc(nulls_last=True),
                F("id").desc(),
                name="entry_feed_published",
            ),
            # Serves search_text__contains, which compiles to LIKE '%…%'.
            GinIndex(
                fields=["search_text"], opclasses=["gin_trgm_ops"], name="entry_search_text_trgm"
            ),
        ]

    def __str__(self) -> str:
        return self.title

    @property
    def audio_file(self) -> str:
        """The file Sikio's audio controls play: a podcast's, else a video's audio-only file."""

        return self.media_url or self.audio_url

    @property
    def native_video(self) -> bool:
        """Whether a <video> plays the entry: one of NATIVE_VIDEO_KINDS; reads its feed."""

        return self.feed.kind in NATIVE_VIDEO_KINDS

    @property
    def playable(self) -> bool:
        """Whether Sikio can play the entry; reads its feed."""

        if self.video_id:
            return True

        match self.feed.kind:
            case FeedKind.PEERTUBE:
                # The instance names the stream at each start.
                return bool(self.embed_url)
            case FeedKind.MEDIATHEK:
                return bool(self.media_url)

        return bool(self.audio_file)


class BlockedEntry(models.Model):
    """An entry an administrator removed. A refresh does not bring it back."""

    feed = models.ForeignKey(
        Feed, verbose_name=_("feed"), on_delete=models.CASCADE, related_name="blocked_entries"
    )
    external_id = models.TextField(_("external ID"))
    created_at = models.DateTimeField(_("blocked"), auto_now_add=True)

    class Meta:
        verbose_name = _("blocked entry")
        verbose_name_plural = _("blocked entries")
        constraints = [
            models.UniqueConstraint(fields=["feed", "external_id"], name="blocked_entry_unique"),
        ]

    def __str__(self) -> str:
        return self.external_id


TAG_NAME_LENGTH = 40


class Tag(models.Model):
    """An account's label for its subscriptions."""

    user = models.ForeignKey(
        User, verbose_name=_("account"), on_delete=models.CASCADE, related_name="tags"
    )
    name = models.CharField(_("name"), max_length=TAG_NAME_LENGTH)
    created_at = models.DateTimeField(_("created"), auto_now_add=True)

    class Meta:
        verbose_name = _("tag")
        verbose_name_plural = _("tags")
        constraints = [
            models.UniqueConstraint(Lower("name"), "user", name="tag_name_unique_per_user"),
        ]

    def __str__(self) -> str:
        return self.name


class Subscription(models.Model):
    """An account following a feed."""

    user = models.ForeignKey(
        User, verbose_name=_("account"), on_delete=models.CASCADE, related_name="subscriptions"
    )
    feed = models.ForeignKey(
        Feed, verbose_name=_("feed"), on_delete=models.CASCADE, related_name="subscriptions"
    )
    # django-types knows a foreign key's column only from an annotation.
    feed_id: int
    # The account's own name for the feed; empty uses the feed's title.
    name = models.CharField(_("name"), max_length=512, blank=True)
    paused = models.BooleanField(_("paused"), default=False)
    delivery = models.CharField(
        _("delivery"), max_length=8, choices=Delivery.choices, default=Delivery.INBOX
    )
    shorts = models.BooleanField(_("Shorts"), default=False, help_text=_("Shows YouTube Shorts."))
    tags = models.ManyToManyField(
        Tag, verbose_name=_("tags"), blank=True, related_name="subscriptions"
    )
    created_at = models.DateTimeField(_("created"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated"), auto_now=True)

    class Meta:
        verbose_name = _("subscription")
        verbose_name_plural = _("subscriptions")
        constraints = [
            models.UniqueConstraint(fields=["user", "feed"], name="subscription_unique"),
            models.CheckConstraint(
                condition=Q(delivery__in=Delivery.values), name="subscription_delivery_valid"
            ),
        ]

    def __str__(self) -> str:
        return self.name or str(self.feed)


class PlaybackState(models.Model):
    """An account's progress on an entry.

    Every entry an account sees has one, also a new one, since library.tally() counts states alone.
    A Short that its subscription hides may have none until it shows.
    """

    user = models.ForeignKey(
        User, verbose_name=_("account"), on_delete=models.CASCADE, related_name="playback_states"
    )
    entry = models.ForeignKey(
        Entry, verbose_name=_("entry"), on_delete=models.CASCADE, related_name="playback_states"
    )
    # django-types knows a foreign key's column only from an annotation.
    user_id: int
    entry_id: int
    status = models.CharField(
        _("status"), max_length=16, choices=PlaybackStatus.choices, default=PlaybackStatus.NEW
    )
    position = models.FloatField(_("position"), default=0)
    duration = models.FloatField(_("duration"), null=True, blank=True)
    completed_at = models.DateTimeField(_("completed"), null=True, blank=True)
    # The player that may save progress; a save from another session is stale.
    session_id = models.UUIDField(_("session ID"), null=True, blank=True)
    # Increases with every save of the session, so a late save cannot overwrite a newer one.
    sequence = models.PositiveBigIntegerField(_("sequence number"), default=0)
    # Position in the account's queue; None is not queued.
    queue_rank = models.FloatField(_("queue rank"), null=True, blank=True)
    created_at = models.DateTimeField(_("created"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated"), auto_now=True)

    class Meta:
        verbose_name = _("playback state")
        verbose_name_plural = _("playback states")
        constraints = [
            models.UniqueConstraint(fields=["user", "entry"], name="playback_state_unique"),
            models.CheckConstraint(
                condition=Q(status__in=PlaybackStatus.values), name="playback_status_valid"
            ),
            models.CheckConstraint(
                condition=Q(position__gte=0, position__lte=LONGEST), name="playback_position_valid"
            ),
            models.CheckConstraint(
                condition=Q(duration__isnull=True) | Q(duration__gt=0, duration__lte=LONGEST),
                name="playback_duration_valid",
            ),
        ]
        indexes = [
            # The queue: its order, and the first and last rank.
            models.Index(
                fields=["user", "queue_rank"],
                condition=Q(queue_rank__isnull=False),
                name="playback_state_queue",
            ),
            # library.tally() counts these states of each account.
            models.Index(
                fields=["user", "entry"],
                condition=Q(status__in=["new", "in_progress"]) | Q(queue_rank__isnull=False),
                name="playback_state_unfinished",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.entry}"


# Why a platform that is switched off took no new subscription, in words.
PLATFORM_OFF = _("This platform is switched off on this instance. Ask an administrator.")


class Platforms(models.Model):
    """Which platforms take new subscriptions and items. One row, with the primary key 1.

    A platform that is off is not searched; existing subscriptions keep refreshing.
    """

    podcast = models.BooleanField(_("podcasts"), default=True)
    youtube = models.BooleanField("YouTube", default=True)
    peertube = models.BooleanField("PeerTube", default=True)
    mediathek = models.BooleanField(_("Mediathek"), default=True)
    djangotv = models.BooleanField("DjangoTV", default=True)
    ccc = models.BooleanField("media.ccc.de", default=True)

    class Meta:
        verbose_name = verbose_name_plural = _("platforms")
        constraints = [models.CheckConstraint(condition=Q(pk=1), name="platforms_single_row")]

    def __str__(self) -> str:
        return str(_("Platforms"))

    @classmethod
    def load(cls) -> Platforms:
        return cls.objects.get_or_create(pk=1)[0]


EXTENSION_LABEL_LENGTH = 100


class ExtensionGrant(models.Model):
    """A one-time code for connecting a browser extension, bound to its PKCE challenge and its
    redirect URI. The row keeps the code's digest only."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    user_id: int
    code_digest = models.BinaryField(unique=True)
    code_challenge = models.CharField(max_length=43)
    redirect_uri = models.TextField()
    label = models.CharField(max_length=EXTENSION_LABEL_LENGTH)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.label


class ExtensionToken(models.Model):
    """A connected browser extension. The row keeps the token's digest only."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="extension_tokens")
    token_digest = models.BinaryField(unique=True)
    label = models.CharField(max_length=EXTENSION_LABEL_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return self.label


class HubState(models.TextChoices):
    PENDING = "pending"
    ACTIVE = "active"
    DENIED = "denied"


class HubSubscriptionQuerySet(models.QuerySet):
    def live(self):
        """Subscriptions the hub verified, within their lease."""

        return self.filter(state=HubState.ACTIVE, lease_expires_at__gt=timezone.now())


class HubSubscription(models.Model):
    """A shared feed's WebSub subscription at its hub; see sikio.feeds.hub.

    `token` is the last segment of the callback URL. `secret` signs the content the hub pushes.
    A verification by the hub sets the lease and `renew_at`.
    """

    feed = models.OneToOneField(Feed, on_delete=models.CASCADE, related_name="hub_subscription")
    feed_id: int
    token = models.CharField(max_length=64, unique=True)
    secret = models.CharField(max_length=64)
    state = models.CharField(max_length=8, choices=HubState.choices, default=HubState.PENDING)
    requested_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    # Four fifths into the lease, when the hub is asked again.
    renew_at = models.DateTimeField(null=True, blank=True)
    # The video the latest push announced. Until the feed holds it, the feed polls at the base
    # interval, since YouTube's feed can lag behind the push.
    awaiting = models.CharField(max_length=16, blank=True)
    # The latest push; a refresh that started before it leaves the feed due.
    announced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = HubSubscriptionQuerySet.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(state__in=HubState.values), name="hub_subscription_state_valid"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.feed_id}: {self.state}"
