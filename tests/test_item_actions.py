# SPDX-License-Identifier: AGPL-3.0-or-later
import re
from datetime import UTC, datetime, timedelta

from model_bakery import baker
from test_plus.test import TestCase

from sikio import playback
from sikio.models import (
    Entry,
    Feed,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    Subscription,
    Tag,
    User,
)
from tests.utils import give_states

START = datetime(2026, 9, 1, 12, tzinfo=UTC)


class ActionTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.feed = baker.make(
            Feed, title="Small Hours", kind=FeedKind.PODCAST, url="https://example.org/feed.xml"
        )
        baker.make(Subscription, user=self.alice, feed=self.feed)

        # Newest first: a, b, c.
        self.a, self.b, self.c = (
            baker.make(Entry, feed=self.feed, title=title, published_at=START - timedelta(n))
            for n, title in enumerate("abc")
        )

        # The entries come from baker, not from store(); this gives them their states.
        give_states()
        self.client.force_login(self.alice)

    def act(self, entry: Entry, action: str, listed: str = "/inbox/", *, htmx: bool = True, **data):
        """Posts `action` to the entry's URL within the list `listed`."""

        path, _, query = listed.partition("?")
        url = f"{path}{entry.pk}/" + (f"?{query}" if query else "")
        headers = {"HX-Request": "true"} if htmx else {}
        return self.client.post(url, {"action": action, **data}, headers=headers)

    def state(self, entry: Entry) -> PlaybackState | None:
        return PlaybackState.objects.filter(user=self.alice, entry=entry).first()

    def status(self, entry: Entry) -> str | None:
        state = self.state(entry)
        return state.status if state else None


class ActionTest(ActionTestCase):
    def test_queue_and_dequeue(self):
        self.act(self.a, "queue")
        state = self.state(self.a)
        self.assertIsNotNone(state and state.queue_rank)

        self.act(self.a, "dequeue", listed="/queue/")
        state = self.state(self.a)
        self.assertIsNone(state and state.queue_rank)

    def test_mark_takes_new_heard_or_archived(self):
        self.act(self.a, "mark", status="heard")
        self.assertEqual(self.status(self.a), PlaybackStatus.HEARD)

        self.act(self.a, "mark", status="new")
        self.assertEqual(self.status(self.a), PlaybackStatus.NEW)

        response = self.act(self.a, "mark", status="in_progress")
        self.assertEqual(response.status_code, 400)

    def test_star_sets_and_clears_the_favourite(self):
        self.act(self.a, "star", starred="true")
        self.assertTrue(self.alice.favourites.filter(pk=self.a.pk).exists())
        self.act(self.a, "star", starred="false")
        self.assertFalse(self.alice.favourites.filter(pk=self.a.pk).exists())

    def test_remove_takes_a_saved_item_out_of_the_library(self):
        other = baker.make(Feed, title="Elsewhere", url="https://example.org/e.xml")
        saved = baker.make(Entry, feed=other, title="saved")
        self.alice.saved.add(saved)
        self.act(saved, "remove", listed="/all/")
        self.assertFalse(self.alice.saved.filter(pk=saved.pk).exists())

    def test_an_item_out_of_reach_is_no_longer_there(self):
        private = baker.make(Feed, url="https://example.org/p.xml")
        baker.make(Subscription, user=baker.make(User, username="bob"), feed=private)
        theirs = baker.make(Entry, feed=private)

        for entry, action in [(theirs, "queue"), (self.a, "remove")]:
            with self.subTest(action):
                response = self.act(entry, action)
                self.assertEqual(response.status_code, 404)
                self.assertContains(
                    response, "This item is no longer in your library.", status_code=404
                )

        self.assertFalse(PlaybackState.objects.filter(entry=theirs).exists())

    def test_unknown_actions_and_lists_without_an_item_are_refused(self):
        self.assertEqual(self.act(self.a, "explode").status_code, 400)
        self.assertEqual(self.client.post("/inbox/", {"action": "queue"}).status_code, 400)

    def test_without_htmx_the_answer_returns_to_the_list(self):
        response = self.act(self.a, "mark", listed="/all/?q=x", htmx=False, status="heard")
        self.assertRedirects(response, "/all/?q=x", status_code=303, fetch_redirect_response=False)


