# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase, override_settings
from model_bakery import baker

from sikio import library
from sikio.library import Filters
from sikio.models import Entry, Feed, PlaybackState, PlaybackStatus, Subscription, Tag, User

START = datetime(2026, 9, 1, 12, tzinfo=UTC)
ALL = Filters.read({}, "UTC")


def daily(feed: Feed, count: int) -> list[Entry]:
    """`count` entries titled e0, e1, … published a day apart, e0 the newest."""
    return [
        baker.make(Entry, feed=feed, title=f"e{n}", published_at=START - timedelta(days=n))
        for n in range(count)
    ]


class FiltersTest(SimpleTestCase):
    def read(self, zone: str = "", **params: str) -> Filters:
        return Filters.read(params, zone)

    def test_the_inbox_of_a_feed_or_tag_is_its_list_of_unfinished_items(self):
        self.assertEqual(self.read(feed="1", status="inbox").status, "open")
        self.assertEqual(self.read(tag="1", status="inbox").status, "open")
        self.assertEqual(self.read(status="open").status, "inbox")
        self.assertEqual(self.read(feed="1", status="heard").status, "heard")

    def test_an_unknown_status_lists_everything(self):
        self.assertEqual(self.read(status="nonsense").status, "")
        self.assertEqual(self.read().status, "")

    def test_ids_are_positive_64_bit_integers(self):
        self.assertEqual(self.read(feed="12").feed, 12)
        for value in ["0", "-1", "1x", "9223372036854775808", " 1", ""]:
            with self.subTest(value):
                self.assertIsNone(self.read(feed=value).feed)
                self.assertIsNone(self.read(tag=value).tag)

    def test_the_search_text_is_trimmed_and_capped(self):
        self.assertEqual(self.read(q="  bridges  ").q, "bridges")
        self.assertEqual(len(self.read(q="x" * 300).q), 100)

    def test_a_valid_day_holds_for_the_history_alone(self):
        self.assertEqual(self.read(status="heard", day="2026-10-07").day, date(2026, 10, 7))
        self.assertIsNone(self.read(status="inbox", day="2026-10-07").day)
        self.assertIsNone(self.read(status="heard", day="2026-02-30").day)
        self.assertIsNone(self.read(status="heard", day="yesterday").day)

    @override_settings(TIME_ZONE="Europe/Berlin")
    def test_the_time_zone_is_an_iana_name_or_the_default(self):
        self.assertEqual(self.read("Asia/Tokyo").zone, ZoneInfo("Asia/Tokyo"))
        for invalid in ["", "Mars/Olympus", "../etc/passwd", "UTC\x00"]:
            with self.subTest(invalid):
                self.assertEqual(self.read(invalid).zone, ZoneInfo("Europe/Berlin"))


class LibraryTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.bob = baker.make(User, username="bob")
        self.feed = baker.make(Feed, title="Small Hours", url="https://example.org/feed.xml")

    def episode(self, title: str, days: float | None = 0, feed: Feed | None = None, **fields):
        published = None if days is None else START + timedelta(days=days)
        return baker.make(
            Entry, feed=feed or self.feed, title=title, published_at=published, **fields
        )

    def subscribe(self, user: User, feed: Feed | None = None, **fields) -> Subscription:
        return baker.make(Subscription, user=user, feed=feed or self.feed, **fields)

    def state(self, user: User, entry: Entry, **fields) -> PlaybackState:
        return PlaybackState.objects.update_or_create(user=user, entry=entry, defaults=fields)[0]

    def titles(self, user: User | None = None, **params) -> list[str]:
        filters = Filters.read({k: str(v) for k, v in params.items()}, "UTC")
        return [entry.title for entry in library.entries(user or self.alice, filters)]


