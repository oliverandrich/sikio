# SPDX-License-Identifier: AGPL-3.0-or-later
from typing import NoReturn

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group
from django.db.models import QuerySet
from django.http import Http404, HttpRequest
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from sikio.feeds import store
from sikio.models import (
    BlockedEntry,
    Entry,
    Feed,
    FeedAlias,
    PlaybackState,
    Platforms,
    Subscription,
    Tag,
    User,
)

# An administrator is a superuser, so groups and single permissions change nothing. Accounts sign
# in with passkeys, so a password would be of no use.
admin.site.unregister(Group)
UNUSED = {"groups", "password", "user_permissions"}


class SikioCreates(admin.ModelAdmin):
    """Rows that Sikio creates itself, such as through a subscription or a refresh."""

    def has_add_permission(self, request) -> bool:
        return False


@admin.register(User)
class SikioUserAdmin(UserAdmin):
    fieldsets = (
        *(
            (name, {**options, "fields": [f for f in options["fields"] if f not in UNUSED]})
            for name, options in UserAdmin.fieldsets or ()
        ),
        (
            _("Preferences"),
            {
                "fields": (
                    "play_on",
                    "start_view",
                    "start_tag",
                    "locale",
                    "subscriptions_shown",
                    "subscriptions_order",
                )
            },
        ),
        (_("Starred and saved"), {"fields": ("favourites", "saved")}),
    )
    # A select of every tag or entry would load the whole table.
    raw_id_fields = ("start_tag", "favourites", "saved")
    list_filter = ("is_staff", "is_superuser", "is_active")

    def user_change_password(self, *args, **kwargs) -> NoReturn:
        raise Http404

    def has_add_permission(self, request) -> bool:
        # Accounts join through an invitation; an account added here would have no passkey.
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        # An administrator removes other accounts, never their own; the bulk action checks
        # this for every selected account.
        if obj is not None and obj.pk == request.user.pk:
            return False
        return super().has_delete_permission(request, obj)


class FeedAliasInline(admin.TabularInline):
    model = FeedAlias
    extra = 0


@admin.register(Feed)
class FeedAdmin(SikioCreates):
    list_display = ("title", "kind", "last_checked_at", "next_check_at", "last_error")
    list_filter = ("kind",)
    search_fields = ("title", "url")
    readonly_fields = ("created_at", "updated_at", "blocked")
    inlines = (FeedAliasInline,)

    @admin.display(description=_("Blocked entries"))
    def blocked(self, feed: Feed) -> str:
        """A link to the entries removed from this feed; deleting a block lets a refresh add it."""

        if feed.pk is None:
            return "-"
        url = reverse("admin:sikio_blockedentry_changelist")
        count = BlockedEntry.objects.filter(feed=feed).count()
        return format_html('<a href="{}?feed__id__exact={}">{}</a>', url, feed.pk, count)


@admin.register(Entry)
class EntryAdmin(SikioCreates):
    """Deleting an entry removes it for everyone and blocks it in its feed."""

    list_display = ("title", "feed", "published_at", "short")
    list_filter = ("feed__kind", "short")
    search_fields = ("title", "external_id")
    raw_id_fields = ("feed",)
    readonly_fields = ("created_at", "updated_at")
    date_hierarchy = "published_at"
    delete_confirmation_template = "admin/sikio/entry/delete_confirmation.html"
    delete_selected_confirmation_template = "admin/sikio/entry/delete_selected_confirmation.html"

    def delete_model(self, request: HttpRequest, obj: Entry) -> None:
        store.remove_entries(Entry.objects.filter(pk=obj.pk))

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet[Entry]) -> None:
        store.remove_entries(queryset)


@admin.register(BlockedEntry)
class BlockedEntryAdmin(SikioCreates):
    list_display = ("external_id", "feed", "created_at")
    search_fields = ("external_id",)
    raw_id_fields = ("feed",)


@admin.register(Subscription)
class SubscriptionAdmin(SikioCreates):
    list_display = ("__str__", "user", "delivery", "paused")
    list_filter = ("delivery", "paused")
    search_fields = ("name", "feed__title", "user__username", "user__email")
    raw_id_fields = ("user", "feed", "tags")


@admin.register(Tag)
class TagAdmin(SikioCreates):
    list_display = ("name", "user")
    search_fields = ("name", "user__username", "user__email")
    raw_id_fields = ("user",)


@admin.register(PlaybackState)
class PlaybackStateAdmin(SikioCreates):
    list_display = ("entry", "user", "status", "position", "queue_rank")
    list_filter = ("status",)
    search_fields = ("entry__title", "user__username", "user__email")
    raw_id_fields = ("user", "entry")


@admin.register(Platforms)
class PlatformsAdmin(admin.ModelAdmin):
    def has_add_permission(self, request) -> bool:
        return not Platforms.objects.exists()

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
