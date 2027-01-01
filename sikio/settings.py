# SPDX-License-Identifier: AGPL-3.0-or-later
"""Django settings

For more information on this file, see
https://docs.djangoproject.com/en/6.1/topics/settings/

For the full list of settings and their values, see
https://docs.djangoproject.com/en/6.1/ref/settings/
"""

import logging
from pathlib import Path

import structlog
from django.utils.csp import CSP
from django.utils.translation import gettext_lazy as _
from environs import Env, validate

from sikio import email_url, log_config

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Read environment variables from the environment and a .env file.
env = Env()
env.read_env()

# SECURITY WARNING: don't run with debug turned on in production!
# https://docs.djangoproject.com/en/6.1/ref/settings/#debug
DEBUG = env.bool("DEBUG", default=False)

# SECURITY WARNING: keep the secret key used in production secret!
# https://docs.djangoproject.com/en/6.1/ref/settings/#secret-key
if DEBUG:
    SECRET_KEY = env.str("SECRET_KEY", default="A_NOT_SO_SAVE_DEFAULT_KEY")
else:
    SECRET_KEY = env.str("SECRET_KEY", "")

# The public origin, such as https://sikio.example. Passkeys are bound to its host.
# checks.check_site_url refuses a missing or plain-HTTP value outside DEBUG.
SITE_URL = env.str("SITE_URL", default="http://localhost:8000" if DEBUG else "").rstrip("/")
# AGPL section 13: /about/ offers the source of the running code; a modified deployment
# sets its own. checks.check_source_url refuses anything but an http(s) URL.
SOURCE_URL = env.str("SOURCE_URL", default="https://github.com/oliverandrich/sikio")

# A list of strings representing the host/domain names that this Django site can serve.
# https://docs.djangoproject.com/en/6.1/ref/settings/#allowed-hosts
ALLOWED_HOSTS: list[str] = env.list("ALLOWED_HOSTS", default=[])

# A list of IP addresses that are allowed to access the django debug toolbar.
# https://docs.djangoproject.com/en/6.1/ref/settings/#internal-ips
INTERNAL_IPS: list[str] = env.list("INTERNAL_IPS", default=[])

# A list of trusted origins for unsafe requests (e.g. POST).
# https://docs.djangoproject.com/en/6.1/ref/settings/#csrf-trusted-origins
CSRF_TRUSTED_ORIGINS: list[str] = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# Production runs behind a proxy that terminates TLS, such as Caddy. It sets X-Forwarded-Proto,
# so Django sees https and the CSRF check accepts the browser's https Origin. The proxy must be
# the only way to reach the app, or a client could claim https itself.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = not DEBUG
# CSRF_COOKIE_HTTPONLY stays off: assets/js/csrf.mjs reads the token from the cookie.
# HSTS stays with the operator: once a browser holds it, plain HTTP fails for its whole term.
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)

# Application definition
# https://docs.djangoproject.com/en/6.1/ref/settings/#installed-apps
INSTALLED_APPS = [
    # Before staticfiles, whose runserver is WSGI. Server-sent events stream only over ASGI.
    # Brings runprodserver too, which the image starts.
    "django_granian_asgi",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.messages",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
]

# Third-party apps
INSTALLED_APPS += [
    "django_browser_reload",
    "django_htmx",
    "django_tailwind_cli",
    "django_tasks_db",
    "django_periodic_tasks",
    "django_pg_sse",
    "django_structlog",
]

ASGI_APPLICATION = "sikio.asgi.application"

# Our apps; ithibati never imports from sikio, so it can leave the repository later.
# sikio first, so its templates replace ithibati's, such as the invitation mail.
INSTALLED_APPS += ["sikio", "ithibati"]
# django.contrib.admin with Sikio's AdminSite, which extends ithibati's: passkey sign-in and a
# fresh confirmation.
# After sikio, whose templates in admin/ replace the admin's own.
INSTALLED_APPS += ["sikio.apps.AdminConfig"]

# A project model from the start: swapping it after the first migration breaks the history.
AUTH_USER_MODEL = "sikio.User"

