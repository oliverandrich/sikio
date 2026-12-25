# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import re

from model_bakery import baker
from test_plus.test import TestCase

from sikio.models import Entry, Feed, PlaybackState, PlaybackStatus, Subscription, Tag, User
from tests.utils import give_states

HTMX = {"HX-Request": "true"}


class DialogTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.feed = baker.make(Feed, title="Small Hours", url="https://example.org/feed.xml")
        self.subscription = baker.make(Subscription, user=self.alice, feed=self.feed)
        self.tag = baker.make(Tag, user=self.alice, name="Talk")
        self.subscription.tags.add(self.tag)
        self.new = baker.make(Entry, feed=self.feed, title="New one")
        self.started = baker.make(Entry, feed=self.feed, title="Started one")
        PlaybackState.objects.create(
            user=self.alice, entry=self.started, status=PlaybackStatus.IN_PROGRESS, position=30
        )
        # The entries come from baker, not from store(); this gives them their states.
        give_states()
        self.client.force_login(self.alice)

    def dialog(self, path: str) -> str:
        page = self.client.get(path, headers=HTMX)
        self.assertEqual(page.status_code, 200)
        return page.content.decode()

    def submit(self, path: str, htmx: bool = True, **data):  # noqa: FBT001, FBT002
        return self.client.post(path, data, headers=HTMX if htmx else {})

    def location(self, response) -> str:
        self.assertEqual(response.status_code, 200)
        target = json.loads(response["HX-Location"])
        self.assertEqual(target["target"], "#page-content")
        return target["path"]

    def statuses(self) -> dict[str, str]:
        states = PlaybackState.objects.filter(user=self.alice)
        return {state.entry.title: state.status for state in states.select_related("entry")}


class ArchiveAllTest(DialogTestCase):
    def setUp(self):
        super().setUp()
        # The feed's first list holds its unfinished items, the started one too.
        self.place = f"/feeds/{self.feed.pk}/"

    def test_the_dialog_names_how_many_items_go(self):
        content = self.dialog(f"{self.place}?dialog=archive-all")
        self.assertIn('<dialog id="archive-all-dialog"', content)
        self.assertIn("2 items in this list will be archived.", content)
        self.assertNotIn('id="list-head"', content)

    def test_the_dialog_also_counts_without_items_in_progress(self):
        content = self.dialog(f"{self.place}?dialog=archive-all")
        unstarted = re.search(r'id="archive-all-unstarted"[^>]*>\s*(.*?)\s*</p>', content)
        assert unstarted
        self.assertTrue(unstarted.group(1).startswith("1 item in this list will be archived."))
        self.assertRegex(content, r'name="in_progress"[^>]*checked')

    def test_archiving_takes_the_lists_unfinished_items(self):
        response = self.submit(self.place, action="archive-all", in_progress="on")

        self.assertEqual(self.location(response), f"/feeds/{self.feed.pk}-small-hours/")
        self.assertEqual(
            self.statuses(),
            {"New one": PlaybackStatus.ARCHIVED, "Started one": PlaybackStatus.ARCHIVED},
        )

    def test_items_in_progress_can_stay(self):
        self.submit(self.place, action="archive-all")
        self.assertEqual(self.statuses()["Started one"], PlaybackStatus.IN_PROGRESS)

    def playing(self, entry: Entry) -> dict[str, str]:
        """The headers of a tab whose dock plays `entry`; see assets/js/player.mjs."""

        return HTMX | {"X-Playing-Entry": str(entry.pk)}

    def test_the_item_in_the_player_stays(self):
        data = {"action": "archive-all", "in_progress": "on"}
        self.client.post(self.place, data, headers=self.playing(self.started))
        self.assertEqual(self.statuses()["Started one"], PlaybackStatus.IN_PROGRESS)
        self.assertEqual(self.statuses()["New one"], PlaybackStatus.ARCHIVED)

    def test_the_item_in_the_player_goes_too_when_asked(self):
        data = {"action": "archive-all", "in_progress": "on", "with_playing": "on"}
        self.client.post(self.place, data, headers=self.playing(self.started))
        self.assertEqual(self.statuses()["Started one"], PlaybackStatus.ARCHIVED)

    def test_the_dialog_counts_without_the_item_in_the_player_and_offers_it(self):
        page = self.client.get(f"{self.place}?dialog=archive-all", headers=self.playing(self.new))
        content = page.content.decode()
        counts = dict(re.findall(r'id="(archive-all-[a-z-]+)"[^>]*>\s*(\d+) item', content))

        self.assertEqual(
            counts,
            {
                "archive-all-count": "1",
                "archive-all-count-playing": "2",
                "archive-all-unstarted": "0",
                "archive-all-unstarted-playing": "1",
            },
        )
        self.assertIn('name="with_playing"', content)

    def test_without_a_player_or_with_an_item_elsewhere_nothing_is_offered(self):
        stranger = baker.make(Entry, title="Elsewhere")
        for headers in (HTMX, self.playing(stranger), HTMX | {"X-Playing-Entry": "x"}):
            with self.subTest(headers=headers):
                page = self.client.get(f"{self.place}?dialog=archive-all", headers=headers)
                self.assertNotContains(page, 'name="with_playing"')

    def test_without_htmx_the_answer_returns_to_the_list(self):
        response = self.submit("/inbox/?q=x", htmx=False, action="archive-all")
        self.assertRedirects(
            response, "/inbox/?q=x", status_code=303, fetch_redirect_response=False
        )

    def test_a_page_with_a_dialog_shows_it_open(self):
        page = self.get("/inbox/?dialog=archive-all").content.decode()
        self.assertRegex(page, r'<dialog id="archive-all-dialog"[^>]*\bopen\b')

    def test_the_head_offers_it_where_it_archives_something(self):
        self.assertContains(self.get("/inbox/"), 'id="archive-all"')

        Entry.objects.all().delete()
        self.assertNotContains(self.get("/inbox/"), 'id="archive-all"')
        for path in ("/queue/", "/history/", "/favourites/"):
            with self.subTest(path.strip("/")):
                self.assertNotContains(self.get(path), 'id="archive-all"')
                response = self.client.get(f"{path}?dialog=archive-all", headers=HTMX)
                self.assertEqual(response.status_code, 404)


