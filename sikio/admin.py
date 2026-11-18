# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.utils.translation import gettext_lazy as _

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


@admin.register(User)
class SikioUserAdmin(UserAdmin):
    fieldsets = (
        *(UserAdmin.fieldsets or ()),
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
class FeedAdmin(admin.ModelAdmin):
    list_display = ("title", "kind", "last_checked_at", "next_check_at", "last_error")
    list_filter = ("kind",)
    search_fields = ("title", "url")
    readonly_fields = ("created_at", "updated_at")
    inlines = (FeedAliasInline,)


@admin.register(Entry)
class EntryAdmin(admin.ModelAdmin):
    list_display = ("title", "feed", "published_at", "short")
    list_filter = ("feed__kind", "short")
    search_fields = ("title", "external_id")
    raw_id_fields = ("feed",)
    readonly_fields = ("created_at", "updated_at")
    date_hierarchy = "published_at"


@admin.register(BlockedEntry)
class BlockedEntryAdmin(admin.ModelAdmin):
    list_display = ("external_id", "feed", "created_at")
    search_fields = ("external_id",)
    raw_id_fields = ("feed",)


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("__str__", "user", "delivery", "paused")
    list_filter = ("delivery", "paused")
    search_fields = ("name", "feed__title", "user__username")
    raw_id_fields = ("user", "feed", "tags")


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ("name", "user")
    search_fields = ("name", "user__username")
    raw_id_fields = ("user",)


@admin.register(PlaybackState)
class PlaybackStateAdmin(admin.ModelAdmin):
    list_display = ("entry", "user", "status", "position", "queue_rank")
    list_filter = ("status",)
    search_fields = ("entry__title", "user__username")
    raw_id_fields = ("user", "entry")


@admin.register(Platforms)
class PlatformsAdmin(admin.ModelAdmin):
    def has_add_permission(self, request) -> bool:
        return not Platforms.objects.exists()

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
