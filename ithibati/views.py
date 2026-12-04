# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages and JSON endpoints of the passkey ceremonies."""

import json
import os
from typing import Any

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.db import IntegrityError, transaction
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render, resolve_url
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import InvalidRegistrationResponse
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from ithibati import address, conf, mail
from ithibati.payload import json_body
from ithibati.confirmation import confirm, confirm_url, confirmation_required, is_recent
from ithibati.forms import (
    AccountForm,
    InvitationForm,
    PasskeyLabelForm,
    RecoveryForm,
    identifier_errors,
)
from ithibati.models import AddressRequest, Invitation, Passkey, RecoveryCode
from ithibati.signals import signed_out_everywhere

CHALLENGE_KEY = "ithibati.challenge"
REGISTRATION_KEY = "ithibati.registration"
BACKEND = "ithibati.backends.PasskeyBackend"
ADD_PASSKEY_KEY = "ithibati.add_passkey"


def _issue_challenge(request: HttpRequest, purpose: str, challenge: bytes) -> None:
    # A new challenge replaces the previous one, so each ceremony has at most one open.
    request.session[CHALLENGE_KEY] = {
        "purpose": purpose,
        "value": bytes_to_base64url(challenge),
        "expires": (timezone.now() + conf.challenge_lifetime()).timestamp(),
    }


def _take_challenge(request: HttpRequest, purpose: str) -> bytes | None:
    """The open challenge of `purpose`, removed from the session so it is used once."""
    stored = request.session.pop(CHALLENGE_KEY, None)
    if not stored or stored["purpose"] != purpose:
        return None
    if stored["expires"] < timezone.now().timestamp():
        return None
    return base64url_to_bytes(stored["value"])


def _refused(error: str) -> JsonResponse:
    return JsonResponse({"error": error}, status=400)


def _next_url(request: HttpRequest, candidate: Any) -> str:
    if isinstance(candidate, str) and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return resolve_url(settings.LOGIN_REDIRECT_URL)


def _creation_options(
    request: HttpRequest, purpose: str, *, user_id: bytes, user_name: str, exclude=()
) -> JsonResponse:
    """Options for navigator.credentials.create(), with an open challenge for `purpose`."""
    options = generate_registration_options(
        rp_id=conf.rp_id(),
        rp_name=conf.rp_name(),
        user_id=user_id,
        user_name=user_name,
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
        # The authenticator refuses to make a second passkey for the same account.
        exclude_credentials=[PublicKeyCredentialDescriptor(id=bytes(c)) for c in exclude],
    )
    _issue_challenge(request, purpose, options.challenge)
    data = json.loads(options_to_json(options))
    # py_webauthn has no parameter for extensions. credProps makes the browser report
    # whether the new passkey is discoverable.
    data["extensions"] = {"credProps": True}
    return JsonResponse(data)


def _verify_creation(request: HttpRequest, purpose: str, credential: Any):
    """The verified new passkey, or None. Spends the open challenge of `purpose` either way."""
    challenge = _take_challenge(request, purpose)
    if not challenge or not isinstance(credential, dict):
        return None
    # A passkey must be discoverable, or the account could not sign in without a username.
    # A browser that does not know credProps leaves rk out; only an explicit False refuses.
    results = credential.get("clientExtensionResults")
    cred_props = results.get("credProps") if isinstance(results, dict) else None
    if isinstance(cred_props, dict) and cred_props.get("rk") is False:
        return None
    try:
        return verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=conf.rp_id(),
            expected_origin=conf.origin(),
        )
    except InvalidRegistrationResponse, KeyError, TypeError, ValueError:
        return None


def login_page(request: HttpRequest) -> HttpResponse:
    context = {
        "base_template": conf.base_template(),
        "next": request.GET.get("next", ""),
        # Browsers offer the site's passkeys in this field's autofill.
        "field": _identifier_field(autofill=" webauthn"),
    }
    return render(request, "ithibati/login.html", context)


@require_POST
def authentication_options(request: HttpRequest) -> HttpResponse:
    # No allowCredentials: the authenticator offers the passkeys it holds for this site.
    options = generate_authentication_options(
        rp_id=conf.rp_id(), user_verification=UserVerificationRequirement.PREFERRED
    )
    _issue_challenge(request, "authentication", options.challenge)
    return HttpResponse(options_to_json(options), content_type="application/json")


