# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """The account model. It exists before the first migration, so it can gain fields later."""
