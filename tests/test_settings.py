# SPDX-License-Identifier: AGPL-3.0-or-later
from pathlib import Path

from django.conf import settings
from django.core.files.storage import FileSystemStorage, default_storage
from django.test import SimpleTestCase, TestCase

from sikio.checks import (
    check_account_identity,
    check_feed_settings,
    check_mediathek_url,
    check_peertube_search_url,
    check_site_url,
    check_source_url,
)
from tests.utils import PACKAGE, evaluate_settings


class StoragesTest(SimpleTestCase):
    def test_default_storage_is_configured(self):
        # Setting STORAGES replaces Django's defaults, so "default" must be listed explicitly.
        self.assertIsInstance(default_storage, FileSystemStorage)


class MediaRootSettingTest(SimpleTestCase):
    def test_media_in_the_project_by_default(self):
        media_root = evaluate_settings()["MEDIA_ROOT"]
        self.assertEqual(Path(media_root), Path(settings.BASE_DIR) / "media")

    def test_media_root_selects_the_directory(self):
        media_root = evaluate_settings(MEDIA_ROOT="/data/media")["MEDIA_ROOT"]
        self.assertEqual(Path(media_root), Path("/data/media"))

    def test_a_relative_media_root_starts_at_the_project(self):
        media_root = evaluate_settings(MEDIA_ROOT="uploads")["MEDIA_ROOT"]
        self.assertEqual(Path(media_root), Path(settings.BASE_DIR) / "uploads")

    def test_an_empty_media_root_does_not_name_the_project(self):
        # /media/ would otherwise serve the project directory, .env included.
        media_root = evaluate_settings(MEDIA_ROOT="")["MEDIA_ROOT"]
        self.assertEqual(Path(media_root), Path(settings.BASE_DIR) / "media")