# Middleware definitions
# https://docs.djangoproject.com/en/6.1/topics/http/middleware/
MIDDLEWARE = [
    # First, so a container health check on the loopback passes without ALLOWED_HOSTS.
    "sikio.health.HealthMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # After LocaleMiddleware's choice from the browser, which the account's language replaces.
    "sikio.account.AccountLocaleMiddleware",
    # After AuthenticationMiddleware, so request lines carry the user id. Before CommonMiddleware,
    # so they show the response that goes out, such as the APPEND_SLASH redirect of a 404.
    "sikio.log_config.RequestMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "sikio.live.TabMiddleware",
    # Last, so the position is read just before the view.
    "sikio.live.PositionMiddleware",
]

# A string representing the full Python import path to your root URLconf.
# https://docs.djangoproject.com/en/6.1/ref/settings/#root-urlconf
ROOT_URLCONF = "sikio.urls"

# A list containing the settings for all template engines to be used with Django.
# https://docs.djangoproject.com/en/6.1/ref/settings/#templates
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.csrf",
                "django.template.context_processors.debug",
                "django.template.context_processors.i18n",
                "django.template.context_processors.media",
                "django.template.context_processors.request",
                "django.template.context_processors.static",
                "sikio.context_processors.live_since",
                "sikio.context_processors.sidebar",
            ],
            "builtins": [
                # "django.contrib.humanize.templatetags.humanize",
                "django.templatetags.i18n",
                # "django.templatetags.l10n",
                "django.templatetags.static",
                # "django.templatetags.tz"
                "lucide.templatetags.lucide",
            ],
        },
    },
]

# The full Python path of the WSGI application object that Django`s built-in servers
# (e.g. runserver) will use.
# https://docs.djangoproject.com/en/6.1/ref/settings/#wsgi-application
WSGI_APPLICATION = "sikio.wsgi.application"

# Database
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases
# PostgreSQL only. The default reaches a local server over its Unix socket as the current user.
DATABASES = {"default": env.dj_db_url("DATABASE_URL", default="postgres:///sikio")}
# Django's psycopg pool, one per process.
# Persistent connections do not carry over between ASGI requests.
# DATABASE_POOL=false turns it off, which PgBouncer in transaction mode needs.
# Under ASGI every concurrent sync view holds one connection, so max_size caps that concurrency.
if env.bool("DATABASE_POOL", default=True):
    DATABASES["default"].setdefault("OPTIONS", {})["pool"] = {
        "min_size": env.int("DATABASE_POOL_MIN_SIZE", default=1),
        "max_size": env.int("DATABASE_POOL_MAX_SIZE", default=10),
    }


# Passkey-only accounts through django-ithibati.
# account.html puts ithibati's account pages into the member layout.
ITHIBATI = {
    "ORIGIN": SITE_URL,
    "RP_NAME": "Sikio",
    "BASE_TEMPLATE": "account.html",
}
# What identifies an account: "username", or "email" for an address; sikio.E005 checks it.
# User.USERNAME_FIELD follows it. Choose before the first account; ithibati.E002 stops migrate
# when accounts lack the field it names.
ACCOUNT_IDENTITY = env.str("ACCOUNT_IDENTITY", default="username")
LOGIN_URL = "ithibati:login"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "ithibati:login"

# Feeds
# WebSub subscriptions at Google's hub for YouTube channels; see sikio.feeds.hub. A hub must
# reach SITE_URL, so a development server asks none by default.
WEBSUB = env.bool("WEBSUB", default=not DEBUG)
# Minutes between checks of a feed that publishes often. sikio.checks requires at least 5.
FEED_POLL_MINUTES = env.int("FEED_POLL_MINUTES", default=60)
# The index /add/ asks for PeerTube channels and videos across instances; see sikio.checks.
PEERTUBE_SEARCH_URL = env.str(
    "PEERTUBE_SEARCH_URL", default="https://search.joinpeertube.org"
).rstrip("/")
# The MediathekViewWeb instance asked for Mediathek feeds; sikio.feeds.refresh.poll() moves the
# public instance's feed addresses there. See sikio.checks.
MEDIATHEK_URL = env.str("MEDIATHEK_URL", default="https://mediathekviewweb.de").rstrip("/")
# Downloaded artwork. Outside the image in production, so a new release keeps the cache.
PICTURE_CACHE_DIR = env.path(
    "PICTURE_CACHE_DIR", default=BASE_DIR / "cache" / "pictures" if DEBUG else None
)

