# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from ithibati.models import Invitation


class Command(BaseCommand):
    help = "Prints an invitation for the first account, which becomes an administrator."

    def handle(self, *args, **options) -> None:
        if get_user_model().objects.exists():
            raise CommandError("This instance has accounts; invite through /invitations/ instead.")
        # A new claim makes an earlier, unused one worthless, so a lost link is replaced.
        Invitation.objects.all().usable().filter(grants_admin=True).delete()
        _invitation, token = Invitation.issue(note="Claim", grants_admin=True)
        self.stdout.write(Invitation.link(token))
