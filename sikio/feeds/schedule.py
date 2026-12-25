# SPDX-License-Identifier: AGPL-3.0-or-later
"""A feed's next check time: a tenth of its newest entry's age.

A feed that published this morning is checked at the base interval. One that last published
months ago is checked once a day. No polling history is stored.
"""

import math
import random
from datetime import datetime, timedelta

DAY_MINUTES = 24 * 60
# The most `spread()` delays a check.
MAX_SPREAD = timedelta(minutes=10)


def next_check(
    now: datetime, newest: datetime | None, base_minutes: int, wait: int | None = None
) -> datetime:
    """The next check after `now` for a feed whose newest entry is dated `newest`.

    The delay is a tenth of that entry's age, at most a day and at least `base_minutes`.
    Without a date, or with a future one, the delay is `base_minutes`. `wait` is the delay the
    server asked for, in seconds; it can lengthen the delay up to the cap, never shorten it.
    """

    age = max(int((now - newest) / timedelta(minutes=1)), 0) if newest else 0
    cap = max(DAY_MINUTES, base_minutes)
    # The day cap applies before the base minimum, so an operator interval above a day holds.
    paced = max(min(age // 10, DAY_MINUTES), base_minutes)
    asked = math.ceil(wait / 60) if wait else 0
    return now + timedelta(minutes=min(max(paced, asked), cap))


def spread(now: datetime, at: datetime) -> datetime:
    """Delays `at` by up to a tenth of its distance from `now`, at most ten minutes.

    Without it, feeds imported together would stay due at the same time.
    """

    most = min((at - now) / 10, MAX_SPREAD)
    if most <= timedelta(0):
        return at
    return at + timedelta(seconds=random.randint(0, int(most.total_seconds())))  # noqa: S311