@require_POST
def authentication(request: HttpRequest) -> JsonResponse:
    body = json_body(request)
    challenge = _take_challenge(request, "authentication")
    user = None
    if challenge:
        user = authenticate(request, credential=body.get("credential"), challenge=challenge)
    if user is None:
        return _refused("passkey_refused")
    login(request, user)
    return JsonResponse({"redirect": _next_url(request, body.get("next"))})


def invite_page(request: HttpRequest) -> HttpResponse:
    context = {"base_template": conf.base_template(), "field": _identifier_field()}
    return render(request, "ithibati/invite.html", context)


def _identifier_field(autofill: str = "") -> dict[str, str]:
    """The label, input type and autocomplete of the account's identifier field."""
    if conf.identifier() == "email":
        return {"label": _("Email address"), "type": "email", "autocomplete": f"email{autofill}"}
    return {"label": _("Username"), "type": "text", "autocomplete": f"username{autofill}"}


@require_POST
def invitation_identifier(request: HttpRequest) -> JsonResponse:
    """The identifier an invitation binds, so the invite page shows it; empty for an open one."""
    found = Invitation.find(json_body(request).get("token"))
    if found is None:
        return _refused("invitation_unknown")
    return JsonResponse({"identifier": found.identifier})


@require_POST
def registration_options(request: HttpRequest) -> HttpResponse:
    body = json_body(request)
    invitation = Invitation.find(body.get("token"))
    if invitation is None:
        return _refused("invitation_unknown")
    username = body.get("username")
    if isinstance(username, str):
        # The user model's own hook; a project may trim, lower or otherwise normalise there.
        username = get_user_model().normalize_username(username)
    messages = identifier_errors(username)
    if invitation.identifier and username != invitation.identifier:
        messages = [_("This invitation belongs to another address.")]
    if messages:
        return JsonResponse({"error": "username_invalid", "messages": messages}, status=400)
    # WebAuthn's user.id: random, so it reveals nothing about the account.
    handle = os.urandom(32)
    request.session[REGISTRATION_KEY] = {
        "invitation": invitation.pk,
        "username": username,
        "handle": bytes_to_base64url(handle),
    }
    return _creation_options(request, "registration", user_id=handle, user_name=str(username))


@require_POST
def registration(request: HttpRequest) -> JsonResponse:
    verified = _verify_creation(request, "registration", json_body(request).get("credential"))
    pending = request.session.pop(REGISTRATION_KEY, None)
    if verified is None or not pending:
        return _refused("passkey_refused")
    try:
        with transaction.atomic():
            invitation = (
                Invitation.objects.select_for_update()
                .usable()
                .filter(pk=pending["invitation"])
                .first()
            )
            if invitation is None:
                return _refused("invitation_unknown")
            form = AccountForm({get_user_model().USERNAME_FIELD: pending["username"]})
            if not form.is_valid():
                return _refused("username_invalid")
            user = form.save(commit=False)
            user.set_unusable_password()
            user.is_staff = user.is_superuser = invitation.grants_admin
            user.save()
            Passkey.objects.create(
                user=user,
                credential_id=verified.credential_id,
                public_key=verified.credential_public_key,
                sign_count=verified.sign_count,
                user_handle=base64url_to_bytes(pending["handle"]),
            )
            invitation.accepted_at = timezone.now()
            invitation.save(update_fields=["accepted_at"])
            codes = RecoveryCode.replace_for(user)
    except IntegrityError:
        # Another registration took the username or the passkey in the meantime.
        return _refused("username_invalid")
    login(request, user, backend=BACKEND)
    return JsonResponse(
        {"recovery_codes": codes, "redirect": resolve_url(settings.LOGIN_REDIRECT_URL)}
    )


def recover(request: HttpRequest) -> HttpResponse:
    """Signs in with a recovery code; a plain form, since signing in changes the whole page."""
    form = RecoveryForm(request.POST or None)
    next_url = request.POST.get("next") or request.GET.get("next", "")
    context = {"base_template": conf.base_template(), "form": form, "next": next_url}
    if request.method == "POST" and form.is_valid():
        user, fresh = RecoveryCode.redeem(form.cleaned_data["code"])
        if user is None:
            form.add_error("code", _("This code is not valid or was already used."))
        else:
            login(request, user, backend=BACKEND)
            if not fresh:
                return redirect(_next_url(request, next_url))
            # The last code is spent; the new set is shown once, here.
            context["recovery_codes"] = fresh
            context["continue_url"] = _next_url(request, next_url)
    return render(request, "ithibati/recover.html", context)


