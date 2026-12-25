# SPDX-License-Identifier: AGPL-3.0-or-later
import re

from django.test import TestCase


def policy(response) -> dict[str, list[str]]:
    """The Content-Security-Policy header as a directive → sources mapping."""

    directives = {}
    for part in response["Content-Security-Policy"].split(";"):
        name, *sources = part.split()
        directives[name] = sources
    return directives


class ContentSecurityPolicyTest(TestCase):
    def test_pages_send_the_policy(self):
        directives = policy(self.client.get("/login/"))

        self.assertEqual(directives["default-src"], ["'self'"])
        self.assertEqual(directives["object-src"], ["'none'"])
        self.assertEqual(directives["base-uri"], ["'self'"])
        self.assertEqual(directives["form-action"], ["'self'"])
        self.assertEqual(directives["frame-ancestors"], ["'none'"])

    def test_scripts_come_from_the_site_and_the_youtube_api_only(self):
        # The YouTube IFrame API is the one external script; nothing inline runs.
        self.assertEqual(
            policy(self.client.get("/login/"))["script-src"], ["'self'", "https://www.youtube.com"]
        )

    def test_the_player_may_load_media_from_any_https_server(self):
        directives = policy(self.client.get("/login/"))

        # Podcast audio, PeerTube video and broadcaster films live on any host; hls.js uses blob:.
        self.assertEqual(directives["media-src"], ["'self'", "https:", "blob:"])
        # hls.js fetches playlists and segments, and the player reports PeerTube views.
        self.assertEqual(directives["connect-src"], ["'self'", "https:"])
        self.assertEqual(directives["frame-src"], ["https://www.youtube-nocookie.com"])

    def test_pictures_come_through_the_site(self):
        self.assertEqual(policy(self.client.get("/login/"))["img-src"], ["'self'", "data:"])

    def test_pages_have_no_inline_script(self):
        page = self.client.get("/login/").content.decode()
        scripts = re.findall(r"<script\b[^>]*>", page)
        self.assertTrue(scripts)
        for tag in scripts:
            self.assertIn(" src=", tag)

    def test_referrer_goes_to_the_site_only(self):
        # "no-referrer" makes Firefox and Safari send "Origin: null", which fails the CSRF check.
        self.assertEqual(self.client.get("/login/")["Referrer-Policy"], "same-origin")