class ScopeTest(LibraryTestCase):
    def test_an_account_sees_the_entries_of_its_subscriptions_alone(self):
        self.episode("Ours")
        self.episode("Theirs", feed=baker.make(Feed, url="https://example.org/other.xml"))
        self.subscribe(self.alice)
        self.assertEqual(self.titles(), ["Ours"])
        self.assertEqual(self.titles(self.bob), [])

    def test_a_saved_or_starred_entry_shows_without_a_subscription(self):
        saved, starred = self.episode("Saved", 2), self.episode("Starred", 1)
        self.episode("Other")
        self.alice.saved.add(saved)
        self.alice.favourites.add(starred)
        self.assertEqual(self.titles(), ["Saved", "Starred"])
        self.assertEqual(self.titles(self.bob), [])

    def test_shorts_show_only_where_the_subscription_asks_for_them(self):
        self.episode("Video", 1)
        short = self.episode("Short", short=True)
        subscription = self.subscribe(self.alice)
        self.assertEqual(self.titles(), ["Video"])
        self.alice.saved.add(short)
        self.assertEqual(self.titles(), ["Video", "Short"])
        self.alice.saved.remove(short)
        Subscription.objects.filter(pk=subscription.pk).update(shorts=True)
        self.assertEqual(self.titles(), ["Video", "Short"])

    def test_a_row_carries_the_accounts_state_name_and_star(self):
        entry = self.episode("One")
        self.subscribe(self.alice, name="My Show")
        self.subscribe(self.bob)
        self.state(self.alice, entry, status=PlaybackStatus.IN_PROGRESS, position=30, queue_rank=1)
        self.alice.favourites.add(entry)
        [ours] = library.entries(self.alice, ALL)
        [theirs] = library.entries(self.bob, ALL)
        self.assertEqual(
            (ours.source_name, ours.followed, ours.favourite, ours.state_status),
            ("My Show", True, True, PlaybackStatus.IN_PROGRESS),
        )
        self.assertEqual((ours.state_position, ours.state_queue_rank), (30, 1))
        self.assertEqual(
            (theirs.source_name, theirs.favourite, theirs.state_status),
            ("Small Hours", False, PlaybackStatus.NEW),
        )
        self.assertIsNone(theirs.state_queue_rank)

    def test_a_saved_entry_of_a_feed_without_subscription_is_not_followed(self):
        entry = self.episode("Saved")
        self.alice.saved.add(entry)
        [row] = library.entries(self.alice, ALL)
        self.assertFalse(row.followed)

    def test_a_list_leaves_out_the_notes_and_one_query_serves_it(self):
        entry = self.episode("One", description="<p>Long notes</p>")
        self.subscribe(self.alice)
        with self.assertNumQueries(1):
            [row] = library.entries(self.alice, ALL)
            self.assertEqual(row.feed.title, "Small Hours")
        self.assertIn("description", row.get_deferred_fields())
        full = library.entry(self.alice, entry.pk)
        assert full
        self.assertEqual(full.description, "<p>Long notes</p>")
        self.assertEqual(full.source_name, "Small Hours")

    def test_an_entry_the_account_cannot_see_is_none(self):
        entry = self.episode("One")
        self.subscribe(self.bob)
        self.assertIsNone(library.entry(self.alice, entry.pk))
        self.assertIsNone(library.entry(self.alice, "nonsense"))
        self.assertIsNone(library.entry(self.alice, 0))


