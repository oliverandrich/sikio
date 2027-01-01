# syntax=docker.io/docker/dockerfile:1
# SPDX-License-Identifier: AGPL-3.0-or-later

# Stage 1: General debian environment
FROM debian:stable-slim AS linux-base

# Assure UTF-8 encoding is used.
ENV LC_CTYPE=C.utf8
# Write output at once. Without a tty, Python buffers stdout until the process exits.
ENV PYTHONUNBUFFERED=1
# manage.py runprodserver runs granian, which binds to 127.0.0.1 unless told otherwise.
ENV GRANIAN_HOST=0.0.0.0
# Location of the virtual environment
ENV UV_PROJECT_ENVIRONMENT="/venv"
# Location of the python installation via uv
ENV UV_PYTHON_INSTALL_DIR="/python"
# Byte compile the python files on installation
ENV UV_COMPILE_BYTECODE=1
# Python version to use
ENV UV_PYTHON=python3.14
# Tweaking the PATH variable for easier use
ENV PATH="$UV_PROJECT_ENVIRONMENT/bin:$PATH"

# Update debian and install general required dependencies
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install --no-install-recommends -y ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

# Stage 2: Python environment
FROM linux-base AS python-base

# Install debian dependencies
RUN apt-get update \
    && apt-get install --no-install-recommends -y build-essential gettext \
    && rm -rf /var/lib/apt/lists/*

# Install uv, pinned so a rebuild does not change the toolchain
COPY --from=ghcr.io/astral-sh/uv:0.12.22 /uv /usr/local/bin/uv

# Create virtual environment and install dependencies
COPY pyproject.toml ./
COPY uv.lock ./
RUN uv sync --all-extras --frozen --no-dev --group build --no-install-project

# Stage 3: Building environment
FROM python-base AS builder-base

WORKDIR /app
COPY . /app

# Installs Sikio itself, editable from /app, so its metadata carries the version.
# The build context holds no .git, so the release workflow passes the tag's version.
ARG VERSION=0.0.0
RUN SETUPTOOLS_SCM_PRETEND_VERSION=$VERSION uv sync --all-extras --frozen --no-dev --group build

# Build static files. The system checks need runtime settings such as SITE_URL, which a build has not.
RUN python manage.py tailwind build --skip-checks
RUN python manage.py collectstatic --no-input
# Only collectstatic runs esbuild, so the image leaves its binary out.
RUN uv pip uninstall --python "$UV_PROJECT_ENVIRONMENT" esbuild-bin

# Compile translation files
RUN python manage.py compilemessages

# Stage 4: Webapp environment
FROM linux-base AS webapp

# Create a non-root user
RUN useradd -m appuser

# Uploads and the picture cache live outside the image, so a new release keeps them. A named
# volume mounted here takes the directory's owner on first use, so the non-root user can write.
ENV MEDIA_ROOT=/data/media
ENV PICTURE_CACHE_DIR=/data/pictures
RUN mkdir -p /data/media /data/pictures && chown -R appuser:appuser /data
VOLUME /data

# Copy python, virtual env and static assets
COPY --from=builder-base $UV_PYTHON_INSTALL_DIR $UV_PYTHON_INSTALL_DIR
COPY --from=builder-base $UV_PROJECT_ENVIRONMENT $UV_PROJECT_ENVIRONMENT
COPY --from=builder-base --exclude=uv.lock --exclude=pyproject.toml /app /app

# Change ownership of the application files to the non-root user
RUN chown -R appuser:appuser /app $UV_PROJECT_ENVIRONMENT $UV_PYTHON_INSTALL_DIR

# Switch to the non-root user
USER appuser

# Start the application server. `docker run <image> worker` starts the task worker.
# No HEALTHCHECK: it would apply to the worker too, which serves no HTTP. Set one on web alone.
WORKDIR /app
EXPOSE 8000
ENTRYPOINT ["docker/entrypoint.sh"]
CMD ["web"]
