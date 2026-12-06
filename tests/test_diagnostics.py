"""Tests for the diagnostics download."""
from unittest.mock import MagicMock

from aiohttp import ClientResponseError, RequestInfo
from multidict import CIMultiDict, CIMultiDictProxy
from pytest_homeassistant_custom_component.common import MockConfigEntry
from yarl import URL

from custom_components.ret_ns_departures.const import (
    CONF_NS_API_KEY,
    CONF_OPERATOR,
    CONF_STATION_CODE,
    DOMAIN,
    STOP_TYPE_NS,
)
from custom_components.ret_ns_departures.diagnostics import (
    async_get_config_entry_diagnostics,
)


async def test_diagnostics_leave_out_the_key_and_the_image(hass):
    """The download shows the entry and data, but no API key or image bytes."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_OPERATOR: STOP_TYPE_NS,
            CONF_STATION_CODE: "RTD",
            CONF_NS_API_KEY: "super-secret",
        },
    )
    coordinator = MagicMock()
    coordinator.data = {"departures": [{"line": "IC"}], "train_image": b"12345"}
    coordinator.last_update_success = True
    coordinator.last_exception = None
    entry.runtime_data = coordinator

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert "super-secret" not in str(result)
    assert result["entry"]["data"][CONF_STATION_CODE] == "RTD"
    assert result["coordinator"]["train_image_bytes"] == 5
    assert "train_image" not in result["coordinator"]["data"]
    assert result["coordinator"]["data"]["departures"] == [{"line": "IC"}]


async def test_diagnostics_redact_api_key_in_last_exception(hass):
    """ClientResponseError headers and secret-bearing error messages are never leaked."""
    secret = "super-secret-ns-key-98765"
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_OPERATOR: STOP_TYPE_NS,
            CONF_STATION_CODE: "RTD",
            CONF_NS_API_KEY: secret,
        },
    )
    headers = CIMultiDictProxy(CIMultiDict({"Ocp-Apim-Subscription-Key": secret}))
    req_info = RequestInfo(
        url=URL("https://gateway.apiportal.ns.nl/reisinformatie-api/api/v2/departures"),
        method="GET",
        headers=headers,
        real_url=URL(
            "https://gateway.apiportal.ns.nl/reisinformatie-api/api/v2/departures"
        ),
    )
    coordinator = MagicMock()
    coordinator.data = {}
    coordinator.last_update_success = False
    coordinator.last_exception = ClientResponseError(
        request_info=req_info,
        history=(),
        status=401,
        message=f"Unauthorized for {secret}",
    )
    entry.runtime_data = coordinator

    result = await async_get_config_entry_diagnostics(hass, entry)

    last_exc = result["coordinator"]["last_exception"]
    assert secret not in str(result)
    assert last_exc is not None
    assert "ClientResponseError" in last_exc
    assert "401" in last_exc
