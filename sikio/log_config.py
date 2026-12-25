# SPDX-License-Identifier: AGPL-3.0-or-later
"""structlog setup and the trimming of django-structlog's request lines.

The project writes no access log. A request line carries only the method and the path:
a query string can hold a token, and the user agent identifies the visitor.
"""

import re
from typing import Any

import structlog
from django.http import HttpRequest
from django_structlog import middlewares, signals


# The WebSub callback's last segment is the only credential of a hub's verification.
CALLBACK_TOKEN = re.compile(r"(/websub/)[^/\s?]+")


def redact(text: str) -> str:
    """`text` with the token of a WebSub callback path replaced by an ellipsis."""

    return CALLBACK_TOKEN.sub(r"\1…", text)


def request_line(request: HttpRequest) -> str:
    return redact(f"{request.method} {request.path}")


def request_without_query(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Shorten a request object to its method and path.

    django.request and django.security pass the request as `extra`. Its repr includes the
    query string.
    """

    request = event_dict.get("request")
    if isinstance(request, HttpRequest):
        event_dict["request"] = request_line(request)

    # django.request names the path in its message, such as "Internal Server Error: <path>".
    if isinstance(event_dict.get("event"), str):
        event_dict["event"] = redact(event_dict["event"])

    return event_dict


# Run for records from structlog and from the standard library alike.
SHARED_PROCESSORS: list[Any] = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_logger_name,
    structlog.stdlib.add_log_level,
    structlog.stdlib.ExtraAdder(),
    request_without_query,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
]


def configure() -> None:
    """Route structlog through the standard library, whose LOGGING formats every record."""

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *SHARED_PROCESSORS,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.UnicodeDecoder(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )


def formatter(renderer: Any) -> dict[str, Any]:
    """A LOGGING formatter entry that renders every record with `renderer`."""

    return {
        "()": structlog.stdlib.ProcessorFormatter,
        "foreign_pre_chain": SHARED_PROCESSORS,
        "processors": [
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            renderer,
        ],
    }


class RequestMiddleware(middlewares.RequestMiddleware):
    """django-structlog's middleware, with request lines of method and path only."""

    format_request = staticmethod(request_line)


def _drop_user_agent(log_kwargs: dict[str, Any], **kwargs: Any) -> None:
    log_kwargs.pop("user_agent", None)


def connect() -> None:
    signals.bind_extra_request_metadata.connect(_drop_user_agent, dispatch_uid="log_config")