def _may(request: HttpRequest, permission: str) -> bool:
    # A user model without django.contrib.auth's PermissionsMixin has no permissions to check.
    has_perm = getattr(request.user, "has_perm", None)
    return bool(has_perm and has_perm(permission))


@login_required
def invitations(request: HttpRequest) -> HttpResponse:
    form = InvitationForm(request.POST or None)
    context: dict[str, Any] = {"base_template": conf.base_template()}
    if request.method == "POST" and form.is_valid():
        limit = conf.invitations_per_day()
        if Invitation.sent_today(request.user) >= limit:
            form.add_error(
                None, _("You can create %(limit)d invitations in 24 hours.") % {"limit": limit}
            )
        else:
            issued, token = Invitation.issue(
                note=form.cleaned_data["note"],
                identifier=form.cleaned_data.get("identifier", ""),
                invited_by=request.user,
            )
            link = Invitation.link(token)
            mailed = {"link": link, "invitation": issued, "inviter": request.user}
            if issued.identifier and mail.send("invitation", issued.identifier, mailed):
                context["sent_to"] = issued.identifier
            else:
                # Shown in this answer only; the database keeps the digest.
                context["link"] = link
                context["failed_to"] = issued.identifier
            form = InvitationForm()
    pending = Invitation.objects.all().usable().select_related("invited_by").order_by("expires_at")
    # Administrators hold the permissions; everyone else sees their own invitations.
    if not _may(request, "ithibati.view_invitation"):
        pending = pending.filter(invited_by=request.user)
    context.update(form=form, pending=pending)
    return render(request, "ithibati/invitations.html", context)


@login_required
@require_POST
def withdraw_invitation(request: HttpRequest, pk: int) -> HttpResponse:
    pending = Invitation.objects.all().usable()
    if not _may(request, "ithibati.delete_invitation"):
        pending = pending.filter(invited_by=request.user)
    get_object_or_404(pending, pk=pk).delete()
    return redirect("ithibati:invitations")


@login_required
def confirm_page(request: HttpRequest) -> HttpResponse:
    """Confirms the signed-in account with a passkey, or here with a recovery code."""
    form = RecoveryForm(request.POST or None)
    next_url = request.POST.get("next") or request.GET.get("next", "")
    context = {"base_template": conf.base_template(), "form": form, "next": next_url}
    if request.method == "POST" and form.is_valid():
        user, fresh = RecoveryCode.redeem(form.cleaned_data["code"], user=request.user)
        if user is None:
            form.add_error("code", _("This code is not valid or was already used."))
        else:
            confirm(request)
            if not fresh:
                return redirect(_next_url(request, next_url))
            context["recovery_codes"] = fresh
            context["continue_url"] = _next_url(request, next_url)
    return render(request, "ithibati/confirm.html", context)


@login_required
@require_POST
def confirmation(request: HttpRequest) -> JsonResponse:
    body = json_body(request)
    challenge = _take_challenge(request, "authentication")
    user = None
    if challenge:
        user = authenticate(request, credential=body.get("credential"), challenge=challenge)
    if user is None:
        return _refused("passkey_refused")
    if user.pk != request.user.pk:
        return _refused("account_mismatch")
    confirm(request)
    return JsonResponse({"redirect": _next_url(request, body.get("next"))})


@confirmation_required
def recovery_codes(request: HttpRequest) -> HttpResponse:
    context: dict[str, Any] = {"base_template": conf.base_template()}
    if request.method == "POST":
        context["recovery_codes"] = RecoveryCode.replace_for(request.user)
    context["remaining"] = RecoveryCode.objects.filter(
        user=request.user, used_at__isnull=True
    ).count()
    return render(request, "ithibati/recovery_codes.html", context)


def _passkeys_page(request: HttpRequest, error: str = "") -> HttpResponse:
    context = {
        "base_template": conf.base_template(),
        "passkeys": Passkey.objects.filter(user=request.user).order_by("created_at"),
        "error": error,
    }
    return render(request, "ithibati/passkeys.html", context)


@login_required
def passkeys(request: HttpRequest) -> HttpResponse:
    return _passkeys_page(request)


@login_required
@require_POST
def rename_passkey(request: HttpRequest, pk: int) -> HttpResponse:
    passkey = get_object_or_404(Passkey, pk=pk, user=request.user)
    form = PasskeyLabelForm(request.POST, instance=passkey)
    if not form.is_valid():
        return _passkeys_page(request, " ".join(str(error) for error in form.errors["label"]))
    form.save()
    return redirect("ithibati:passkeys")


