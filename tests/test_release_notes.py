# SPDX-License-Identifier: AGPL-3.0-or-later
import io
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

from django.test import SimpleTestCase

SCRIPT = Path(__file__).resolve().parent.parent / ".mise" / "tasks" / "release-notes"


def load_script():
    # The task has no .py suffix, so the import system needs an explicit loader.
    loader = SourceFileLoader("release_notes", str(SCRIPT))
    spec = spec_from_loader("release_notes", loader)
    assert spec is not None
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


release_notes = load_script()

CHANGELOG = """# Changelog

Intro.

## [Unreleased]

### Fixed

- Something pending.

## [0.11.0] - 2026-12-12

### Changed

- The worker queues the recurring tasks.
  [docs/compose.yaml](docs/compose.yaml) shows the setup.
- See [Using Sikio](docs/usage.md#moving) and [the site](https://sikio.example/).

## [0.10.0] - 2026-12-05

### Changed

- Rewritten.

[Unreleased]: https://github.com/owner/repo/compare/v0.11.0...HEAD
[0.11.0]: https://github.com/owner/repo/compare/v0.10.0...v0.11.0
"""


class SectionTest(SimpleTestCase):
    def test_returns_the_body_of_the_version(self):
        body = release_notes.section(CHANGELOG, "0.11.0")
        self.assertTrue(body.startswith("### Changed\n"))
        self.assertIn("The worker queues the recurring tasks.", body)
        self.assertNotIn("Rewritten.", body)

    def test_the_last_version_ends_before_the_link_definitions(self):
        body = release_notes.section(CHANGELOG, "0.10.0")
        self.assertEqual(body, "### Changed\n\n- Rewritten.")

    def test_a_missing_version_has_no_section(self):
        self.assertIsNone(release_notes.section(CHANGELOG, "0.12.0"))

    def test_a_version_matches_only_itself(self):
        self.assertIsNone(release_notes.section(CHANGELOG, "0.1"))


class AbsoluteLinksTest(SimpleTestCase):
    base = "https://github.com/owner/repo/blob/v0.11.0/"

    def test_relative_links_point_at_the_tag(self):
        text = release_notes.absolute_links("[a](docs/usage.md#moving)", self.base)
        self.assertEqual(
            text, "[a](https://github.com/owner/repo/blob/v0.11.0/docs/usage.md#moving)"
        )

    def test_absolute_links_and_anchors_stay(self):
        text = "[a](https://sikio.example/) [b](#upgrading) [c](mailto:a@b.c)"
        self.assertEqual(release_notes.absolute_links(text, self.base), text)


class MainTest(SimpleTestCase):
    def run_main(self, *args: str) -> tuple[int, str, str]:
        changelog = Path(self.enterContext(tempfile.TemporaryDirectory())) / "CHANGELOG.md"
        changelog.write_text(CHANGELOG)
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = release_notes.main(
                [*args, "--repository", "owner/repo", "--changelog", str(changelog)]
            )

        return code, stdout.getvalue(), stderr.getvalue()

    def test_prints_the_notes_of_a_tag(self):
        code, stdout, _ = self.run_main("v0.11.0")
        self.assertEqual(code, 0)
        self.assertIn("(https://github.com/owner/repo/blob/v0.11.0/docs/compose.yaml)", stdout)

    def test_takes_a_version_without_its_v(self):
        code, stdout, _ = self.run_main("0.11.0")
        self.assertEqual(code, 0)
        self.assertIn("/blob/v0.11.0/", stdout)

    def test_a_pre_release_takes_the_unreleased_section(self):
        code, stdout, _ = self.run_main("v0.12.0-rc.1")
        self.assertEqual(code, 0)
        self.assertIn("Something pending.", stdout)

    def test_a_release_without_a_section_fails(self):
        code, stdout, stderr = self.run_main("v0.12.0")
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("0.12.0", stderr)
