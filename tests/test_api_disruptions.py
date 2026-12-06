"""Tests for the NS disruptions API client."""
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientError, ClientResponseError

from custom_components.ret_ns_departures.api_disruptions import NSDisruptionsAPIClient
from custom_components.ret_ns_departures.const import NS_DISRUPTIONS_API_BASE_URL

from tests.helpers import attach_get_with_response, mock_aiohttp_response


@pytest.fixture
def mock_session():
    return MagicMock()


@pytest.fixture
def disruptions_client(mock_session):
    return NSDisruptionsAPIClient(mock_session, "test-key")


def test_parse_disruptions_minimal(disruptions_client):
    """Parser builds disruption dicts from API-shaped JSON."""
    raw = [
        {
            "id": "d1",
            "type": "DISRUPTION",
            "title": "Test storing",
            "isActive": True,
            "start": "2024-11-16T08:00:00Z",
            "end": "2024-11-16T12:00:00Z",
            "phase": {"label": "In progress"},
            "impact": {"value": 3},
            "publicationSections": [
                {
                    "section": {
                        "stations": [
                            {"name": "Rotterdam Centraal"},
                            {"name": "Utrecht Centraal"},
                        ]
                    }
                }
            ],
            "timespans": [
                {
                    "cause": {"label": "Signalling"},
                    "situation": {"label": "No trains"},
                    "additionalTravelTime": {"label": "+15 min"},
                }
            ],
            "description": "Signal failure between stations",
            "period": "morning",
            "expectedDuration": {"description": "~4h"},
        }
    ]

    parsed = disruptions_client._parse_disruptions(raw)

    assert len(parsed) == 1
    d = parsed[0]
    assert d["id"] == "d1"
    assert d["type"] == "DISRUPTION"
    assert d["title"] == "Test storing"
    assert d["is_active"] is True
    assert d["phase"] == "In progress"
    assert d["impact"] == 3
    assert d["stations"] == ["Rotterdam Centraal", "Utrecht Centraal"]
    assert d["cause"] == "Signalling"
    assert d["situation"] == "No trains"
    assert d["additional_travel_time"] == "+15 min"
    assert d["description"] == "Signal failure between stations"
    assert d["period"] == "morning"
    assert d["expected_duration"] == "~4h"


def test_parse_disruptions_skips_without_type(disruptions_client):
    """Entries without type are skipped."""
    raw = [{"id": "x", "title": "No type"}]
    assert not disruptions_client._parse_disruptions(raw)


@pytest.mark.asyncio
async def test_async_get_disruptions_success(disruptions_client, mock_session):
    payload = [
        {
            "id": "1",
            "type": "MAINTENANCE",
            "title": "Work",
            "isActive": True,
            "phase": {},
            "impact": {},
            "publicationSections": [],
            "timespans": [],
        }
    ]
    attach_get_with_response(mock_session, mock_aiohttp_response(json_data=payload))

    result = await disruptions_client.async_get_disruptions(
        station_code="Rtd", is_active=True
    )

    assert len(result) == 1
    assert result[0]["id"] == "1"
    mock_session.get.assert_called_once()
    args, kwargs = mock_session.get.call_args
    assert args[0] == NS_DISRUPTIONS_API_BASE_URL
    assert kwargs["params"]["station"] == "Rtd"
    assert kwargs["params"]["isActive"] == "true"
    assert kwargs["headers"]["Ocp-Apim-Subscription-Key"] == "test-key"


@pytest.mark.asyncio
async def test_async_get_disruptions_non_list_returns_empty(disruptions_client, mock_session):
    attach_get_with_response(
        mock_session, mock_aiohttp_response(json_data={"not": "a list"})
    )

    result = await disruptions_client.async_get_disruptions()

    assert not result


@pytest.mark.asyncio
async def test_async_get_station_disruptions_delegates(disruptions_client, mock_session):
    attach_get_with_response(mock_session, mock_aiohttp_response(json_data=[]))

    await disruptions_client.async_get_station_disruptions("Ut")

    _args, kwargs = mock_session.get.call_args
    assert kwargs["params"]["station"] == "Ut"


@pytest.mark.asyncio
async def test_async_get_disruptions_propagates_client_error(disruptions_client, mock_session):
    mock_session.get.side_effect = ClientError("fail")

    with pytest.raises(ClientError):
        await disruptions_client.async_get_disruptions()


@pytest.mark.asyncio
async def test_async_get_disruptions_falls_back_to_reisinformatie(
    disruptions_client, mock_session
):
    """If disruptions-api v3 is not in the subscription, use Reisinformatie v3."""
    denied = ClientResponseError(
        request_info=MagicMock(),
        history=(),
        status=403,
        message="Forbidden",
    )
    fallback_response = mock_aiohttp_response(
        json_data=[
            {
                "id": "fb",
                "type": "DISRUPTION",
                "title": "Fallback",
                "isActive": True,
                "phase": {},
                "impact": {},
                "publicationSections": [],
                "timespans": [],
            }
        ]
    )
    error_cm = MagicMock()
    error_cm.__aenter__ = AsyncMock(side_effect=denied)
    error_cm.__aexit__ = AsyncMock(return_value=False)
    success_cm = MagicMock()
    success_cm.__aenter__ = AsyncMock(return_value=fallback_response)
    success_cm.__aexit__ = AsyncMock(return_value=False)
    mock_session.get.side_effect = [error_cm, success_cm]

    result = await disruptions_client.async_get_disruptions(station_code="Rtd")

    assert result[0]["id"] == "fb"
    assert mock_session.get.call_count == 2
    assert "/reisinformatie-api/api/v3/disruptions" in mock_session.get.call_args[0][0]

    # A second poll goes straight to the fallback endpoint instead of repeating 403.
    mock_session.get.side_effect = [success_cm]
    second = await disruptions_client.async_get_disruptions(station_code="Rtd")
    assert second[0]["id"] == "fb"
    assert mock_session.get.call_count == 3


def test_parse_disruptions_handles_json_null_collections(disruptions_client):
    """Explicit JSON nulls for sections, timespans, and duration do not crash."""
    raw = [
        {
            "id": "d2",
            "type": "DISRUPTION",
            "title": "Null fields",
            "isActive": True,
            "phase": None,
            "impact": None,
            "publicationSections": None,
            "timespans": None,
            "expectedDuration": None,
            "period": None,
        }
    ]
    parsed = disruptions_client._parse_disruptions(raw)
    assert len(parsed) == 1
    assert parsed[0]["stations"] == []
    assert parsed[0]["period"] == ""


@pytest.mark.asyncio
async def test_disruptions_request_disables_redirects_and_rejects_3xx(
    disruptions_client, mock_session
):
    """Disruptions requests pass allow_redirects=False and reject 3xx responses."""
    attach_get_with_response(mock_session, mock_aiohttp_response(status=302))

    with pytest.raises(ClientError):
        await disruptions_client.async_get_disruptions()
    for call in mock_session.get.call_args_list:
        assert call[1]["allow_redirects"] is False