# Content Security Policy
# https://docs.djangoproject.com/en/6.1/ref/csp/
# Every opening beyond 'self' belongs to the player. Templates carry no inline script.
SECURE_CSP = {
    "default-src": [CSP.SELF],
    # The YouTube IFrame API is the only external script. The policy admits no blob: worker, so
    # hls.js runs with enableWorker off.
    "script-src": [CSP.SELF, "https://www.youtube.com"],
    # htmx inserts its request indicator styles inline.
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    # Publisher pictures come through the site's own picture proxy.
    "img-src": [CSP.SELF, "data:"],
    # Podcast audio, PeerTube video and broadcaster films live on any HTTPS host; hls.js uses blob:.
    "media-src": [CSP.SELF, "https:", "blob:"],
    # hls.js fetches playlists and segments, and the player reports PeerTube views.
    "connect-src": [CSP.SELF, "https:"],
    "frame-src": ["https://www.youtube-nocookie.com"],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}
# Third parties such as podcast hosts get no referrer; the YouTube embed opts in per element.
# Not "no-referrer": Firefox and Safari then send "Origin: null" on fetch requests, and
# CsrfViewMiddleware rejects every htmx POST.
SECURE_REFERRER_POLICY = "same-origin"

# Authentication backends
# https://docs.djangoproject.com/en/6.1/ref/settings/#authentication-backends
# Accounts have no password; they sign in with a passkey.
AUTHENTICATION_BACKENDS = [
    "ithibati.backends.PasskeyBackend",
]

# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Password hashers
# https://docs.djangoproject.com/en/dev/topics/auth/passwords/
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/
LANGUAGE_CODE = env.str("LANGUAGE_CODE", default="en")
LANGUAGES = [
    ("en", _("English")),
    ("de", _("German")),
]
TIME_ZONE = env.str("TIME_ZONE", default="UTC")
USE_I18N = True
# The project's catalogue precedes every app's: the admin's would turn "History" into "Geschichte".
LOCALE_PATHS = [BASE_DIR / "sikio" / "locale"]
USE_TZ = True

# Static files (SCSS, CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/
# https://docs.djangoproject.com/en/6.1/ref/settings/#static-files
STATIC_ROOT = BASE_DIR / "static"
STATIC_URL = "/static/"
STATICFILES_DIRS = (str(BASE_DIR / "assets"),)
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    # Writes .br, .gz and .zstd copies next to each hashed file. asgi.py serves them.
    "staticfiles": {
        "BACKEND": "django_static_bundle.storage.HashedStaticFilesStorage",
        "OPTIONS": {
            # The entry that base.html loads; its bundle holds every module it imports.
            "bundle": ["js/app.js"],
            # Minifying drops the comments, and with them the modules' license lines.
            "banner": "// SPDX-License-Identifier: AGPL-3.0-or-later",
        },
    },
}
# Hashed names only: an immutable cache never serves a stale file. A reference that bypasses the
# static template tag gets a 404, not an old copy.
SERVESTATIC_KEEP_ONLY_HASHED_FILES = True

# User uploaded static files
# https://docs.djangoproject.com/en/6.1/ref/settings/#media-url
# https://docs.djangoproject.com/en/6.1/ref/settings/#media-root
MEDIA_URL = "/media/"
# MEDIA_ROOT names the upload directory, relative to BASE_DIR unless absolute.
# An empty value counts as unset; it would name BASE_DIR and publish the project directory.
MEDIA_ROOT = BASE_DIR / (env.str("MEDIA_ROOT", default="") or "media")

# Email through MAILERS, configured by one URL
# https://docs.djangoproject.com/en/6.1/ref/settings/#mailers
# https://docs.djangoproject.com/en/6.1/topics/email/
vars().update(email_url.settings(env.str("EMAIL_URL", default="console:")))
# The sender of invitations and address confirmations, or the URL's ?_default_from_email=.
# ithibati.E001 refuses Django's default for addressed accounts outside DEBUG.
DEFAULT_FROM_EMAIL = env.str(
    "DEFAULT_FROM_EMAIL", default=vars().get("DEFAULT_FROM_EMAIL", "webmaster@localhost")
)
# Only addressed accounts send mail. ithibati.E001 refuses a development backend for them,
# while Django's mail.E001 would also stop an instance of named accounts without EMAIL_URL.
SILENCED_SYSTEM_CHECKS = ["mail.E001"]

