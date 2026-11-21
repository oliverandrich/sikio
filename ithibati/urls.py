# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib.auth.views import LogoutView
from django.urls import path

from ithibati import views

app_name = "ithibati"
urlpatterns = [
    path("login/", views.login_page, name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path(
        "auth/authentication/options/", views.authentication_options, name="authentication_options"
    ),
    path("auth/authentication/", views.authentication, name="authentication"),
    path("recover/", views.recover, name="recover"),
    path("invite/", views.invite_page, name="invite"),
    path("account/confirm/", views.confirm_page, name="confirm"),
    path("account/address/", views.address_page, name="address"),
    path("account/address/confirm/", views.address_confirm, name="address_confirm"),
    path("auth/confirmation/", views.confirmation, name="confirmation"),
    path("account/recovery-codes/", views.recovery_codes, name="recovery_codes"),
    path("account/passkeys/", views.passkeys, name="passkeys"),
    path("account/passkeys/<int:pk>/rename/", views.rename_passkey, name="rename_passkey"),
    path("account/passkeys/<int:pk>/delete/", views.delete_passkey, name="delete_passkey"),
    path("auth/passkeys/options/", views.add_passkey_options, name="add_passkey_options"),
    path("auth/passkeys/", views.add_passkey, name="add_passkey"),
    path("account/sessions/end/", views.end_sessions, name="end_sessions"),
    path("invitations/", views.invitations, name="invitations"),
    path("invitations/<int:pk>/withdraw/", views.withdraw_invitation, name="withdraw_invitation"),
    path("auth/invitation/", views.invitation_identifier, name="invitation_identifier"),
    path("auth/registration/options/", views.registration_options, name="registration_options"),
    path("auth/registration/", views.registration, name="registration"),
]
