# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import SimpleTestCase
from django.utils.safestring import SafeString

from sikio import notes, pictures


class HtmlNotesTest(SimpleTestCase):
    def test_basic_markup_stays(self):
        html = "<p>One <em>two</em> <strong>three</strong></p><ul><li>four</li></ul>"
        self.assertEqual(notes.render(html, "html"), html)
        self.assertIsInstance(notes.render(html, "html"), SafeString)

    def test_scripts_and_styles_go_with_their_content(self):
        rendered = notes.render("<p>a</p><script>alert(1)</script><style>p{}</style>", "html")
        self.assertEqual(rendered, "<p>a</p>")

    def test_event_handlers_and_script_urls_go(self):
        rendered = notes.render(
            '<p onclick="x()">a <a href="javascript:alert(1)">b</a></p>', "html"
        )
        assert rendered

        self.assertNotIn("onclick", rendered)
        self.assertNotIn("javascript", rendered)

    def test_other_elements_keep_their_text(self):
        self.assertEqual(notes.render("<div><span>text</span></div>", "html"), "text")

    def test_links_open_in_a_new_tab(self):
        rendered = notes.render('<a href="https://example.org/" target="_self">x</a>', "html")
        self.assertEqual(
            rendered,
            '<a href="https://example.org/" target="_blank" rel="noopener noreferrer">x</a>',
        )

    def test_https_images_load_through_the_picture_view(self):
        rendered = notes.render('<img src="https://example.org/a.jpg" alt="A" width="9">', "html")
        proxied = pictures.url(["https://example.org/a.jpg"], "images/nothing.svg")
        self.assertEqual(rendered, f'<img src="{proxied}" alt="A" loading="lazy">')

    def test_other_images_go(self):
        for source in ("http://example.org/a.jpg", "data:image/png;base64,AA", ""):
            with self.subTest(source):
                rendered = notes.render(f'<p>a<img src="{source}"></p>', "html")
                self.assertEqual(rendered, "<p>a</p>")
        self.assertEqual(notes.render("<p>a<img></p>", "html"), "<p>a</p>")

    def test_notes_without_text_or_image_are_none(self):
        for html in ("", "  ", "<p> </p>", "<script>x</script>", '<img src="http://x/a">'):
            with self.subTest(html):
                self.assertIsNone(notes.render(html, "html"))
        self.assertIsNotNone(notes.render('<img src="https://example.org/a.jpg">', "html"))


class TextNotesTest(SimpleTestCase):
    def test_each_line_becomes_a_paragraph(self):
        self.assertEqual(
            notes.render("one\n\n  two  \r\nthree", "text"), "<p>one</p><p>two</p><p>three</p>"
        )

    def test_markup_is_escaped(self):
        self.assertEqual(notes.render("a < b <script>", "text"), "<p>a &lt; b &lt;script&gt;</p>")

    def test_addresses_become_links_without_trailing_punctuation(self):
        rendered = notes.render("See https://example.org/a?b=1&c=2.", "text")

        self.assertEqual(
            rendered,
            '<p>See <a href="https://example.org/a?b=1&amp;c=2" target="_blank"'
            ' rel="noopener noreferrer">https://example.org/a?b=1&amp;c=2</a>.</p>',
        )

    def test_blank_text_is_none(self):
        self.assertIsNone(notes.render(" \n ", "text"))
