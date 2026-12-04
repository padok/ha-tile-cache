"""Constants and defaults for the tile cache integration."""

from __future__ import annotations

DOMAIN = "tile_cache"
SUBENTRY_PROVIDER = "provider"

URL_BASE = "/api/tile_cache"

# main entry data
CONF_SECRET = "secret"

# main entry options (cache settings)
CONF_CACHE_DIR = "cache_dir"
CONF_KEEP_DAYS = "keep_days"
CONF_CAP_GB = "cap_gb"
CONF_MIN_FREE_PCT = "min_free_percent"
CONF_FRESH_MIN = "fresh_minutes"
CONF_SHORT_S = "short_seconds"
CONF_CLIENT_PER_MIN = "client_fetches_per_minute"
CONF_TOTAL_PER_MIN = "total_fetches_per_minute"
CONF_LEGACY = "legacy_urls"
CONF_NEW_SECRET = "new_secret"

DEFAULT_KEEP_DAYS = 7
DEFAULT_CAP_GB = 5.0
DEFAULT_MIN_FREE_PCT = 15
DEFAULT_FRESH_MIN = 15
DEFAULT_SHORT_S = 60
DEFAULT_CLIENT_PER_MIN = 1500
DEFAULT_TOTAL_PER_MIN = 3000

# provider subentry data
CONF_SLUG = "slug"
CONF_BASE_URL = "base_url"
CONF_PATH_PREFIX = "path_prefix"
CONF_REQUESTS = "requests"
CONF_AUTH = "auth"
AUTH_NONE = "none"
AUTH_KEY = "key"
AUTH_OAUTH = "oauth"
AUTH_MODES = [AUTH_NONE, AUTH_KEY, AUTH_OAUTH]
CONF_API_KEY = "api_key"
CONF_TOKEN_URL = "token_url"
CONF_CLIENT_ID = "client_id"
CONF_CLIENT_SECRET = "client_secret"
CONF_KEY_PARAM = "key_param"
CONF_PARALLEL = "parallel"
CONF_PROVIDER_PER_MIN = "fetches_per_minute"
CONF_DISK_CACHE = "disk_cache"

REQUEST_TYPES = ["getmap", "getcapabilities", "getlegendgraphic"]
DEFAULT_PATH_PREFIX = "geoserver/"
DEFAULT_KEY_PARAM = "access_token"
DEFAULT_PARALLEL = 6
DEFAULT_PROVIDER_PER_MIN = 1500

# the providers of the YAML-era integration (imported once from `tile_cache:`)
LEGACY_PROVIDERS = [
    {"title": "DWD", CONF_SLUG: "maps.dwd.de", CONF_BASE_URL: "https://maps.dwd.de"},
    {
        "title": "EUMETSAT",
        CONF_SLUG: "view.eumetsat.int",
        CONF_BASE_URL: "https://view.eumetsat.int",
    },
]
LEGACY_PAGE_HOSTS = {"cast.home-assistant.io"}
