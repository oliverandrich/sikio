# SPDX-License-Identifier: AGPL-3.0-or-later
"""The project's URLs with a page at / that renders base.html.

Tests of the page infrastructure, such as htmx, CSRF and the CSP, need a page with base.html.
The project's own / may redirect or need a login, so these tests use this URLconf instead.
"""

from django.urls import path
from django.views.generic import TemplateView
from sikio.urls import urlpatterns as project_urlpatterns

# First, so it wins over the project's own "".
urlpatterns = [path("", TemplateView.as_view(template_name="base.html")), *project_urlpatterns]
