# SPDX-License-Identifier: AGPL-3.0-or-later
import re
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.template import Context, Template
from django.test import TestCase, override_settings
from django.urls import include, path
from model_bakery import baker

from tests.utils import evaluate_settings


def forbidden(request):
    raise PermissionDenied


def bad_request(request):
    raise SuspiciousOperation


def broken(request):
    raise RuntimeError("probe")


urlpatterns = [
    path("probe/403/", forbidden),
    path("probe/400/", bad_request),
    path("probe/500/", broken),
    path("", include("sikio.urls")),
]


class ShellTest(TestCase):
    def test_page_content_is_the_swap_target_and_the_history_element(self):
        page = self.client.get("/login/")

        self.assertContains(page, '<main id="page-content" hx-history-elt')
        # Boosted requests alone swap it; other htmx requests keep their own target.
        self.assertContains(
            page, 'hx-boost:inherited="target:#page-content select:#page-content swap:outerHTML"'
        )
        self.assertNotContains(page, "hx-target:inherited")

    def test_title_carries_the_product_name(self):
        self.assertContains(self.client.get("/login/"), " · Sikio</title>")

    def test_head_links_icons_manifest_and_font(self):
        page = self.client.get("/login/")
        self.assertContains(page, '<link rel="manifest" href="/manifest.webmanifest">')
        self.assertContains(page, "images/favicon.svg")
        self.assertContains(page, "images/apple-touch-icon.png")
        self.assertContains(page, "fonts/ibm-plex-sans/ibm-plex-sans-latin-wght-normal.woff2")

    def test_an_installed_app_draws_under_the_status_bar(self):
        self.assertContains(
            self.client.get("/login/"),
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
        )

    def test_scripts_load_as_module(self):
        self.assertContains(
            self.client.get("/login/"), '<script type="module" src="/static/js/app.js">'
        )

    def test_no_player_dock_without_an_account(self):
        self.assertNotContains(self.client.get("/login/"), 'id="player-dock"')

    def test_player_dock_sits_beside_the_page_content(self):
        self.client.force_login(baker.make("sikio.User"))
        page = self.client.get("/").content.decode()
        self.assertIn('id="player-dock"', page)
        # The dock must stay outside the swap target, or a boosted request replaces it.
        self.assertGreater(page.index('id="player-dock"'), page.index("</main>"))


class ManifestTest(TestCase):
    def test_manifest_names_the_app_and_hashed_icons(self):
        response = self.client.get("/manifest.webmanifest")
        self.assertEqual(response["Content-Type"], "application/manifest+json")

        manifest = response.json()
        self.assertEqual(manifest["name"], "Sikio")
        self.assertEqual(
            [icon["src"] for icon in manifest["icons"]],
            [
                "/static/images/icon-192.png",
                "/static/images/icon-512.png",
                "/static/images/icon-512.png",
            ],
        )


@override_settings(ROOT_URLCONF="tests.test_layout")
class ErrorPageTest(TestCase):
    def assert_page_in_layout(self, url, status):
        self.client.raise_request_exception = False
        response = self.client.get(url)
        self.assertEqual(response.status_code, status)
        # A boosted request swaps #page-content; without it the swap target vanishes.
        self.assertContains(response, '<main id="page-content"', status_code=status)
        self.assertContains(response, " · Sikio</title>", status_code=status)

    def test_404(self):
        self.assert_page_in_layout("/missing/", 404)

    def test_403(self):
        self.assert_page_in_layout("/probe/403/", 403)

    def test_400(self):
        self.assert_page_in_layout("/probe/400/", 400)

    def test_500(self):
        self.assert_page_in_layout("/probe/500/", 500)


class IconTest(TestCase):
    def test_lucide_icons_render_without_load(self):
        rendered = Template('{% lucide "play" size=16 class="size-4" %}').render(Context())
        self.assertIn("<svg", rendered)
        self.assertIn('class="size-4"', rendered)


class StylesTest(TestCase):
    def test_tailwind_builds_from_the_project_source(self):
        self.assertEqual(evaluate_settings()["TAILWIND_CLI_SRC_CSS"], "sikio/styles/app.css")

    def test_font_urls_resolve_from_the_built_stylesheet(self):
        # Tailwind keeps url() as written; tailwind.css lies in assets/css.
        base = Path(settings.BASE_DIR)
        source = (base / "sikio/styles/app.css").read_text()
        urls = re.findall(r"url\(([^)]+)\)", source)

        self.assertTrue(urls)
        for url in urls:
            self.assertTrue((base / "assets/css" / url.strip("\"'")).resolve().is_file(), url)


class FaviconTest(TestCase):
    def test_the_root_favicon_leads_to_the_static_one(self):
        # Safari asks for /favicon.ico whatever the page links. Temporary: the hashed name
        # of the static file changes with the icon.
        response = self.client.get("/favicon.ico")
        self.assertRedirects(
            response, "/static/images/favicon.ico", status_code=302, fetch_redirect_response=False
        )
