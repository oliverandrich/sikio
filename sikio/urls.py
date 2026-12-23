# SPDX-License-Identifier: AGPL-3.0-or-later
# URL Configuration
# https://docs.djangoproject.com/en/6.1/topics/http/urls/

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path, register_converter
from django.views.generic import TemplateView

from sikio import (
    account,
    api,
    extensions,
    paths,
    player,
    sources,
    subscriptions,
    views,
    websub,
)

register_converter(paths.NamedConverter, "named")
register_converter(paths.ListConverter, "list")

# See sikio.paths for the grammar; paths.library_path() builds these URLs.
library = [
    path("", views.library, name="start"),
    path("<list:status>/", views.library),
    path("<list:status>/<named:item>/", views.library),
    path("subscriptions/shown/", views.subscriptions_shown, name="subscriptions-shown"),
]
for place in ("feed", "tag"):
    prefix = f"{place}s/<named:{place}>/"
    library += [
        path(prefix, views.library),
        path(f"{prefix}<list:status>/", views.library),
        path(f"{prefix}<named:item>/", views.library),
        path(f"{prefix}<list:status>/<named:item>/", views.library),
    ]

player_urls = [
    path("", player.rejoin, name="rejoin"),
    path("start/", player.start, name="start"),
    path("progress/", player.progress, name="progress"),
    path("next/", player.next_entry, name="next"),
    path("close/", player.close, name="close"),
    path("check/", player.check, name="check"),
]

urlpatterns = [
    path("player/", include((player_urls, "player"))),
    # sikio-extension's contract: these paths end without a slash.
    path("api/v1/token", api.token, name="api-token"),
    path("api/v1/subscriptions", api.subscriptions, name="api-subscriptions"),
    path("api/v1/subscriptions/match", api.match, name="api-match"),
    path("api/v1/lookup", api.lookup, name="api-lookup"),
    path("api/v1/items", api.items, name="api-items"),
    path("api/v1/pictures/<str:reference>", api.picture, name="api-picture"),
    path("extension/connect", extensions.connect, name="extension-connect"),
    path("extension/connected", extensions.connected, name="extension-connected"),
    path("websub/<str:token>", websub.callback, name="websub"),
    path("extension/sign-in/", extensions.sign_in, name="extension-sign-in"),
    path("account/extensions/", extensions.extensions_page, name="extensions"),
    path(
        "account/extensions/<int:pk>/disconnect/",
        extensions.disconnect,
        name="disconnect-extension",
    ),
    path("account/settings/", account.settings_page, name="settings"),
    path("about/", views.about, name="about"),
    path("add/", sources.add_source, name="add"),
    path("subscriptions/", subscriptions.subscriptions_page, name="subscriptions"),
    path("subscriptions/import/", subscriptions.import_page, name="import-opml"),
    path("subscriptions.opml", subscriptions.export_opml, name="export-opml"),
    path("subscriptions/library/", subscriptions.transfer_page, name="transfer"),
    path("library.json", subscriptions.export_library, name="export-library"),
    path("library/", views.places, name="places"),
    path("", include((library, "library"))),
    path("favicon.ico", views.favicon),
    path("pictures/<str:reference>", views.picture, name="picture"),
    # A template, so the icon URLs carry the static files' hashed names.
    path(
        "manifest.webmanifest",
        TemplateView.as_view(
            template_name="manifest.webmanifest", content_type="application/manifest+json"
        ),
        name="manifest",
    ),
    # Admin area
    path("admin/", admin.site.urls),
    path("", include("ithibati.urls")),
    path("events/", include("django_pg_sse.urls")),
    # Django browser reload; the first path replaces the package's own view of the stream.
    path("__reload__/events/", views.reload_events),
    path("__reload__/", include("django_browser_reload.urls")),
]

# Static files from the app directories in DEBUG. serve_static checks DEBUG per request and
# returns 404 without it; asgi.py serves STATIC_ROOT in production.
if not urlsplit(settings.STATIC_URL).netloc:
    prefix = re.escape(settings.STATIC_URL.lstrip("/"))
    urlpatterns += [re_path(rf"^{prefix}(?P<path>.*)$", views.serve_static)]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
