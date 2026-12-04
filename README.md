# Tile cache for Home Assistant

A relay and disk cache for WMS map images (weather radar, satellite) shown on Home Assistant dashboards,
for example with map-timeline-card (HACS) or any map card that takes a WMS URL.

Point the card at your Home Assistant instead of the map server:

```
https://<your HA>/api/tile_cache/<secret>/<provider>/<path>?<WMS query>
        -> https://<provider server>/<path>?<WMS query>
```

What you get:

- **Past frames are cached.** A GetMap request whose `TIME` lies more than 15 minutes in the past is fetched
  once, stored on disk (default `/media/tile_cache`, outside HA backups) and sent with a long browser max-age.
  The provider sees each frame once, however many screens and reloads show it.
- **Keys stay on the server.** A fixed API key, or an OAuth2 client-credentials token that the integration
  renews itself (EUMETSAT), is added to the upstream request. It never appears in the dashboard config or the
  browser, and it is removed from capabilities and error documents before they are passed on.
- **Limits.** Upstream fetches are limited per client, per provider and overall; the cache has a size cap.
- **Configured in the UI.** Cache settings under *Configure*, each map server as a *provider* with
  *Add provider* (presets for DWD and EUMETSAT).

## Install

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=padok&repository=ha-tile-cache&category=integration)

Marketplace (Home Assistant 2026.11+) or HACS: open the link above, or add `https://github.com/padok/ha-tile-cache` as a
custom repository (category *Integration*), install *Tile cache*, restart.
Manual: copy `custom_components/tile_cache` into your `config/custom_components/`, restart.
<!-- ha-marketplace:exclude-end -->

Settings and statistics: since 1.1.0 the integration also has sensors for the cache size and limit, and counters for
cache hits, upstream fetches, rate-limited and failed requests.

Then *Settings → Devices & services → Add integration → Tile cache*.

## Set up

1. **Add provider** on the Tile cache card. Choose a preset or *Other WMS server*:
   - *URL name*: the part after the secret in dashboard URLs (`maps.dwd.de`).
   - *Server address*: `https://maps.dwd.de`.
   - *Allowed path prefix*: only these paths are relayed (`geoserver/`).
   - *Allowed WMS requests*: GetMap, GetCapabilities, GetLegendGraphic.
   - *Authentication*: none, a fixed API key, or OAuth2 client credentials (token URL, client ID, secret).
     *Query parameter* is the name the key is sent as (`access_token`).
   - Limits per provider and whether past frames are kept on disk.
2. **Configure** shows the URL prefix with your secret. In your map card, replace the provider's address,
   for example

   ```yaml
   url: https://maps.dwd.de/geoserver/dwd/Radar_wn-product_1x1km_ger/ows
   ```

   with

   ```yaml
   url: https://ha.example.org/api/tile_cache/<secret>/maps.dwd.de/geoserver/dwd/Radar_wn-product_1x1km_ger/ows
   ```

### Settings (Configure)

| Setting | Default | Meaning |
| --- | --- | --- |
| Cache folder | `/media/tile_cache` (else `<config>/tile_cache`) | Where past frames are stored |
| Keep past frames for | 7 days | Files older than this are deleted hourly; also the browser max-age |
| Maximum cache size | 5 GB | Past the cap, the oldest files go until the cache is at 80 % |
| Keep at least this much of the disk free | 15 % | Below it, the oldest frames are deleted and new ones are only relayed, not stored (checked hourly and at most every 5 s before storing); 0 = off |
| Frames younger than this are not stored | 15 min | Recent and forecast frames still change |
| Browser max-age for recent frames | 60 s | Also how long GetCapabilities is kept in memory |
| Upstream fetches per client / in total | 1500 / 3000 per minute | Cache hits do not count |
| Also accept old URLs without the secret | off | Only for moving from the YAML version |
| Generate a new secret | – | Old dashboard URLs stop working at once |

## Security

Map libraries load images without the Home Assistant login, so the relay cannot require it. Instead every URL
carries a random secret (32 characters, made at setup). Without it the relay answers 404 and fetches nothing.

- Anyone who can read your dashboard configuration can see the secret. Treat it like a password, and generate
  a new one under *Configure* if it leaks (for example in a dashboard export pushed to a public repository).
- Even with the secret, the relay only reaches the providers you configured, only under their path prefix,
  only for the WMS requests you allowed, within the limits above.
- Diagnostics redact the secret and all keys.

## Provider terms

You are responsible for using each provider within its terms. Show the attribution the provider requires on
your map card.

- **DWD** (maps.dwd.de): geodata services are licensed CC BY 4.0 under GeoNutzV, attribution
  "Quelle: Deutscher Wetterdienst". DWD publishes no rate limit; keep the default limits.
- **EUMETSAT** (view.eumetsat.int): WMS images are Core data under the EUMETSAT data policy, CC BY 4.0;
  attribution "EUMETSAT [year]" (add "Contains modified" if you change the images). Licensed layers need a token:
  register on the EUMETSAT EO Portal, get consumer key and secret at <https://api.eumetsat.int/api-key/>, and use
  them with the EUMETSAT preset (OAuth2, token URL `https://api.eumetsat.int/token`). EUMETSAT's GeoServer slows
  down bursts of requests; the cache helps.

## Moving from the YAML version (0.x)

If your configuration still has `tile_cache:`, the integration imports it once at start-up: DWD and EUMETSAT
as providers (without keys: add one under *Edit provider* if a layer needs it), and *Also accept old URLs without the
secret* switched on, so existing dashboards keep working. A repair issue lists the remaining steps: remove
`tile_cache:` from YAML, change the dashboard URLs to the new prefix, switch old URLs off.

## Development

```
pip install -r requirements_test.txt
pytest
```

The tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component)
and need Linux or WSL.

## License

MIT
