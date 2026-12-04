"""Config flow, provider subentries, options and the YAML import."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.tile_cache.const import (
    AUTH_KEY,
    AUTH_NONE,
    AUTH_OAUTH,
    CONF_API_KEY,
    CONF_AUTH,
    CONF_CAP_GB,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_LEGACY,
    CONF_NEW_SECRET,
    CONF_SECRET,
    CONF_SLUG,
    CONF_TOKEN_URL,
    DOMAIN,
    SUBENTRY_PROVIDER,
)

from .conftest import API_KEY, SECRET


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert len(entry.data[CONF_SECRET]) >= 32
    assert entry.options[CONF_LEGACY] is False
    # only one instance
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert again["type"] is FlowResultType.ABORT
    assert again["reason"] == "single_instance_allowed"


async def _start_provider(hass, entry, preset: str):
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_PROVIDER), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"preset": preset})
    assert result["step_id"] == "provider"
    return result


def _form(**overrides):
    base = {
        "title": "Other",
        CONF_SLUG: "Wms.Example",
        "base_url": "https://wms.example.org/",
        "path_prefix": "/ows/",
        "requests": ["getmap"],
        CONF_AUTH: AUTH_NONE,
        "parallel": 4,
        "fetches_per_minute": 100,
        "disk_cache": True,
    }
    return base | overrides


async def test_add_provider(hass: HomeAssistant, make_entry) -> None:
    entry = make_entry(providers=[])
    await hass.config_entries.async_setup(entry.entry_id)
    result = await _start_provider(hass, entry, "custom")
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], _form())
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (sub,) = entry.subentries.values()
    assert sub.title == "Other"
    assert sub.data[CONF_SLUG] == "wms.example"
    assert sub.data["base_url"] == "https://wms.example.org"
    assert sub.data["path_prefix"] == "ows/"
    assert CONF_API_KEY not in sub.data
    await hass.async_block_till_done()
    assert "wms.example" in hass.data[DOMAIN].providers  # reloaded with the new provider


async def test_add_provider_errors(hass: HomeAssistant, make_entry) -> None:
    entry = make_entry()
    await hass.config_entries.async_setup(entry.entry_id)
    result = await _start_provider(hass, entry, "custom")
    for form, field, error in [
        (_form(**{CONF_SLUG: "bad slug/"}), CONF_SLUG, "invalid_slug"),
        (_form(**{CONF_SLUG: "maps.dwd.de"}), CONF_SLUG, "slug_taken"),
        (_form(base_url="ftp://x"), "base_url", "invalid_url"),
        (_form(base_url="https://x.org/?a=1"), "base_url", "invalid_url"),
        (_form(path_prefix="a/../b"), "path_prefix", "invalid_prefix"),
        (_form(requests=[]), "requests", "no_requests"),
        (_form(**{CONF_AUTH: AUTH_KEY}), CONF_API_KEY, "key_missing"),
        (_form(**{CONF_AUTH: AUTH_OAUTH, CONF_TOKEN_URL: "https://t.example/token"}), "base", "oauth_missing"),
    ]:
        result = await hass.config_entries.subentries.async_configure(result["flow_id"], form)
        assert result["type"] is FlowResultType.FORM, form
        assert result["errors"].get(field) == error, (form, result["errors"])


async def test_oauth_provider_checks_token(hass: HomeAssistant, make_entry, aioclient_mock) -> None:
    entry = make_entry(providers=[])
    await hass.config_entries.async_setup(entry.entry_id)
    aioclient_mock.post("https://api.eumetsat.int/token", status=401)
    result = await _start_provider(hass, entry, "eumetsat")
    form = _form(
        **{
            CONF_SLUG: "view.eumetsat.int",
            "base_url": "https://view.eumetsat.int",
            CONF_AUTH: AUTH_OAUTH,
            CONF_TOKEN_URL: "https://api.eumetsat.int/token",
            CONF_CLIENT_ID: "id",
            CONF_CLIENT_SECRET: "secret",
        }
    )
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], form)
    assert result["errors"] == {"base": "token_failed"}
    aioclient_mock.clear_requests()
    aioclient_mock.post("https://api.eumetsat.int/token", json={"access_token": "T", "expires_in": 3600})
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (sub,) = entry.subentries.values()
    assert sub.data[CONF_CLIENT_SECRET] == "secret"


async def test_reconfigure_keeps_key_when_left_empty(hass: HomeAssistant, make_entry) -> None:
    entry = make_entry()
    await hass.config_entries.async_setup(entry.entry_id)
    eum = next(s for s in entry.subentries.values() if s.data[CONF_SLUG] == "view.eumetsat.int")
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_PROVIDER), context={"source": SOURCE_RECONFIGURE, "subentry_id": eum.subentry_id}
    )
    assert result["type"] is FlowResultType.FORM
    assert SECRET in result["description_placeholders"]["url"]
    # the stored key is not sent to the form
    suggested = {str(k): k.description for k in result["data_schema"].schema}
    assert all(API_KEY not in str(v) for v in suggested.values())
    form = _form(**{CONF_SLUG: "view.eumetsat.int", "title": "EUMETSAT", CONF_AUTH: AUTH_KEY})
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries[eum.subentry_id].data[CONF_API_KEY] == API_KEY
    # switching to no auth removes the stored key
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_PROVIDER), context={"source": SOURCE_RECONFIGURE, "subentry_id": eum.subentry_id}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], form | {CONF_AUTH: AUTH_NONE}
    )
    assert CONF_API_KEY not in entry.subentries[eum.subentry_id].data


async def test_options_and_new_secret(hass: HomeAssistant, make_entry) -> None:
    entry = make_entry()
    await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert SECRET in result["description_placeholders"]["base_url"]
    options = dict(entry.options) | {CONF_CAP_GB: 1.5, CONF_NEW_SECRET: True}
    result = await hass.config_entries.options.async_configure(result["flow_id"], options)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_CAP_GB] == 1.5
    assert CONF_NEW_SECRET not in entry.options
    assert entry.data[CONF_SECRET] != SECRET
    relay = hass.data[DOMAIN]
    assert relay.secret == entry.data[CONF_SECRET]
    assert relay.settings.cap_bytes == int(1.5 * 1024**3)


async def test_yaml_import(hass: HomeAssistant) -> None:
    with open(hass.config.path("secrets.yaml"), "w", encoding="utf-8") as f:  # noqa: ASYNC230 - test setup
        f.write("other: x\neumetsat_access_token: 'TOKEN-FROM-SECRETS'\n")
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: None})
    await hass.async_block_till_done()
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.options[CONF_LEGACY] is True
    subs = {s.data[CONF_SLUG]: s for s in entry.subentries.values()}
    # the old version's secrets.yaml key is not taken over (EUMETSAT View needs none)
    assert {slug: s.data[CONF_AUTH] for slug, s in subs.items()} == {
        "maps.dwd.de": AUTH_NONE,
        "view.eumetsat.int": AUTH_NONE,
    }
    assert "TOKEN-FROM-SECRETS" not in str(entry.subentries)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "yaml_deprecated")
    assert hass.data[DOMAIN].settings.legacy


async def test_diagnostics_redacted(hass: HomeAssistant, make_entry) -> None:
    from custom_components.tile_cache.diagnostics import async_get_config_entry_diagnostics

    entry = make_entry()
    await hass.config_entries.async_setup(entry.entry_id)
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    assert SECRET not in text
    assert API_KEY not in text