class DatabaseSettingTest(SimpleTestCase):
    def test_local_postgresql_by_default(self):
        database = evaluate_settings()["DATABASES"]["default"]
        self.assertEqual(database["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(database["NAME"], PACKAGE)

    def test_database_url_selects_the_database(self):
        url = "postgres://app:secret@db.example.com:5433/shop"
        database = evaluate_settings(DATABASE_URL=url)["DATABASES"]["default"]

        self.assertEqual(
            (database["HOST"], database["PORT"], database["NAME"], database["USER"]),
            ("db.example.com", 5433, "shop", "app"),
        )

    def test_connection_pool_by_default(self):
        database = evaluate_settings()["DATABASES"]["default"]
        self.assertEqual(database["OPTIONS"]["pool"], {"min_size": 1, "max_size": 10})

    def test_pool_size_comes_from_the_environment(self):
        environ = {"DATABASE_POOL_MIN_SIZE": "2", "DATABASE_POOL_MAX_SIZE": "20"}
        database = evaluate_settings(**environ)["DATABASES"]["default"]
        self.assertEqual(database["OPTIONS"]["pool"], {"min_size": 2, "max_size": 20})

    def test_database_pool_turns_the_pool_off(self):
        # PgBouncer in transaction mode needs Django's pool off.
        database = evaluate_settings(DATABASE_POOL="false")["DATABASES"]["default"]
        self.assertNotIn("pool", database.get("OPTIONS", {}))


class EventsSettingTest(SimpleTestCase):
    def test_retention_defaults_to_a_day(self):
        self.assertEqual(evaluate_settings()["PG_SSE"]["RETENTION_HOURS"], 24)

    def test_retention_comes_from_the_environment(self):
        pg_sse = evaluate_settings(EVENTS_RETENTION_HOURS="72")["PG_SSE"]
        self.assertEqual(pg_sse["RETENTION_HOURS"], 72)


class TailwindSettingTest(SimpleTestCase):
    def test_daisyui_is_off(self):
        self.assertIs(evaluate_settings()["TAILWIND_CLI_USE_DAISY_UI"], False)


class SiteUrlSettingTest(SimpleTestCase):
    def test_debug_defaults_to_the_local_server(self):
        self.assertEqual(evaluate_settings(DEBUG="true")["SITE_URL"], "http://localhost:8000")

    def test_comes_from_the_environment_without_a_trailing_slash(self):
        site_url = evaluate_settings(DEBUG="false", SITE_URL="https://sikio.example/")["SITE_URL"]
        self.assertEqual(site_url, "https://sikio.example")


class SiteUrlCheckTest(SimpleTestCase):
    def errors(self, site_url, *, debug=False):
        with self.settings(SITE_URL=site_url, DEBUG=debug):
            return [error.id for error in check_site_url(None)]

    def test_an_https_origin_passes(self):
        self.assertEqual(self.errors("https://sikio.example"), [])

    def test_is_required_outside_debug(self):
        # WebAuthn binds every passkey to this origin, so a guess would lock accounts out.
        self.assertEqual(self.errors(""), ["sikio.E001"])

    def test_must_be_https_outside_debug(self):
        self.assertEqual(self.errors("http://sikio.example"), ["sikio.E001"])

    def test_must_be_an_origin_without_a_path(self):
        self.assertEqual(self.errors("https://sikio.example/app"), ["sikio.E001"])

    def test_debug_accepts_plain_http(self):
        self.assertEqual(self.errors("http://localhost:8000", debug=True), [])


class FeedSettingsTest(SimpleTestCase):
    def test_feeds_are_checked_hourly_by_default(self):
        self.assertEqual(evaluate_settings()["FEED_POLL_MINUTES"], 60)

    def test_poll_minutes_come_from_the_environment(self):
        self.assertEqual(evaluate_settings(FEED_POLL_MINUTES="15")["FEED_POLL_MINUTES"], 15)

    def test_debug_keeps_pictures_in_the_project(self):
        directory = evaluate_settings(DEBUG="true")["PICTURE_CACHE_DIR"]
        self.assertEqual(directory, evaluate_settings()["BASE_DIR"] / "cache" / "pictures")

    def test_production_names_no_picture_directory_by_default(self):
        self.assertIsNone(evaluate_settings(DEBUG="false")["PICTURE_CACHE_DIR"])

    def test_picture_directory_comes_from_the_environment(self):
        settings = evaluate_settings(DEBUG="false", PICTURE_CACHE_DIR="/var/lib/sikio/pictures")
        self.assertEqual(settings["PICTURE_CACHE_DIR"], Path("/var/lib/sikio/pictures"))


class FeedSettingsCheckTest(SimpleTestCase):
    def errors(self, minutes: int = 60, directory: Path | None = Path("/srv/pictures")):
        with self.settings(FEED_POLL_MINUTES=minutes, PICTURE_CACHE_DIR=directory):
            return [error.id for error in check_feed_settings(None)]

    def test_valid_settings_pass(self):
        self.assertEqual(self.errors(), [])

    def test_poll_minutes_below_the_scheduler_interval_are_refused(self):
        # claim_due_feeds runs every five minutes, so a shorter interval cannot hold.
        self.assertEqual(self.errors(minutes=4), ["sikio.E002"])
        self.assertEqual(self.errors(minutes=5), [])

    def test_a_picture_directory_is_required(self):
        self.assertEqual(self.errors(directory=None), ["sikio.E003"])

    def test_the_picture_directory_must_be_absolute(self):
        self.assertEqual(self.errors(directory=Path("pictures")), ["sikio.E003"])


class SourceUrlTest(SimpleTestCase):
    def errors(self, source_url: str) -> list[str | None]:
        with self.settings(SOURCE_URL=source_url):
            return [error.id for error in check_source_url(None)]

    def test_defaults_to_the_project_and_comes_from_the_environment(self):
        self.assertEqual(
            evaluate_settings()["SOURCE_URL"], "https://github.com/oliverandrich/sikio"
        )
        source_url = evaluate_settings(SOURCE_URL="https://code.example/sikio")["SOURCE_URL"]
        self.assertEqual(source_url, "https://code.example/sikio")

    def test_must_be_an_absolute_http_or_https_url(self):
        # AGPL section 13: a link that goes nowhere offers no source.
        self.assertEqual(self.errors("https://code.example/sikio"), [])
        self.assertEqual(self.errors("http://code.example/sikio"), [])
        for invalid in ("", "code.example/sikio", "ftp://code.example/sikio", "https://"):
            with self.subTest(invalid or "empty"):
                self.assertEqual(self.errors(invalid), ["sikio.E004"])


class PeerTubeSearchUrlTest(SimpleTestCase):
    def errors(self, url: str) -> list[str | None]:
        with self.settings(PEERTUBE_SEARCH_URL=url):
            return [error.id for error in check_peertube_search_url(None)]

    def test_defaults_to_sepia_search_and_drops_a_trailing_slash(self):
        self.assertEqual(
            evaluate_settings()["PEERTUBE_SEARCH_URL"], "https://search.joinpeertube.org"
        )
        configured = evaluate_settings(PEERTUBE_SEARCH_URL="https://index.example.org/")
        self.assertEqual(configured["PEERTUBE_SEARCH_URL"], "https://index.example.org")

    def test_must_be_an_https_origin_on_the_default_port(self):
        self.assertEqual(self.errors("https://index.example.org"), [])

        invalid = (
            "",
            "http://index.example.org",
            "https://index.example.org:8443",
            "https://index.example.org/search",
            "index.example.org",
            "https://index.example.org:abc",
            "https://index.example.org?a=b",
            "https://index.example.org#top",
            "https://user:secret@index.example.org",
        )

        for url in invalid:
            with self.subTest(url=url):
                self.assertEqual(self.errors(url), ["sikio.E008"])


class MediathekUrlTest(SimpleTestCase):
    def errors(self, url: str) -> list[str | None]:
        with self.settings(MEDIATHEK_URL=url):
            return [error.id for error in check_mediathek_url(None)]

    def test_defaults_to_the_public_instance_and_drops_a_trailing_slash(self):
        self.assertEqual(evaluate_settings()["MEDIATHEK_URL"], "https://mediathekviewweb.de")
        configured = evaluate_settings(MEDIATHEK_URL="https://mvw.example.org/")
        self.assertEqual(configured["MEDIATHEK_URL"], "https://mvw.example.org")

    def test_must_be_an_https_origin_on_the_default_port(self):
        self.assertEqual(self.errors("https://mvw.example.org"), [])
        for url in ("http://mvw.example.org", "https://mvw.example.org/api", "mvw.example.org"):
            with self.subTest(url=url):
                self.assertEqual(self.errors(url), ["sikio.E009"])


class AccountIdentityTest(SimpleTestCase):
    def test_accounts_are_named_by_default_and_addressed_on_request(self):
        self.assertEqual(evaluate_settings()["ACCOUNT_IDENTITY"], "username")
        self.assertEqual(evaluate_settings(ACCOUNT_IDENTITY="email")["ACCOUNT_IDENTITY"], "email")

    def test_another_value_is_refused(self):
        for value, errors in (("username", []), ("email", []), ("mail", ["sikio.E005"])):
            with self.subTest(value=value), self.settings(ACCOUNT_IDENTITY=value):
                self.assertEqual([error.id for error in check_account_identity(None)], errors)


class BehindProxyTest(SimpleTestCase):
    def test_outside_debug_the_proxy_names_the_scheme_and_cookies_stay_on_https(self):
        production = evaluate_settings(DEBUG="false")
        self.assertEqual(production["SECURE_PROXY_SSL_HEADER"], ("HTTP_X_FORWARDED_PROTO", "https"))
        self.assertTrue(production["SESSION_COOKIE_SECURE"])
        self.assertTrue(production["CSRF_COOKIE_SECURE"])
        self.assertTrue(production["SECURE_SSL_REDIRECT"])

        development = evaluate_settings(DEBUG="true")
        self.assertIsNone(development.get("SECURE_PROXY_SSL_HEADER"))
        self.assertFalse(development["SESSION_COOKIE_SECURE"])


class ProxiedPostTest(TestCase):
    """Caddy terminates TLS; the browser's Origin is https while the request reaches Django over
    plain HTTP."""

    def test_a_post_from_the_https_origin_passes_the_csrf_check(self):
        from django.test import Client, override_settings

        with override_settings(
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            ALLOWED_HOSTS=["sikio.test"],
        ):
            client = Client(enforce_csrf_checks=True)
            client.get("/login/", headers={"Host": "sikio.test", "X-Forwarded-Proto": "https"})
            token = client.cookies["csrftoken"].value
            answer = client.post(
                "/auth/authentication/options/",
                "{}",
                content_type="application/json",
                headers={
                    "Host": "sikio.test",
                    "X-Forwarded-Proto": "https",
                    "Origin": "https://sikio.test",
                    "X-CSRFToken": token,
                },
            )

        self.assertEqual(answer.status_code, 200)


class SuiteSettingsTest(SimpleTestCase):
    """The suite runs alike with or without a development .env, as in CI."""

    def test_the_suite_needs_no_picture_directory_and_speaks_plain_http(self):
        from sikio.test_runner import suite_settings

        overrides = suite_settings().options
        self.assertTrue(overrides["PICTURE_CACHE_DIR"].is_absolute())
        self.assertFalse(overrides["SECURE_SSL_REDIRECT"])
