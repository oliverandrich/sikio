# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for JSON requests."""

import json
from typing import Any

from django.http import HttpRequest


def json_body(request: HttpRequest) -> dict[str, Any]:
    """The request's JSON object, or an empty one for anything else."""
    try:
        body = json.loads(request.body)
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
