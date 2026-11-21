# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mails of the app, rendered from templates a project overrides under the same names.

Each mail has three templates: `<name>_subject.txt`, `<name>.txt` and `<name>.html` in
`ithibati/email/`. Django's mail settings deliver them, from DEFAULT_FROM_EMAIL. The plain-text
templates turn autoescaping off; the HTML one keeps it.
"""

import logging

from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from ithibati import conf

logger = logging.getLogger(__name__)


def send(name: str, address: str, context: dict) -> bool:
    """Sends the mail `name` to `address`; False when it did not go out, for any reason.

    A caller keeps a fallback, such as showing the link, so a broken template or setting must
    not end the request.
    """
    context = {"site_name": conf.rp_name(), **context}
    try:
        subject = render_to_string(f"ithibati/email/{name}_subject.txt", context)
        message = EmailMultiAlternatives(
            # A header holds one line; a template's trailing newline would end it.
            " ".join(subject.split()),
            render_to_string(f"ithibati/email/{name}.txt", context),
            to=[address],
        )
        html = render_to_string(f"ithibati/email/{name}.html", context)
        message.attach_alternative(html, "text/html")
        message.send()
    except Exception:
        # The address stays out of the log.
        logger.exception("The %s mail did not go out.", name)
        return False
    return True
