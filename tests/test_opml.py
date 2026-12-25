# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import SimpleTestCase, TestCase
from model_bakery import baker

from sikio import opml
from sikio.models import Feed, Subscription, Tag, User


def document(body: str) -> bytes:
    return f'<?xml version="1.0"?><opml version="2.0"><head/><body>{body}</body></opml>'.encode()


def outline(url: str, title: str = "Show") -> str:
    return f'<outline type="rss" text="{title}" xmlUrl="{url}"/>'


class ParseTest(SimpleTestCase):
    def test_sources_take_the_names_of_their_folders_as_tags(self):
        sources = opml.parse(
            document(
                outline("https://example.org/a.xml", "A")
                + '<outline text="Talk">'
                + outline("https://example.org/b.xml", "B")
                + '<outline text="Late">'
                + outline("https://example.org/c.xml", "C")
                + "</outline></outline>"
            )
        )

        self.assertEqual(
            [(source.url, source.title, source.tags) for source in sources],
            [
                ("https://example.org/a.xml", "A", ()),
                ("https://example.org/b.xml", "B", ("Talk",)),
                ("https://example.org/c.xml", "C", ("Late",)),
            ],
        )

    def test_a_source_in_two_folders_is_one_source_with_both_tags(self):
        body = (
            '<outline text="Talk">' + outline("https://Example.org/a.xml") + "</outline>"
            '<outline text="News">' + outline("https://example.org/a.xml") + "</outline>"
        )
        [source] = opml.parse(document(body))

        self.assertEqual(source.tags, ("Talk", "News"))

    def test_the_limits_refuse_a_document(self):
        many = "".join(outline(f"https://example.org/{n}.xml") for n in range(51))
        deep = "<outline text='x'>" * 40 + "</outline>" * 40
        for content, reason in (
            (document(many), "too_many_sources"),
            (document(deep), "invalid_opml"),
            (b"x" * (opml.MAX_BYTES + 1), "too_large"),
            (document(""), "no_sources"),
            (b"<rss/>", "invalid_opml"),
            (b"not xml", "invalid_opml"),
            (
                b'<?xml version="1.0"?><!DOCTYPE opml [<!ENTITY x "y">]><opml><body/></opml>',
                "invalid_opml",
            ),
        ):
            with self.subTest(reason=reason, start=content[:30]):
                with self.assertRaises(opml.OPMLError) as raised:
                    opml.parse(content)
                self.assertEqual(raised.exception.reason, reason)


class ExportTest(TestCase):
    def test_an_export_lists_untagged_sources_and_a_folder_per_tag_and_reads_back(self):
        alice = baker.make(User)
        small = baker.make(Feed, title="Small & Hours", url="https://example.org/small.xml")
        late = baker.make(Feed, title="Late Hours", url="https://example.org/late.xml")
        baker.make(Subscription, user=alice, feed=small)
        tagged = baker.make(Subscription, user=alice, feed=late)
        tagged.tags.add(baker.make(Tag, user=alice, name="Talk"))
        baker.make(Subscription, feed=baker.make(Feed, url="https://example.org/theirs.xml"))
        sources = opml.parse(opml.export(alice))

        self.assertEqual(
            sorted((source.url, source.title, source.tags) for source in sources),
            [
                ("https://example.org/late.xml", "Late Hours", ("Talk",)),
                ("https://example.org/small.xml", "Small & Hours", ()),
            ],
        )


class ImportTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User)

    def test_new_sources_subscribe_known_ones_gain_tags_and_failures_go_on(self):
        from sikio import library
        from tests.feed_fixtures import podcast
        from tests.test_feeds_discovery import serve

        known = baker.make(Feed, title="Known", url="https://example.org/known.xml")
        baker.make(Subscription, user=self.alice, feed=known, paused=True)
        sources = [
            library.Source("https://example.org/known.xml", "Known", ("Talk",)),
            library.Source("https://example.org/gone.xml", "Gone"),
            library.Source("https://example.org/new.xml", "New", ("Talk", "News")),
        ]
        with serve({"https://example.org/new.xml": podcast("New")}):
            results = library.import_sources(self.alice, sources)
        self.assertEqual(
            [(result.source.url, result.status, result.reason) for result in results],
            [
                ("https://example.org/known.xml", "existing", ""),
                ("https://example.org/gone.xml", "failed", "gone"),
                ("https://example.org/new.xml", "imported", ""),
            ],
        )

        existing = Subscription.objects.get(user=self.alice, feed=known)
        self.assertTrue(existing.paused)
        self.assertEqual([tag.name for tag in existing.tags.all()], ["Talk"])

        new = Subscription.objects.get(user=self.alice, feed__url="https://example.org/new.xml")
        self.assertEqual(sorted(tag.name for tag in new.tags.all()), ["News", "Talk"])

    def test_a_platform_switched_off_fails_its_sources(self):
        from sikio import library
        from sikio.models import Platforms
        from tests.feed_fixtures import podcast
        from tests.test_feeds_discovery import serve

        Platforms.objects.update_or_create(pk=1, defaults={"podcast": False})
        with serve({"https://example.org/new.xml": podcast("New")}):
            [result] = library.import_sources(
                self.alice, [library.Source("https://example.org/new.xml", "New")]
            )

        self.assertEqual((result.status, result.reason), ("failed", "platform_off"))


