# SPDX-License-Identifier: AGPL-3.0-or-later
"""Signal receivers that keep every entry an account sees with a playback state."""

from django.db.models.signals import m2m_changed

from sikio.feeds import store
from sikio.models import User


def give_states(sender, instance, action, reverse, pk_set, **kwargs) -> None:
    """A saved or starred entry shows in the lists, so it gets a state like every entry shown.

    Covers every path that adds to the relations, the admin included.
    """
    if action != "post_add" or not pk_set:
        return
    if reverse:
        # `instance` is the entry, `pk_set` the accounts.
        for user in pk_set:
            store.add_new(user, [instance.pk])
    else:
        store.add_new(instance.pk, list(pk_set))


def connect() -> None:
    for relation in (User.saved.through, User.favourites.through):
        m2m_changed.connect(give_states, sender=relation, dispatch_uid=f"states-{relation}")
