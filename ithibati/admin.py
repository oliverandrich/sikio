# SPDX-License-Identifier: AGPL-3.0-or-later
"""An admin site for passkey-only accounts. ithibati.apps.AdminConfig makes it the default."""

from django.contrib import admin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse

from ithibati.confirmation import confirm, confirm_url, is_recent


class AdminSite(admin.AdminSite):
    """Staff with a passkey confirmation, renewed while they work; no password form."""

    def has_permission(self, request) -> bool:
        if not (super().has_permission(request) and is_recent(request)):
            return False
        # Each admin request renews the confirmation, so it lapses after idle minutes only.
        confirm(request)
        return True

    def login(self, request, extra_context=None):
        # Django's admin sends every refused request here, with the page it wanted as next.
        next_url = request.GET.get("next") or reverse("admin:index", current_app=self.name)
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(next_url, reverse("ithibati:login"))
        if not (user.is_active and getattr(user, "is_staff", False)):
            raise PermissionDenied
        return redirect(confirm_url(next_url))