@login_required
@require_POST
def delete_passkey(request: HttpRequest, pk: int) -> HttpResponse:
    with transaction.atomic():
        # The account lock keeps two deletions at once from removing the last two passkeys.
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        passkey = get_object_or_404(Passkey, pk=pk, user=request.user)
        if Passkey.objects.filter(user=request.user).count() <= 1:
            return _passkeys_page(request, _("The last passkey cannot be deleted."))
        passkey.delete()
    return redirect("ithibati:passkeys")


def _confirmation_missing() -> JsonResponse:
    redirect_to = confirm_url(reverse("ithibati:passkeys"))
    return JsonResponse({"error": "confirmation_required", "redirect": redirect_to}, status=403)


@login_required
@require_POST
def add_passkey_options(request: HttpRequest) -> JsonResponse:
    if not is_recent(request):
        return _confirmation_missing()
    existing = list(Passkey.objects.filter(user=request.user))
    # All passkeys of an account share its user handle.
    handle = bytes(existing[0].user_handle) if existing else os.urandom(32)
    request.session[ADD_PASSKEY_KEY] = bytes_to_base64url(handle)
    return _creation_options(
        request,
        "add_passkey",
        user_id=handle,
        user_name=request.user.get_username(),
        exclude=[passkey.credential_id for passkey in existing],
    )


@login_required
@require_POST
def add_passkey(request: HttpRequest) -> JsonResponse:
    if not is_recent(request):
        return _confirmation_missing()
    verified = _verify_creation(request, "add_passkey", json_body(request).get("credential"))
    handle = request.session.pop(ADD_PASSKEY_KEY, None)
    if verified is None or handle is None:
        return _refused("passkey_refused")
    try:
        # A savepoint, so the unique violation does not break an enclosing transaction.
        with transaction.atomic():
            Passkey.objects.create(
                user=request.user,
                credential_id=verified.credential_id,
                public_key=verified.credential_public_key,
                sign_count=verified.sign_count,
                user_handle=base64url_to_bytes(handle),
            )
    except IntegrityError:
        return _refused("passkey_refused")
    return JsonResponse({"redirect": reverse("ithibati:passkeys")})


@login_required
@require_POST
def end_sessions(request: HttpRequest) -> HttpResponse:
    """Ends every session of the account, this one included."""
    user = get_user_model().objects.get(pk=request.user.pk)
    # Sessions carry a hash of the password field. A new unusable password changes it, so
    # Django refuses every existing session of the account.
    user.set_unusable_password()
    user.save(update_fields=["password"])
    signed_out_everywhere.send(sender=end_sessions, user=user)
    logout(request)
    return redirect(settings.LOGOUT_REDIRECT_URL)


def _addressed() -> None:
    """Named accounts have no address, so the address pages do not exist for them."""
    if conf.identifier() != "email":
        raise Http404


@confirmation_required
def address_page(request: HttpRequest) -> HttpResponse:
    """Asks for a new address and mails the link there.

    It needs a recent confirmation, so a stolen session cannot move the account quietly.
    """
    _addressed()
    context: dict[str, Any] = {"base_template": conf.base_template()}
    if request.method == "POST":
        try:
            address.request(request.user, request.POST.get("address", ""))
        except address.AddressError as error:
            context.update(error=str(error), value=request.POST.get("address", ""))
    pending = AddressRequest.objects.all().usable().filter(user=request.user).first()
    context.update(pending=pending)
    return render(request, "ithibati/address.html", context)


def address_confirm(request: HttpRequest) -> HttpResponse:
    """The page of the link that confirms a new address.

    The token follows "#", and passkeys.mjs puts it into the form. Only a button press
    confirms, so a mail scanner that opens the link changes nothing.
    """
    _addressed()
    context: dict[str, Any] = {"base_template": conf.base_template()}
    if request.user.is_authenticated:
        # One request per account, so the page can name its address before the token is read.
        pending = AddressRequest.objects.all().usable().filter(user=request.user).first()
        context["pending"] = pending
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect(f"{resolve_url(settings.LOGIN_URL)}?next={request.path}")
        try:
            new, told = address.confirm(request.user, request.POST.get("token"))
        except address.AddressError as error:
            context["error"] = str(error)
        else:
            context.update(changed=new, told=told)
    return render(request, "ithibati/address_confirm.html", context)