class OnwardTest(ActionTestCase):
    def test_an_item_leaving_the_list_gives_way_to_the_one_below(self):
        response = self.act(self.a, "mark", status="archived")

        self.assertEqual(response["HX-Push-Url"], f"/inbox/{self.b.pk}-b/")
        self.assertContains(response, f'data-entry-id="{self.b.pk}"')
        self.assertRegex(
            response.content.decode(),
            rf'<article id="entries-{self.a.pk}"[^>]*hx-swap-oob="delete"',
        )

    def test_the_last_item_gives_way_to_the_one_above(self):
        response = self.act(self.c, "queue")
        self.assertEqual(response["HX-Push-Url"], f"/inbox/{self.b.pk}-b/")

    def test_the_only_item_leaves_an_empty_detail(self):
        Entry.objects.exclude(pk=self.a.pk).delete()
        response = self.act(self.a, "queue")
        self.assertEqual(response["HX-Push-Url"], "/inbox/")
        self.assertContains(response, 'id="item-none"')

    def test_an_item_that_stays_is_shown_again_with_its_row(self):
        response = self.act(self.a, "mark", listed="/all/", status="heard")

        self.assertFalse(response.has_header("HX-Push-Url"))
        self.assertContains(response, f'data-entry-id="{self.a.pk}"')
        self.assertRegex(
            response.content.decode(),
            rf'<article id="entries-{self.a.pk}"[^>]*hx-swap-oob="true"[^>]*data-status="heard"',
        )

    def test_the_counts_follow(self):
        response = self.act(self.a, "queue")
        content = response.content.decode()

        self.assertRegex(content, r'id="list-total"[^>]*hx-swap-oob="true"')
        self.assertRegex(content, r'id="sidebar"[^>]*hx-swap-oob="true"')
        self.assertRegex(content, r'id="view-inbox-count"[^>]*>2<')
        self.assertRegex(content, r'id="view-queue-count"[^>]*>1<')
        # The sidebar's switch returns to the list, not to the action.
        self.assertContains(response, 'name="next" value="/inbox/"')


