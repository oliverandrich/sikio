# SPDX-License-Identifier: AGPL-3.0-or-later
from model_bakery import baker

from sikio.models import Feed, User
from tests.browser import BrowserTestCase

# Each of Sikio's colours with the admin's variable that takes it.
SHARED = {
    "--color-ground": "--body-bg",
    "--color-ink": "--body-fg",
    "--color-muted": "--body-quiet-color",
    "--color-line": "--hairline-color",
    "--color-edge": "--border-color",
    "--color-accent": "--default-button-bg",
    "--color-on-accent": "--button-fg",
    "--color-selection": "--selected-bg",
    "--color-signal": "--accent",
    "--color-danger": "--error-fg",
}
# A variable's text can hold light-dark(), so an element has to compute the colour.
COLOURS = """names => names.map(name => {
    const probe = document.body.appendChild(document.createElement("i"));
    probe.style.color = `var(${name})`;
    const color = getComputedStyle(probe).color;
    probe.remove();
    return color;
})"""


class AdminColoursTest(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in(baker.make(User, is_staff=True, is_superuser=True), confirmed=True)

    def colours(self, path: str, names) -> list[str]:
        self.page.goto(self.url(path))
        return self.page.evaluate(COLOURS, list(names))

    def test_the_admin_takes_sikios_colours(self):
        for scheme in ("light", "dark"):
            with self.subTest(scheme):
                self.page.emulate_media(color_scheme=scheme)
                ours = self.colours("/about/", SHARED)
                admin = self.colours("/admin/", SHARED.values())

                self.assertEqual(
                    dict(zip(SHARED, admin, strict=True)), dict(zip(SHARED, ours, strict=True))
                )

    def test_links_carry_sikios_underline(self):
        baker.make(Feed, title="Small Hours")
        signal = self.colours("/about/", ["--color-signal"])[0]
        self.page.goto(self.url("/admin/sikio/feed/"))
        link = self.page.get_by_role("link", name="Small Hours")
        colour = link.evaluate("element => getComputedStyle(element).textDecorationColor")

        self.assertEqual(colour, signal)

    def test_the_admins_theme_switch_overrides_the_system(self):
        self.page.emulate_media(color_scheme="dark")
        dark = self.colours("/about/", ["--color-ground"])
        self.page.emulate_media(color_scheme="light")
        light = self.colours("/about/", ["--color-ground"])
        self.assertNotEqual(light, dark)

        self.page.goto(self.url("/admin/"))
        for theme, system, expected in (("dark", "light", dark), ("light", "dark", light)):
            with self.subTest(theme):
                self.page.emulate_media(color_scheme=system)
                self.page.evaluate("theme => localStorage.setItem('theme', theme)", theme)
                self.assertEqual(self.colours("/admin/", ["--body-bg"]), expected)
