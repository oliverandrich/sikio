# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import SimpleTestCase, TestCase
from model_bakery import baker

from sikio.forms import ArchiveAllForm, SubscriptionForm, TagForm
from sikio.models import Delivery, Feed, FeedKind, Subscription, Tag, User


class TagFormTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.talk = baker.make(Tag, user=self.alice, name="Talk")
        baker.make(Tag, user=self.alice, name="News")

    def form(self, name: str, tag: Tag | None = None) -> TagForm:
        return TagForm({"name": name}, instance=tag or self.talk)

    def test_a_new_name_renames_the_tag(self):
        form = self.form("  Talks  ")
        self.assertTrue(form.is_valid())
        form.save()
        self.talk.refresh_from_db()
        self.assertEqual(self.talk.name, "Talks")

    def test_the_same_name_in_another_case_is_fine(self):
        self.assertTrue(self.form("TALK").is_valid())

    def test_a_blank_or_taken_name_is_refused(self):
        self.assertEqual(self.form("  ").errors["name"], ["A tag needs a name."])
        self.assertEqual(self.form("news").errors["name"], ["Another tag is called that already."])

    def test_other_accounts_names_are_free(self):
        bob = baker.make(User, username="bob")
        theirs = baker.make(Tag, user=bob, name="Mine")
        self.assertTrue(self.form("News", theirs).is_valid())


class ArchiveAllFormTest(SimpleTestCase):
    def test_items_in_progress_count_unless_unchecked(self):
        self.assertIs(ArchiveAllForm().fields["in_progress"].initial, True)
        for data, included in [({"action": "archive-all"}, False), ({"in_progress": "on"}, True)]:
            with self.subTest(included=included):
                form = ArchiveAllForm(data)
                self.assertTrue(form.is_valid())
                self.assertIs(form.cleaned_data["in_progress"], included)


class SubscriptionFormTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.feed = baker.make(
            Feed, title="Small Hours", kind=FeedKind.PODCAST, url="https://example.org/f.xml"
        )
        self.subscription = baker.make(Subscription, user=self.alice, feed=self.feed)
        self.talk = baker.make(Tag, user=self.alice, name="Talk")
        baker.make(Tag, user=self.alice, name="news")
        baker.make(Tag, user=baker.make(User, username="bob"), name="Bobs")
        self.subscription.tags.add(self.talk)

    def form(self, **data) -> SubscriptionForm:
        fields = {"name": "", "delivery": Delivery.INBOX} | data
        return SubscriptionForm(fields, instance=self.subscription)

    def test_the_tags_are_the_accounts_with_the_subscriptions_chosen(self):
        form = SubscriptionForm(instance=self.subscription)
        self.assertEqual([choice.choice_label for choice in form["tags"]], ["news", "Talk"])
        self.assertEqual(form["tags"].value(), ["Talk"])
        self.assertEqual(form.fields["name"].widget.attrs["placeholder"], "Small Hours")

    def test_shorts_belong_to_youtube_channels(self):
        self.assertNotIn("shorts", SubscriptionForm(instance=self.subscription).fields)
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.YOUTUBE)
        self.subscription.refresh_from_db()
        self.assertIn("shorts", SubscriptionForm(instance=self.subscription).fields)

    def test_the_form_reads_the_settings_and_the_named_tags(self):
        form = self.form(name=" Hours ", delivery=Delivery.QUEUE, tags=["news"], new="Talk, Late, ")

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual((form.instance.name, form.instance.delivery), ("Hours", "queue"))
        self.assertEqual(
            form.cleaned_data["tags"] + form.cleaned_data["new"], ["news", "Talk", "Late"]
        )

    def test_a_long_new_tag_is_refused_not_cut(self):
        form = self.form(new="x" * 41)
        self.assertEqual(form.errors["new"], ["A tag name has at most 40 characters."])

    def test_unknown_choices_are_refused(self):
        self.assertIn("tags", self.form(tags=["Bobs"]).errors)
        self.assertIn("delivery", self.form(delivery="later").errors)