class ListTest(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)
        self.subscribe(self.bob)
        self.new = self.episode("New", 5)
        self.started = self.episode("Started", 4)
        self.queued = self.episode("Queued", 3)
        self.heard = self.episode("Heard", 2)
        self.archived = self.episode("Archived", 1)
        self.state(self.alice, self.started, status=PlaybackStatus.IN_PROGRESS)
        self.state(self.alice, self.queued, queue_rank=1)
        self.state(self.alice, self.heard, status=PlaybackStatus.HEARD, completed_at=START)
        self.state(self.alice, self.archived, status=PlaybackStatus.ARCHIVED)
        self.state(self.bob, self.new, status=PlaybackStatus.HEARD)

    def test_each_list_holds_its_entries(self):
        self.alice.favourites.add(self.archived)
        self.assertEqual(self.titles(status="inbox"), ["New"])
        self.assertEqual(self.titles(status="queue"), ["Queued"])
        self.assertEqual(self.titles(status="heard"), ["Heard"])
        self.assertEqual(self.titles(status="favourites"), ["Archived"])
        self.assertEqual(self.titles(), ["New", "Started", "Queued", "Heard", "Archived"])

    def test_the_unfinished_items_of_a_feed_are_new_or_in_progress_queued_or_not(self):
        self.state(self.alice, self.started, status=PlaybackStatus.IN_PROGRESS, queue_rank=2)
        self.assertEqual(
            self.titles(feed=self.feed.pk, status="inbox"), ["New", "Started", "Queued"]
        )

    def test_another_accounts_state_changes_nothing(self):
        self.assertEqual(self.titles(self.bob, status="heard"), ["New"])
        self.assertEqual(len(self.titles(self.bob, status="inbox")), 4)

    def test_a_feed_or_tag_narrows_any_list(self):
        other = baker.make(Feed, url="https://example.org/other.xml")
        self.subscribe(self.alice, other)
        # Bob follows the tagged feed too, so only the tag's owner decides.
        self.subscribe(self.bob, other)
        self.episode("Elsewhere", 6, feed=other)
        tag = baker.make(Tag, user=self.alice, name="Talk")
        Subscription.objects.get(user=self.alice, feed=other).tags.add(tag)
        self.assertEqual(self.titles(status="inbox"), ["Elsewhere", "New"])
        self.assertEqual(
            self.titles(feed=self.feed.pk, status="inbox"), ["New", "Started", "Queued"]
        )
        self.assertEqual(self.titles(tag=tag.pk, status="inbox"), ["Elsewhere"])
        self.assertEqual(self.titles(tag=tag.pk, status="heard"), [])
        self.assertEqual(self.titles(self.bob, tag=tag.pk), [])

    def test_the_history_of_a_day_holds_the_entries_heard_on_that_local_day(self):
        # 23:30 UTC on 6 October is 01:30 on 7 October in Berlin.
        heard_at = {
            "One": datetime(2026, 10, 6, 21, 59, tzinfo=UTC),
            "Two": datetime(2026, 10, 6, 23, 30, tzinfo=UTC),
            "Three": datetime(2026, 10, 7, 21, 59, tzinfo=UTC),
            "Four": datetime(2026, 10, 7, 22, 0, tzinfo=UTC),
        }
        for title, at in heard_at.items():
            self.state(
                self.alice,
                self.episode(title),
                status=PlaybackStatus.HEARD,
                completed_at=at,
            )
        filters = Filters.read({"status": "heard", "day": "2026-10-07"}, "Europe/Berlin")
        found = [entry.title for entry in library.entries(self.alice, filters)]
        self.assertEqual(found, ["Three", "Two"])
        self.assertEqual(library.count(self.alice, filters), 2)


class SearchTest(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)
        for title, text in [
            ("Bridges that sing", "bridges that sing"),
            ("Bread", "bread about old bridges"),
            ("Tea", "tea bridges at dawn"),
            ("50% off", "50% off"),
            ("Ärger im Hafen", "ärger im hafen"),
            ("Ask me? [live]", "ask me? [live]"),
        ]:
            self.episode(title, search_text=text)

    def found(self, q: str) -> list[str]:
        return sorted(self.titles(q=q))

    def test_search_finds_words_in_title_notes_and_excerpt(self):
        self.assertEqual(self.found("bridges"), ["Bread", "Bridges that sing", "Tea"])
        self.assertEqual(self.found("  sing "), ["Bridges that sing"])
        self.assertEqual(self.found("about old bridges"), ["Bread"])
        self.assertEqual(library.count(self.alice, Filters.read({"q": "bridges"}, "UTC")), 3)
        self.assertEqual(self.titles(self.bob, q="bridges"), [])

    def test_the_search_is_literal_and_ignores_case(self):
        self.assertEqual(self.found("%"), ["50% off"])
        self.assertEqual(self.found("_"), [])
        self.assertEqual(self.found("?"), ["Ask me? [live]"])
        self.assertEqual(self.found("[live]"), ["Ask me? [live]"])
        self.assertEqual(self.found("*"), [])
        self.assertEqual(self.found("ÄRGER"), ["Ärger im Hafen"])