class HeaderTest(ActionTestCase):
    def all_ids(self, entry: Entry, listed: str = "/inbox/") -> list[str]:
        content = self.get(f"{listed}{entry.pk}/").content.decode()
        start = content.index('id="item-actions"')
        actions = content[start : content.index("</details>", start)]
        return sorted(re.findall(r'<(?:button|a) id="([a-z-]+)"', actions))

    def ids(self, entry: Entry, listed: str = "/inbox/") -> list[str]:
        # The menu's copies of the header's actions are for phones; a test of their own checks them.
        return [i for i in self.all_ids(entry, listed) if not i.startswith("menu-")]

    def test_phones_find_the_headers_actions_in_the_menu(self):
        self.assertEqual(
            [i for i in self.all_ids(self.a) if i.startswith("menu-")],
            ["menu-archive", "menu-favourite", "menu-queue"],
        )

    def test_the_status_line_leaves_the_queue_to_the_actions(self):
        PlaybackState.objects.update_or_create(
            user=self.alice, entry=self.a, defaults={"queue_rank": 1}
        )
        self.assertNotContains(self.get(f"/inbox/{self.a.pk}/"), "In the queue")

    def test_a_new_item_offers_the_queue_and_archive(self):
        self.assertEqual(self.ids(self.a), ["archive", "favourite", "mark-completed", "queue"])
        self.assertContains(self.get(f"/inbox/{self.a.pk}/"), "Add to queue")

    def test_a_queued_item_offers_to_finish_it(self):
        PlaybackState.objects.update_or_create(
            user=self.alice, entry=self.a, defaults={"queue_rank": 1}
        )

        self.assertEqual(
            self.ids(self.a, "/queue/"), ["archive", "dequeue", "favourite", "mark-completed"]
        )

    def test_a_heard_item_offers_to_queue_it_again_or_unmark_it(self):
        PlaybackState.objects.update_or_create(
            user=self.alice, entry=self.a, defaults={"status": PlaybackStatus.HEARD}
        )
        self.assertEqual(self.ids(self.a, "/history/"), ["favourite", "mark-new", "queue"])

        page = self.get(f"/history/{self.a.pk}/")
        self.assertContains(page, "Queue again")
        self.assertContains(page, "Mark as unlistened")

    def test_an_archived_item_goes_back_to_the_inbox(self):
        PlaybackState.objects.update_or_create(
            user=self.alice, entry=self.a, defaults={"status": PlaybackStatus.ARCHIVED}
        )
        self.assertIn("mark-new", self.ids(self.a, "/all/"))
        self.assertContains(self.get(f"/all/{self.a.pk}/"), "Back to the inbox")

    def test_videos_are_watched(self):
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.YOUTUBE)
        self.assertContains(self.get(f"/inbox/{self.a.pk}/"), "Mark as watched")

    def test_only_a_saved_item_can_leave_the_library(self):
        other = baker.make(Feed, title="Elsewhere", url="https://example.org/e.xml")
        saved = baker.make(Entry, feed=other, title="saved", page_url="https://example.org/s")
        self.alice.saved.add(saved)

        self.assertEqual(
            self.ids(saved, "/all/"),
            [
                "archive",
                "favourite",
                "mark-completed",
                "open-original",
                "queue",
                "remove-entry",
                "share",
            ],
        )

    def test_the_star_shows_and_flips_its_state(self):
        self.alice.favourites.add(self.a)
        content = self.get(f"/inbox/{self.a.pk}/").content.decode()
        self.assertRegex(content, r'name="starred"\s+value="false"')
        self.assertRegex(content, r'id="favourite"\s+aria-pressed="true"')

    def test_the_forms_post_to_the_item_within_its_list(self):
        Entry.objects.update(search_text="a")
        page = self.get(f"/all/{self.a.pk}/?q=a")
        self.assertContains(page, f'hx-post="/all/{self.a.pk}-a/?q=a"')
        self.assertContains(page, 'name="action" value="queue"')


class MoveTest(ActionTestCase):
    def setUp(self):
        super().setUp()
        for rank, entry in enumerate((self.a, self.b, self.c)):
            PlaybackState.objects.update_or_create(
                user=self.alice, entry=entry, defaults={"queue_rank": rank}
            )

    def test_a_move_reorders_the_queue_and_answers_with_no_content(self):
        response = self.act(self.a, "move", listed="/queue/", index="2")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(playback.queue(self.alice), [self.b.pk, self.c.pk, self.a.pk])

    def test_a_move_takes_a_whole_index(self):
        for index in ("-1", "x", "", "²", "١"):
            with self.subTest(index or "empty"):
                response = self.act(self.a, "move", listed="/queue/", index=index)
                self.assertEqual(response.status_code, 400)

    def test_an_item_outside_the_queue_does_not_move(self):
        PlaybackState.objects.filter(entry=self.a).update(queue_rank=None)
        response = self.act(self.a, "move", listed="/all/", index="1")
        self.assertEqual(response.status_code, 409)

    def test_queue_rows_carry_a_handle(self):
        page = self.get("/queue/")
        self.assertContains(page, f'id="move-{self.a.pk}"')
        self.assertContains(page, f'data-move="/queue/{self.a.pk}-a/"')
        self.assertContains(page, "data-sortable")
        self.assertNotContains(self.get("/all/"), "data-move")

    def test_a_filtered_queue_has_no_handles(self):
        # Its indexes would count only the shown part of the queue.
        tag = baker.make(Tag, user=self.alice, name="Talk")
        Subscription.objects.get(user=self.alice).tags.add(tag)
        Entry.objects.update(search_text="a")

        for path in (f"/tags/{tag.pk}/queue/", f"/feeds/{self.feed.pk}/queue/", "/queue/?q=a"):
            with self.subTest(path.strip("/")):
                page = self.get(path)
                self.assertNotContains(page, "data-move")
                self.assertNotContains(page, "data-sortable")
