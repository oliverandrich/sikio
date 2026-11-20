# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import SimpleTestCase, TestCase
from model_bakery import baker

from sikio.forms import ArchiveAllForm, TagForm
from sikio.models import Tag, User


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