class PageTest(TestCase):
    PAGE = "/subscriptions/import/"

    def setUp(self):
        self.alice = baker.make(User)
        self.client.force_login(self.alice)

    def preview(self, content: bytes):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile("list.opml", content, content_type="text/xml")
        return self.client.post(self.PAGE, {"action": "preview", "file": upload})

    def test_a_preview_lists_the_sources_and_subscribes_nothing(self):
        page = self.preview(document(outline("https://example.org/new.xml", "New")))
        self.assertContains(page, "New")
        self.assertContains(page, "https://example.org/new.xml")
        self.assertContains(page, 'name="token"')
        self.assertFalse(Subscription.objects.exists())

    def test_a_refused_file_says_why(self):
        self.assertContains(self.preview(b"not xml"), "not a valid OPML subscription list")

    def test_the_import_subscribes_and_reports_each_source(self):
        import re

        from tests.feed_fixtures import podcast
        from tests.test_feeds_discovery import serve

        body = outline("https://example.org/new.xml", "New") + outline(
            "https://example.org/gone.xml", "Gone"
        )
        page = self.preview(document(body))
        found = re.search(r'name="token" value="([^"]+)"', page.content.decode())
        assert found, "the preview carries no token"
        token = found[1]

        with serve({"https://example.org/new.xml": podcast("New")}):
            with self.captureOnCommitCallbacks(execute=True):
                page = self.client.post(self.PAGE, {"action": "import", "token": token})

        self.assertContains(page, "1 imported · 0 already subscribed · 1 failed")
        self.assertContains(page, "no longer exists")
        self.assertTrue(Subscription.objects.filter(user=self.alice).exists())

    def test_a_forged_list_imports_nothing(self):
        from django.core import signing

        forged = signing.dumps([{"url": "https://example.org/x", "title": "X", "tags": []}])
        page = self.client.post(self.PAGE, {"action": "import", "token": forged})

        self.assertEqual(page.status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_the_export_is_a_private_download_of_the_accounts_own_list(self):
        baker.make(Subscription, user=self.alice, feed=baker.make(Feed, url="https://a.example/f"))
        baker.make(Subscription, feed=baker.make(Feed, url="https://b.example/f"))
        answer = self.client.get("/subscriptions.opml")

        self.assertEqual(answer["Cache-Control"], "no-store")
        self.assertIn("attachment", answer["Content-Disposition"])
        self.assertIn(b"https://a.example/f", answer.content)
        self.assertNotIn(b"https://b.example/f", answer.content)

    def test_the_subscriptions_and_the_add_page_lead_here(self):
        # The export needs a subscription to list.
        baker.make(Subscription, user=self.alice, feed=baker.make(Feed, url="https://a.example/f"))
        self.assertContains(self.client.get("/subscriptions/"), f'href="{self.PAGE}"')
        self.assertContains(self.client.get("/subscriptions/"), 'href="/subscriptions.opml"')
        self.assertContains(self.client.get("/add/"), f'href="{self.PAGE}"')


class LiveResultTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User)
        self.client.force_login(self.alice)

    def test_the_task_sends_its_result_out_of_band_in_the_requests_language(self):
        from django_pg_sse.models import StreamEvent

        from sikio import tasks
        from tests.test_feeds_discovery import serve

        source = {"url": "https://example.org/gone.xml", "title": "Gone", "tags": []}
        with serve({}), self.captureOnCommitCallbacks(execute=True):
            tasks.import_opml.call(self.alice.pk, [source], "de")

        [html] = StreamEvent.objects.filter(topic=f"user:{self.alice.pk}").values_list(
            "data", flat=True
        )
        self.assertRegex(html, r'id="opml-result"\s+hx-swap-oob="true"')
        self.assertIn("0 importiert", html)

    def test_while_the_task_waits_the_page_says_so(self):
        from unittest import mock

        from django.core import signing
        from django.tasks import TaskResultStatus

        from sikio import subscriptions, tasks

        listed = [{"url": "https://example.org/a.xml", "title": "A", "tags": []}]
        token = signing.dumps(listed, salt=subscriptions.SALT)
        with mock.patch.object(tasks, "import_opml") as task:
            task.enqueue.return_value = mock.Mock(status=TaskResultStatus.READY)
            page = self.client.post("/subscriptions/import/", {"action": "import", "token": token})
        self.assertContains(page, "Importing")

        user_id, sources, language = task.enqueue.call_args.args
        self.assertEqual((user_id, sources), (self.alice.pk, listed))
        self.assertTrue(language.startswith("en"))

    def test_a_failed_import_says_so(self):
        from unittest import mock

        from django_pg_sse.models import StreamEvent

        from sikio import library, tasks

        source = {"url": "https://example.org/a.xml", "title": "A", "tags": []}
        with mock.patch.object(library, "import_sources", side_effect=RuntimeError("down")):
            with self.captureOnCommitCallbacks(execute=True), self.assertRaises(RuntimeError):
                tasks.import_opml.call(self.alice.pk, [source], "en")

        [html] = StreamEvent.objects.filter(topic=f"user:{self.alice.pk}").values_list(
            "data", flat=True
        )
        self.assertIn("Import stopped", html)
