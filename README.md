<img src="https://raw.githubusercontent.com/padok/ha-tile-cache/main/custom_components/tile_cache/brand/icon@2x.png" alt="Tile cache icon" width="128" align="right">

# Tile cache for Home Assistant

A relay and disk cache for the map images on your dashboards: WMS layers (weather radar, satellite) and
XYZ map tiles from services with API keys (Mapbox, MapTiler, Thunderforest, Stadia Maps, or any other tile server).

Point the map card at your Home Assistant instead of the map server:

```
https://<your HA>/api/tile_cache/<secret>/<provider>/<path>?<query>
        -> https://<provider server>/<path>?<query>
```

What you get:

- **Images are fetched once.** Past WMS frames (`TIME` more than 15 minutes ago) and XYZ tiles are stored on disk
  (default `/media/tile_cache`) and sent with a long browser max-age. The provider sees each image once,
  however many screens and reloads show it. Recent and forecast frames are relayed, not stored.
- **Keys stay on the server.** A fixed API key, or an OAuth2 client-credentials token that the integration
  renews itself (EUMETSAT), is added to the upstream request. It never appears in the dashboard config or the
  browser, and it is removed from capabilities and error documents before they are passed on.
- **Limits.** Upstream fetches are limited per client, per provider and overall; the cache has a size cap and
  keeps a share of the disk free.
- **Configured in the UI.** Cache settings under *Configure*, each map server as a *provider* with
  *Add provider* (presets for DWD, EUMETSAT, Mapbox, MapTiler, Thunderforest and Stadia Maps).
- **Entities.** Sensors for cache size and limit, and counters for cache hits, upstream fetches, rate-limited and
  failed requests; a *Clear cache* button; a repair notice when the disk is too full to store anything.

## Install

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=padok&repository=ha-tile-cache&category=integration)

Marketplace or HACS: open the link above, or add `https://github.com/padok/ha-tile-cache` as a custom repository
(category *Integration*), install *Tile cache*, restart.
Manual: copy `custom_components/tile_cache` into your `config/custom_components/`, restart.
<!-- ha-marketplace:exclude-end -->

Then *Settings → Devices & services → Add integration → Tile cache*. Home Assistant 2026.2 or newer.

## Set up

1. **Add provider** on the Tile cache card. Choose a preset or *Other WMS server* / *Other tile server (XYZ)*:
   - *URL name*: the part after the secret in dashboard URLs (`maps.dwd.de`).
   - *Server address*: `https://maps.dwd.de`.
   - *Allowed path prefix*: only these paths are relayed (`geoserver/`).
   - *Allowed requests*: GetMap, GetCapabilities, GetLegendGraphic (WMS) and/or XYZ tiles
     (paths ending in `zoom/x/y`, for example `.../5/17/11.png` or Mapbox `.../256/5/17/11@2x`).
   - *Authentication*: none, a fixed API key, or OAuth2 client credentials (token URL, client ID, secret).
     *Query parameter* is the name the key is sent as (Mapbox `access_token`, MapTiler `key`,
     Thunderforest `apikey`, Stadia `api_key`).
   - Limits per provider and whether images are kept on disk.
2. **Edit provider** shows the dashboard URL for that provider. In your map card, replace the provider's address
   with it. For example a WMS layer in map-timeline-card:

   ```yaml
   url: https://maps.dwd.de/geoserver/dwd/Radar_wn-product_1x1km_ger/ows
   ```

   becomes

   ```yaml
   url: https://ha.example.org/api/tile_cache/<secret>/maps.dwd.de/geoserver/dwd/Radar_wn-product_1x1km_ger/ows
   ```

   and a tile layer

   ```
   https://api.maptiler.com/maps/streets-v2/256/{z}/{x}/{y}.png?key=YOUR-KEY
   ```

   becomes (no key: the relay adds it)

   ```
   https://ha.example.org/api/tile_cache/<secret>/api.maptiler.com/maps/streets-v2/256/{z}/{x}/{y}.png
   ```

The URL uses your external URL (or Home Assistant Cloud URL) when one is set, else the internal one.

### Settings (Configure)