class TagDialogTest(DialogTestCase):
    def test_renaming_moves_to_the_tags_new_address(self):
        content = self.dialog(f"/tags/{self.tag.pk}/?dialog=rename-tag")
        self.assertRegex(content, r'name="name"[^>]*value="Talk"')

        response = self.submit(f"/tags/{self.tag.pk}/", action="rename-tag", name="Talks")
        self.assertEqual(self.location(response), f"/tags/{self.tag.pk}-talks/")

        self.tag.refresh_from_db()
        self.assertEqual(self.tag.name, "Talks")

    def test_a_taken_name_keeps_the_dialog_with_the_error(self):
        baker.make(Tag, user=self.alice, name="News")
        response = self.submit(f"/tags/{self.tag.pk}/", action="rename-tag", name="news")
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, "Another tag is called that already.", status_code=422)
        self.assertContains(response, '<dialog id="rename-tag-dialog"', status_code=422)

    def test_without_htmx_an_error_shows_the_page_with_the_dialog_open(self):
        baker.make(Tag, user=self.alice, name="News")
        response = self.submit(
            f"/tags/{self.tag.pk}/", htmx=False, action="rename-tag", name="news"
        )
        self.assertEqual(response.status_code, 422)

        content = response.content.decode()
        self.assertIn('id="list-head"', content)
        self.assertRegex(content, r'<dialog id="rename-tag-dialog"[^>]*\bopen\b')
        self.assertIn("Another tag is called that already.", content)

    def test_deleting_keeps_the_subscriptions(self):
        self.assertIn("Delete Talk?", self.dialog(f"/tags/{self.tag.pk}/?dialog=delete-tag"))
        response = self.submit(f"/tags/{self.tag.pk}/", action="delete-tag")
        self.assertEqual(self.location(response), "/")
        self.assertFalse(Tag.objects.filter(pk=self.tag.pk).exists())
        self.assertTrue(Subscription.objects.filter(pk=self.subscription.pk).exists())

    def test_tag_dialogs_belong_to_tag_lists(self):
        page = self.get(f"/tags/{self.tag.pk}/").content.decode()
        self.assertIn('id="rename-tag"', page)
        self.assertIn('id="delete-tag"', page)
        self.assertNotIn('id="rename-tag"', self.get("/inbox/").content.decode())

        response = self.client.get("/inbox/?dialog=rename-tag", headers=HTMX)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.submit("/inbox/", action="delete-tag").status_code, 400)

    def test_another_accounts_tag_is_out_of_reach(self):
        theirs = baker.make(Tag, user=baker.make(User, username="bob"), name="Secret")
        response = self.submit(f"/tags/{theirs.pk}/", action="delete-tag")
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Tag.objects.filter(pk=theirs.pk).exists())


