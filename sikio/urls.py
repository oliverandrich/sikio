# SPDX-License-Identifier: AGPL-3.0-or-later
# URL Configuration
# https://docs.djangoproject.com/en/6.1/topics/http/urls/

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic import TemplateView

from sikio import views

urlpatterns = [
    # Our urls
    path("", TemplateView.as_view(template_name="home.html")),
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
    # Django browser reload
    path("__reload__/", include("django_browser_reload.urls")),
]

# Static files from the app directories in DEBUG. serve_static checks DEBUG per request and
# returns 404 without it; granian serves STATIC_ROOT in production.
if not urlsplit(settings.STATIC_URL).netloc:
    prefix = re.escape(settings.STATIC_URL.lstrip("/"))
    urlpatterns += [re_path(rf"^{prefix}(?P<path>.*)$", views.serve_static)]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