| Setting | Default | Meaning |
| --- | --- | --- |
| Cache folder | `<media>/tile_cache` (else `<config>/tile_cache`) | A folder of its own; only cache files in it are ever deleted |
| Keep past frames and tiles for | 7 days | Older files are deleted hourly; also the browser max-age |
| Maximum cache size | 5 GB | Past the cap, the oldest files go until the cache is at 80 % |
| Keep at least this much of the disk free | 15 % | Below it, the oldest files are deleted and new ones are only relayed, not stored; a repair notice says so. 0 = off |
| Frames younger than this are not stored | 15 min | Recent and forecast WMS frames still change |
| Browser max-age for recent frames | 60 s | Also how long GetCapabilities is kept in memory |
| Upstream fetches per client / in total | 1500 / 3000 per minute | Cache hits do not count |
| Generate a new secret | – | Old dashboard URLs stop working at once |

On Home Assistant OS, `/media` is outside the backups. On Container and Core installs the media folder is often
inside the configuration folder: pick a cache folder outside it if your backups should not include the cache.

## Security

Map libraries load images without the Home Assistant login, so the relay cannot require it. Instead every URL
carries a random secret (32 characters, made at setup). Without it the relay answers 404 and fetches nothing.

- Anyone who can read your dashboard configuration can see the secret. Treat it like a password, and generate
  a new one under *Configure* if it leaks (for example in a dashboard export pushed to a public repository).
- Even with the secret, the relay only reaches the providers you configured, only under their path prefix,
  only for the requests you allowed, within the limits above. It does not follow redirects, so a key never
  goes to another host.
- Answers are sandboxed (`Content-Security-Policy: sandbox`) and HTML is refused, so nothing a map server sends
  can run scripts on Home Assistant's address.
- Diagnostics redact the secret and all keys.
- Behind a reverse proxy, set `use_x_forwarded_for` and `trusted_proxies` in Home Assistant's `http:`
  configuration; otherwise every client counts as the proxy for the per-client limit.

## Troubleshooting

| Answer | Meaning |
| --- | --- |
| 404 | Wrong secret, unknown URL name, or a path outside the provider's prefix |
| 400 | The request type is not allowed for this provider (no `REQUEST=` and not a `z/x/y` tile path, or a WMS request the provider does not allow) |
| 429 | A fetch limit was reached; cached images are still served |
| 502 | The provider did not answer, redirected, or sent more than 32 MB |
| 401 / 403 | Passed on from the provider: check the key, or the OAuth client ID and secret |

Keys restricted to an HTTP referrer or origin (an option at MapTiler and Stadia Maps) do not work from a server:
use a key without that restriction, or restricted to your Home Assistant's IP address.

## Provider terms

You are responsible for using each provider within its terms. Show the attribution the provider requires on
your map card, and set *Keep past frames and tiles for* no longer than a provider allows (or turn the disk
cache off for that provider). Read the current terms of the service you use; in short:

- **DWD** (maps.dwd.de): geodata services are licensed CC BY 4.0 under GeoNutzV, attribution
  "Quelle: Deutscher Wetterdienst". DWD publishes no rate limit; keep the default limits.
- **EUMETSAT** (view.eumetsat.int): WMS images are Core data under the EUMETSAT data policy, CC BY 4.0;
  attribution "EUMETSAT [year]" (add "Contains modified" if you change the images). Licensed layers need a token:
  register on the EUMETSAT EO Portal, get a consumer key and secret on its API key page, and use them with the
  EUMETSAT preset (OAuth2, token URL `https://api.eumetsat.int/token`).
- **Mapbox**: the terms limit caching and storing tiles outside Mapbox SDKs, so the preset has the disk cache
  off; the relay still keeps the token out of the browser. Show the Mapbox logo and attribution.
- **MapTiler, Thunderforest, Stadia Maps**: attribution is required; free plans have request quotas and are
  often for non-commercial use only. The cache keeps you well inside a quota.
- **openstreetmap.org tiles**: their tile usage policy does not suit heavy or automated use; prefer a tile
  service with a key.

## Uninstall

Remove the integration, then delete the cache folder (default `/media/tile_cache`) if you no longer need it.

## Development

```
pip install -r requirements_test.txt
pytest
```

The tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component)
and need Linux or WSL. `python tools/make_icon.py custom_components/tile_cache/brand` redraws the icon.

Releases use semantic versions: set `version` in `manifest.json`, then publish a GitHub release tagged `vX.Y.Z`
(pre-release for betas). The release workflow checks that tag and manifest agree and attaches `tile_cache.zip`,
which the Marketplace and HACS install.

## License

MIT
