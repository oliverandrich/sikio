# SPDX-License-Identifier: AGPL-3.0-or-later
"""Signal receivers: every entry an account sees keeps a playback state, and every change of
what the account's lists hold reaches its open pages through sikio.live.

The receivers cover the admin and every other path that saves or deletes these rows. A sign-in
through the extension's connect page confirms the connection; see sikio.extensions.signed_in().
"""

from django.contrib.auth.signals import user_logged_in
from django_pg_sse import close_streams
from django.db.models.signals import m2m_changed, post_delete, post_save

from ithibati.signals import signed_out_everywhere
from sikio import extensions, live
from sikio.feeds import store
from sikio.models import ExtensionToken, Subscription, Tag, User
from sikio.signals import library_changed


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


def owner_changed(sender, instance, action="", **kwargs) -> None:
    """A subscription or a tag of the account was saved or deleted, or a subscription's tags
    changed; `instance` is either, both carry the account."""

    if action in ("", "post_add", "post_remove", "post_clear"):
        live.changed([instance.user_id])


def choice_changed(sender, instance, action, reverse, pk_set, **kwargs) -> None:
    """An entry was saved or starred, or no longer is."""

    if not reverse:
        # `instance` is the account.
        if action in ("post_add", "post_remove", "post_clear"):
            live.changed([instance.pk])
    elif action in ("post_add", "post_remove"):
        # `instance` is the entry and `pk_set` the accounts.
        live.changed(list(pk_set))
    elif action == "pre_clear":
        # A clear names no accounts, so they are read before it; the event waits for the commit.
        live.changed(list(sender.objects.filter(entry=instance).values_list("user", flat=True)))


def users_changed(sender, users, **kwargs) -> None:
    live.changed(users)


def signed_out(sender, user, **kwargs) -> None:
    """Ends what outlives a session: open streams and the tokens of connected extensions.

    An account signs out everywhere when a device is lost, which may hold an extension too.
    """

    close_streams(user=user)
    ExtensionToken.objects.filter(user=user).delete()


def logged_in(sender, request, user, **kwargs) -> None:
    if request is not None:
        extensions.signed_in(request, user)


def connect() -> None:
    for relation in (User.saved.through, User.favourites.through):
        m2m_changed.connect(give_states, sender=relation, dispatch_uid=f"states-{relation}")
        m2m_changed.connect(choice_changed, sender=relation, dispatch_uid=f"live-{relation}")

    for model in (Subscription, Tag):
        for signal in (post_save, post_delete):
            signal.connect(owner_changed, sender=model, dispatch_uid=f"live-{model.__name__}")

    m2m_changed.connect(
        owner_changed, sender=Subscription.tags.through, dispatch_uid="live-subscription-tags"
    )
    library_changed.connect(users_changed, dispatch_uid="live-library-changed")
    user_logged_in.connect(logged_in, dispatch_uid="extension-sign-in")
    signed_out_everywhere.connect(signed_out, dispatch_uid="close-streams-everywhere")
