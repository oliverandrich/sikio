# SPDX-License-Identifier: AGPL-3.0-or-later
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from model_bakery import baker

from sikio.models import BlockedEntry, Entry, Feed, FeedAlias, FeedKind


class FeedTest(TestCase):
    def test_url_is_unique(self):
        baker.make(Feed, url="https://example.com/feed")
        with self.assertRaises(IntegrityError):
            baker.make(Feed, url="https://example.com/feed")

    def test_kind_is_one_of_the_platforms(self):
        feed = baker.make(Feed, kind=FeedKind.PODCAST)
        # update() skips full_clean, so only the database can refuse the value.
        with self.assertRaises(IntegrityError):
            Feed.objects.filter(pk=feed.pk).update(kind="blog")

    def test_an_alias_names_one_feed(self):
        baker.make(FeedAlias, url="https://example.com/old")
        with self.assertRaises(IntegrityError):
            baker.make(FeedAlias, url="https://example.com/old")


class EntryTest(TestCase):
    def test_external_id_is_unique_within_a_feed(self):
        feed = baker.make(Feed)
        baker.make(Entry, feed=feed, external_id="guid-1")
        baker.make(Entry, external_id="guid-1")  # another feed may use the same id
        with self.assertRaises(IntegrityError):
            baker.make(Entry, feed=feed, external_id="guid-1")

    def test_description_format_is_html_or_text(self):
        entry = baker.make(Entry)
        with self.assertRaises(IntegrityError):
            Entry.objects.filter(pk=entry.pk).update(description_format="markdown")

    def test_entries_go_with_their_feed(self):
        entry = baker.make(Entry)
        entry.feed.delete()
        self.assertFalse(Entry.objects.filter(pk=entry.pk).exists())

    def test_chapters_hold_a_list(self):
        chapters = [{"at": 0, "title": "Intro"}, {"at": 95, "title": "News"}]
        entry = baker.make(Entry, chapters=chapters)
        entry.refresh_from_db()
        self.assertEqual(entry.chapters, chapters)

    def test_search_uses_the_trigram_index(self):
        baker.make(Entry, search_text="ein podcast über rss")
        with transaction.atomic(), connection.cursor() as cursor:
            # Few rows make a sequential scan cheaper; the plan must still be able to use the index.
            cursor.execute("SET LOCAL enable_seqscan = off")
            plan = Entry.objects.filter(search_text__contains="podcast").explain()

        self.assertIn("entry_search_text_trgm", plan)


class BlockedEntryTest(TestCase):
    def test_an_external_id_is_blocked_once_per_feed(self):
        feed = baker.make(Feed)
        baker.make(BlockedEntry, feed=feed, external_id="guid-1")
        with self.assertRaises(IntegrityError):
            baker.make(BlockedEntry, feed=feed, external_id="guid-1")
