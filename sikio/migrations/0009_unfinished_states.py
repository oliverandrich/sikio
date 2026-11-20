# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gives every entry an account sees a playback state, so a missing state no longer means new.

library.tally() counts unfinished entries from the states alone. Entries of followed feeds,
saved and starred entries without a state get one with the status new. A Short the
subscription hides gets none; library.configure() gives it one when it shows.
"""

from django.db import migrations, models

SQL = """
INSERT INTO {state} (user_id, entry_id, status, position, sequence, created_at, updated_at)
SELECT seen.user_id, seen.entry_id, 'new', 0, 0, now(), now() FROM (
    SELECT subscription.user_id, entry.id AS entry_id
    FROM {subscription} subscription JOIN {entry} entry ON entry.feed_id = subscription.feed_id
    WHERE subscription.shorts OR NOT entry.short
    UNION ALL SELECT user_id, entry_id FROM {saved}
    UNION ALL SELECT user_id, entry_id FROM {starred}
) seen
ON CONFLICT (user_id, entry_id) DO NOTHING
"""


def backfill(apps, schema_editor) -> None:
    user = apps.get_model("sikio", "User")
    tables = {
        "state": apps.get_model("sikio", "PlaybackState")._meta.db_table,
        "subscription": apps.get_model("sikio", "Subscription")._meta.db_table,
        "entry": apps.get_model("sikio", "Entry")._meta.db_table,
        "saved": user.saved.through._meta.db_table,
        "starred": user.favourites.through._meta.db_table,
    }
    connection = schema_editor.connection
    quoted = {key: connection.ops.quote_name(table) for key, table in tables.items()}
    with connection.cursor() as cursor:
        # ON CONFLICT also skips duplicates within the statement, so UNION ALL needs no sort.
        cursor.execute(SQL.format(**quoted))


class Migration(migrations.Migration):
    dependencies = [("sikio", "0008_library_indexes")]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name="playbackstate",
            index=models.Index(
                condition=models.Q(status__in=["new", "in_progress"])
                | models.Q(queue_rank__isnull=False),
                fields=["user", "entry"],
                name="playback_state_unfinished",
            ),
        ),
    ]
