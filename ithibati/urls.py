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
    path("auth/registration/options/", views.registration_options, name="registration_options"),
    path("auth/registration/", views.registration, name="registration"),
]