class OrderTest(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)

    def test_each_list_sorts_by_its_own_key_and_paging_follows_it(self):
        one, two, three = (self.episode(f"Episode {n}", 4 - n) for n in (1, 2, 3))
        for rank, entry in enumerate([three, one, two], 1):
            self.state(self.alice, entry, queue_rank=rank)
        self.assertEqual(self.titles(), ["Episode 1", "Episode 2", "Episode 3"])

        queue = Filters.read({"status": "queue"}, "UTC")
        queued = library.entries(self.alice, queue)
        self.assertEqual([e.title for e in queued], ["Episode 3", "Episode 1", "Episode 2"])
        after = library.entries(self.alice, queue, after=queued[0])
        self.assertEqual([e.title for e in after], ["Episode 1", "Episode 2"])
        before = library.entries(self.alice, queue, before=queued[-1])
        self.assertEqual([e.title for e in before], ["Episode 3", "Episode 1"])

        for entry, minute in [(three, 5), (one, 50), (two, 40)]:
            self.state(
                self.alice,
                entry,
                status=PlaybackStatus.HEARD,
                queue_rank=None,
                completed_at=START + timedelta(minutes=minute),
            )
        history = Filters.read({"status": "heard"}, "UTC")
        heard = library.entries(self.alice, history)
        self.assertEqual([e.title for e in heard], ["Episode 1", "Episode 2", "Episode 3"])
        after = library.entries(self.alice, history, after=heard[1])
        self.assertEqual([e.title for e in after], ["Episode 3"])
        before = library.entries(self.alice, history, before=heard[1])
        self.assertEqual([e.title for e in before], ["Episode 1"])

    def test_the_limit_applies_after_the_filters_and_ties_sort_by_id(self):
        entries = [self.episode(f"Episode {n}") for n in range(105)]
        newest = library.entries(self.alice, ALL)
        self.assertEqual(len(newest), 100)
        ids = [entry.pk for entry in newest]
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.state(self.alice, entries[0], status=PlaybackStatus.HEARD)
        self.assertEqual(self.titles(status="heard"), ["Episode 0"])

    def ties(self) -> list[Entry]:
        """Seven entries: pairs that share a date, and two without one."""
        for n in range(1, 6):
            self.episode(f"Episode {n}", n // 2)
        for n in (6, 7):
            self.episode(f"Episode {n}", None)
        return library.entries(self.alice, ALL, limit=10)

    def forward(self, filters: Filters, count: int) -> list[int]:
        """The ids of a list read one entry at a time from its top."""
        pages, last = [], None
        # Bounded, so a cursor that repeats a page fails instead of looping.
        for _ in range(count + 1):
            if not (page := library.entries(self.alice, filters, limit=1, after=last)):
                break
            pages += page
            last = page[-1]
        return [e.pk for e in pages]

    def backward(self, filters: Filters, bottom: Entry, count: int) -> list[int]:
        """The ids of a list read one entry at a time up from `bottom`."""
        pages, first = [bottom], bottom
        for _ in range(count + 1):
            if not (page := library.entries(self.alice, filters, limit=1, before=first)):
                break
            pages = page + pages
            first = page[0]
        return [e.pk for e in pages]

    def test_pages_join_to_the_whole_list_in_both_directions(self):
        everything = self.ties()
        self.assertEqual(len(everything), 7)
        self.assertIsNone(everything[-1].published_at)
        ids = [e.pk for e in everything]
        self.assertEqual(self.forward(ALL, len(ids)), ids)
        self.assertEqual(self.backward(ALL, everything[-1], len(ids)), ids)

    def test_queue_pages_split_equal_ranks_and_end_at_an_entry_that_left(self):
        queue = Filters.read({"status": "queue"}, "UTC")
        for n in range(3):
            self.state(self.alice, self.episode(f"Episode {n}"), queue_rank=1)
        everything = library.entries(self.alice, queue)
        ids = [e.pk for e in everything]
        self.assertEqual(self.forward(queue, len(ids)), ids)
        self.assertEqual(self.backward(queue, everything[-1], len(ids)), ids)

        # An entry that left the queue sorts after every queued one.
        left = everything[-1]
        PlaybackState.objects.filter(user=self.alice, entry=left).update(queue_rank=None)
        left.state_queue_rank = None
        self.assertEqual(library.entries(self.alice, queue, after=left), [])
        self.assertEqual([e.pk for e in library.entries(self.alice, queue, before=left)], ids[:-1])

    def test_precedes_compares_entries_in_list_order(self):
        everything = self.ties()
        for earlier, later in zip(everything, everything[1:], strict=False):
            with self.subTest(earlier=earlier.title, later=later.title):
                self.assertTrue(library.precedes(earlier, later, ALL))
                self.assertFalse(library.precedes(later, earlier, ALL))


class CountsTest(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.other = baker.make(Feed, title="Other", url="https://example.org/other.xml")
        self.quiet = baker.make(Feed, title="Quiet", url="https://example.org/quiet.xml")
        self.subscribe(self.alice)
        tagged = self.subscribe(self.alice, self.other)
        self.subscribe(self.alice, self.quiet)
        theirs = self.subscribe(self.bob)
        theirs.tags.add(baker.make(Tag, user=self.bob, name="Talk"))
        self.tag = baker.make(Tag, user=self.alice, name="Talk")
        self.empty_tag = baker.make(Tag, user=self.alice, name="Empty")
        tagged.tags.add(self.tag)
        heard = {"status": PlaybackStatus.HEARD, "completed_at": START}
        for feed in (self.feed, self.other):
            self.episode("New", feed=feed)
            self.state(self.alice, self.episode("Started", feed=feed), status="in_progress")
            self.state(self.alice, self.episode("Queued", feed=feed), queue_rank=1)
            self.state(
                self.alice,
                self.episode("Started and queued", feed=feed),
                status=PlaybackStatus.IN_PROGRESS,
                queue_rank=2,
            )
            self.state(self.alice, self.episode("Heard", feed=feed), **heard)
            self.state(
                self.alice, self.episode("Heard and queued", feed=feed), queue_rank=3, **heard
            )
            self.state(self.alice, self.episode("Archived", feed=feed), status="archived")
        starred = self.episode("Starred and archived", feed=self.other)
        self.state(self.alice, starred, status=PlaybackStatus.ARCHIVED)
        self.alice.favourites.add(starred)
        self.alice.saved.add(baker.make(Entry, title="Saved alone"))
        self.episode("Hidden short", short=True)

    def tally(self, filters: Filters = ALL) -> library.Tally:
        return library.tally(self.alice, filters)

    def test_counts_take_two_queries(self):
        with self.assertNumQueries(2):
            self.tally()

    def test_the_lists_count_their_entries(self):
        self.assertEqual(
            self.tally().lists,
            {"inbox": 3, "queue": 6, "heard": 4, "open": 9, "favourites": 1, "all": 16},
        )

    def test_each_count_matches_the_list_it_names(self):
        feeds = [None, self.feed.pk, self.other.pk, self.quiet.pk]
        tags = [None, self.tag.pk, self.empty_tag.pk]
        for status in ("", *library.LISTS):
            for feed in feeds:
                for tag in tags:
                    filters = Filters(status=status, feed=feed, tag=tag)
                    tally = self.tally(filters)
                    with self.subTest(status=status, feed=feed, tag=tag):
                        for name in library.LISTS:
                            listed = Filters(status=name, feed=feed, tag=tag)
                            self.assertEqual(tally.lists[name], library.count(self.alice, listed))
                        everything = Filters(feed=feed, tag=tag)
                        self.assertEqual(tally.lists["all"], library.count(self.alice, everything))
                        self.assertEqual(tally.total(filters), library.count(self.alice, filters))
                        within = status or "open"
                        for each in (self.feed.pk, self.other.pk, self.quiet.pk):
                            by_feed = Filters(status=within, feed=each)
                            self.assertEqual(
                                tally.sources.get(each, 0), library.count(self.alice, by_feed)
                            )
                        for each in (self.tag.pk, self.empty_tag.pk):
                            by_tag = Filters(status=within, tag=each)
                            self.assertEqual(tally.tags[each], library.count(self.alice, by_tag))

    def test_one_tally_counts_every_list_a_page_shows(self):
        # A page counts its sidebar and its list from the same tally.
        tally = self.tally()
        for status in ("", *library.LISTS):
            for place in (
                {},
                {"feed": self.feed.pk},
                {"feed": self.quiet.pk},
                {"tag": self.tag.pk},
            ):
                filters = Filters(status=status, **place)
                with self.subTest(status=status, **place):
                    self.assertEqual(tally.total(filters), library.count(self.alice, filters))

    def test_a_feed_or_tag_without_entries_counts_zero(self):
        tally = self.tally()
        self.assertEqual(tally.sources[self.feed.pk], 4)
        self.assertEqual(tally.sources.get(self.quiet.pk, 0), 0)
        self.assertEqual(tally.tags, {self.tag.pk: 4, self.empty_tag.pk: 0})


class HeardDaysTest(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)

    def heard(self, title: str, at: datetime, user: User | None = None, **fields) -> Entry:
        entry = self.episode(title, **fields)
        self.state(user or self.alice, entry, status=PlaybackStatus.HEARD, completed_at=at)
        return entry

    def days(self, zone: str = "UTC", month: date = date(2026, 10, 1), **params: str):
        filters = Filters.read({"status": "heard", **params}, zone)
        return library.heard_days(self.alice, filters, month, date(2026, 11, 1))

    def test_counts_heard_items_per_local_day_of_the_month(self):
        self.heard("a", datetime(2026, 10, 6, 23, 30, tzinfo=UTC))
        self.heard("b", datetime(2026, 10, 7, 8, tzinfo=UTC))
        self.heard("c", datetime(2026, 9, 30, 23, 30, tzinfo=UTC))
        self.heard("d", datetime(2026, 11, 1, 0, 30, tzinfo=UTC))
        self.assertEqual(self.days(), {date(2026, 10, 6): 1, date(2026, 10, 7): 1})
        # In Berlin the first is 7 October and the third is 1 October; the fourth is November.
        self.assertEqual(self.days("Europe/Berlin"), {date(2026, 10, 1): 1, date(2026, 10, 7): 2})

    def test_the_other_filters_apply_and_the_day_does_not(self):
        other = baker.make(Feed, title="Other", url="https://example.org/o.xml")
        self.subscribe(self.alice, other)
        self.heard("mine", datetime(2026, 10, 7, 8, tzinfo=UTC), search_text="bridges")
        self.heard("other", datetime(2026, 10, 8, 8, tzinfo=UTC), feed=other)
        self.assertEqual(self.days(q="bridges"), {date(2026, 10, 7): 1})
        self.assertEqual(self.days(feed=str(other.pk)), {date(2026, 10, 8): 1})
        self.assertEqual(len(self.days(day="2026-10-07")), 2)

    def test_only_the_accounts_history_counts(self):
        self.subscribe(self.bob)
        self.heard("bobs", datetime(2026, 10, 7, 8, tzinfo=UTC), user=self.bob)
        entry = self.episode("unfinished")
        self.state(self.alice, entry, status=PlaybackStatus.IN_PROGRESS)
        self.assertEqual(self.days(), {})
