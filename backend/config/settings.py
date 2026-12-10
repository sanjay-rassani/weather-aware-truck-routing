"""Django settings. The app is a stateless JSON API (no database, sessions or auth) that also
serves the built React app in production."""

import os
import re
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR.parent / ".env")

DEBUG = os.environ.get("DJANGO_DEBUG", "false").lower() == "true"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or ("dev-only-insecure-key" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is not true")

ALLOWED_HOSTS = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):  # set automatically by Render
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])

INSTALLED_APPS: list[str] = []

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",  # route geometry and the JS bundle are large; gzip cuts them ~4x
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

DATABASES: dict = {}

# In-process cache for forecasts (one entry per grid cell, ~3 KB each) and routes. The default
# limit of 300 entries is smaller than a single long trip's weather cells, so raise it.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "OPTIONS": {"MAX_ENTRIES": 10_000},
    }
}

USE_TZ = True

# /api/plan receives the browser-fetched forecasts: ~1 MB for a long trip at 10-mile checkpoints.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
TIME_ZONE = "UTC"

# The React build (frontend/dist) is served from the site root by WhiteNoise: one process, one
# URL, no CORS. Vite puts a content hash in asset names, so those can be cached forever.
STATIC_URL = "/static/"
FRONTEND_DIST = BASE_DIR.parent / "frontend" / "dist"
if FRONTEND_DIST.is_dir():
    WHITENOISE_ROOT = FRONTEND_DIST
    WHITENOISE_INDEX_FILE = True
WHITENOISE_IMMUTABLE_FILE_TEST = lambda path, url: re.match(r"^/assets/.+-[\w-]{8,}\.\w+$", url)  # noqa: E731

# Render terminates HTTPS at its proxy and forwards the original scheme in this header.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}

MAPBOX_TOKEN = os.environ.get("MAPBOX_TOKEN", "")
OPEN_METEO_API_KEY = os.environ.get("OPEN_METEO_API_KEY", "")