# Caches
# https://docs.djangoproject.com/en/6.1/ref/settings/#caches
# Django's DatabaseCache in PostgreSQL. `migrate` creates its UNLOGGED table.
CACHES = {
    "default": env.dj_cache_url("CACHE_URL", default="db://django_cache?max_entries=10000"),
    # django-structlog hands a request's log context to the task it enqueues through this cache.
    "django_structlog": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_structlog_cache",
        # A task that starts later than the default 300 seconds would lose its request_id.
        "TIMEOUT": 60 * 60 * 24,
        "OPTIONS": {"MAX_ENTRIES": 10000},
    },
}

# Tasks
# https://docs.djangoproject.com/en/6.1/topics/tasks/
# The database backend queues tasks for `manage.py db_worker`.
# TASKS_BACKEND=django.tasks.backends.immediate.ImmediateBackend runs them inside enqueue().
TASKS = {
    "default": {
        "BACKEND": env.str("TASKS_BACKEND", default="django_tasks_db.DatabaseBackend"),
    },
}
# Minutes until tasks.fail_stale_tasks marks a RUNNING task FAILED. Keep it above the runtime of
# the longest task, since a task still alive would be marked as well.
TASKS_STALE_AFTER_MINUTES = env.int(
    "TASKS_STALE_AFTER_MINUTES", default=60, validate=validate.Range(min=1)
)

# Server-sent events through django-pg-sse
# https://github.com/oliverandrich/django-pg-sse
# Its database connections in each web worker come on top of DATABASE_POOL_MAX_SIZE.
PG_SSE = {
    # events.py decides who may read a topic.
    "CAN_SUBSCRIBE": "sikio.events.can_subscribe",
    # A reconnecting stream replays missed events from this window, after which they are pruned.
    "RETENTION_HOURS": env.int("EVENTS_RETENTION_HOURS", default=24),
}

# django-tailwind-cli settings
# https://django-tailwind-cli.andrich.me/settings/
TAILWIND_CLI_USE_DAISY_UI = False
# Outside the static directories: collectstatic cannot resolve its @import "tailwindcss".
TAILWIND_CLI_SRC_CSS = "sikio/styles/app.css"

# django-rich output, with a staticfiles storage that needs no collectstatic run
# https://pypi.org/project/django-rich/
TEST_RUNNER = "sikio.test_runner.TestRunner"

# Logging through structlog and django-structlog
# https://django-structlog.readthedocs.io/
# One JSON object per line outside DEBUG. log_config.py keeps request lines free of query
# strings and user agents; no client address is logged. ProjectConfig.ready() configures
# structlog, so evaluating this module has no side effect.
LOG_FORMAT = env.str(
    "LOG_FORMAT",
    default="console" if DEBUG else "json",
    validate=validate.OneOf(["json", "console"]),
)
LOG_LEVEL = env.log_level("LOG_LEVEL", default=logging.INFO)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": log_config.formatter(structlog.processors.JSONRenderer()),
        "console": log_config.formatter(structlog.dev.ConsoleRenderer()),
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": LOG_FORMAT},
    },
    "root": {
        "handlers": ["console"],
        "level": LOG_LEVEL,
    },
    "loggers": {
        # Django's own console handler would print every django.* record a second time in DEBUG.
        "django": {"handlers": [], "level": "INFO"},
        # task_enqueued, task_started and task_succeeded on every task are noise; failures remain.
        "django_structlog.tasks.receivers": {"level": "WARNING"},
        # The scheduler logs every enqueue of a schedule; failures remain.
        "django_periodic_tasks": {"level": "WARNING"},
        # httpx2 logs every request with its URL, and a private feed URL may carry a token.
        "httpx2": {"level": "WARNING"},
        # django-structlog logs every 4xx already; 5xx stay here with their traceback.
        "django.request": {"level": "ERROR"},
    },
}
DJANGO_STRUCTLOG_IP_LOGGING_ENABLED = False
# Covers request start, 2xx and 3xx. 4xx and 5xx keep WARNING and ERROR.
DJANGO_STRUCTLOG_STATUS_DEFAULT_LOG_LEVEL = logging.DEBUG
# A server-sent event stream ends when the browser leaves, which cancels its response.
DJANGO_STRUCTLOG_REQUEST_CANCELLED_LOG_LEVEL = logging.DEBUG
DJANGO_STRUCTLOG_DJANGO_TASKS_ENABLED = True