class DialogMarkupTest(DialogTestCase):
    def test_unknown_dialogs_and_actions_are_refused(self):
        response = self.client.get("/inbox/?dialog=explode", headers=HTMX)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.submit("/inbox/", action="explode").status_code, 400)

    def test_a_dialog_posts_to_its_list_and_cancels_in_place(self):
        content = self.dialog("/inbox/?q=x&dialog=archive-all")
        form = re.search(r"<form[^>]*>", content)
        assert form

        self.assertIn('hx-post="/inbox/?q=x"', form.group())
        self.assertRegex(
            content,
            r'id="cancel-archive-all"[^>]*command="close"\s+commandfor="archive-all-dialog"',
        )


class SubscriptionDialogTest(DialogTestCase):
    def setUp(self):
        super().setUp()
        Feed.objects.filter(pk=self.feed.pk).update(page_url="https://example.org/show")
        self.place = f"/feeds/{self.feed.pk}/"

    def test_a_subscribed_feed_offers_its_settings_and_website(self):
        page = self.get(self.place).content.decode()
        self.assertIn('id="subscription"', page)
        self.assertRegex(page, r'id="open-website"\s+href="https://example.org/show"')
        self.assertNotIn('id="unsubscribe"', page)

    def test_a_feed_reached_through_a_star_has_no_settings(self):
        other = baker.make(Feed, title="Elsewhere", url="https://example.org/e.xml")
        self.alice.favourites.add(baker.make(Entry, feed=other))
        self.assertNotContains(self.get(f"/feeds/{other.pk}/all/"), 'id="subscription"')
        response = self.client.get(f"/feeds/{other.pk}/all/?dialog=subscription", headers=HTMX)
        self.assertEqual(response.status_code, 404)

    def test_the_settings_show_name_delivery_and_tags(self):
        content = self.dialog(f"{self.place}?dialog=subscription")
        self.assertRegex(content, r'name="name"[^>]*placeholder="Small Hours"')
        self.assertRegex(content, r'name="delivery"[^>]*value="queue"')
        self.assertRegex(content, r'name="tags"[^>]*value="Talk"[^>]*checked')
        self.assertIn('hx-get="?dialog=unsubscribe"', content)

    def test_saving_moves_to_the_feeds_new_name(self):
        response = self.submit(self.place, action="subscription", name="Hours", delivery="queue")
        self.assertEqual(self.location(response), f"/feeds/{self.feed.pk}-hours/")
        self.subscription.refresh_from_db()
        self.assertEqual((self.subscription.name, self.subscription.delivery), ("Hours", "queue"))
        self.assertFalse(self.subscription.tags.exists())

    def test_saving_replaces_the_tags_by_name(self):
        baker.make(Tag, user=self.alice, name="news")
        self.submit(
            self.place, action="subscription", delivery="inbox", tags=["news"], new="talk, Late"
        )
        names = sorted(self.subscription.tags.values_list("name", flat=True))

        # "talk" is the existing tag Talk; Late is new.
        self.assertEqual(names, ["Late", "Talk", "news"])
        self.assertEqual(Tag.objects.filter(user=self.alice).count(), 3)

    def test_invalid_settings_keep_the_dialog_with_the_error(self):
        response = self.submit(
            self.place, action="subscription", name="", delivery="inbox", new="x" * 41
        )
        self.assertContains(response, "A tag name has at most 40 characters.", status_code=422)

    def test_unsubscribing_returns_to_the_start(self):
        self.assertIn(
            "Unsubscribe from Small Hours?", self.dialog(f"{self.place}?dialog=unsubscribe")
        )

        response = self.submit(self.place, action="unsubscribe")
        self.assertEqual(self.location(response), "/")
        self.assertFalse(Subscription.objects.filter(pk=self.subscription.pk).exists())
