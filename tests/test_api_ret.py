"""Tests for the RET website client (HTML parsing)."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientError
from bs4 import BeautifulSoup
from freezegun import freeze_time

from custom_components.ret_ns_departures.api_ret import RETAPIClient, RETMarkupError
from custom_components.ret_ns_departures.const import MAX_RET_HTML_BYTES

from tests.helpers import (
    attach_get_router,
    attach_get_with_response,
    mock_aiohttp_response,
    set_body,
)


def _ret_departure_row(
    line_text: str,
    destination: str,
    time_hm: str,
    *,
    minutes: str | None = "30",
) -> str:
    """Minimal HTML matching RETAPIClient._parse_departures selectors."""
    minutes_html = ""
    if minutes is not None:
        minutes_html = (
            f'<span class="favorite__time__amount minutes">{minutes}</span>'
        )
    return f"""<a class="modal__toggle--generated" href="#">
<span class="favorite__info">{line_text}</span>
<div class="favorite__stop">
<span class="favorite__info">Via</span>
<span class="favorite__info">{destination}</span>
</div>
<span class="favorite__time__amount">{time_hm}</span>
{minutes_html}
</a>"""


def _ret_page(*rows: str) -> str:
    return f"<html><body>{''.join(rows)}</body></html>"


@pytest.fixture
def mock_session():
    """Create a mock aiohttp session."""
    return MagicMock()


@pytest.fixture
def ret_client(mock_session):
    """Create a RET API client with mocked session."""
    return RETAPIClient(mock_session)


@pytest.mark.asyncio
async def test_get_departures_parses_rows(ret_client, mock_session):
    """Departures are parsed from halt HTML; rows with relative minutes are kept as future."""
    html = _ret_page(
        _ret_departure_row("Tram 8", "Nesselande", "12:00", minutes="25"),
        _ret_departure_row("Bus 33", "Centrum", "12:05", minutes="40"),
    )
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    departures = await ret_client.async_get_departures("beurs", max_results=5)

    assert len(departures) == 2
    lines = {d["line"] for d in departures}
    assert lines == {"8", "33"}
    dests = {d["destination"] for d in departures}
    assert dests == {"Nesselande", "Centrum"}
    assert all(d["operator"] == "RET" for d in departures)
    assert departures[0]["actual_time"] <= departures[1]["actual_time"]


@pytest.mark.asyncio
async def test_get_departures_line_filter(ret_client, mock_session):
    """Line filter excludes non-matching lines."""
    html = _ret_page(
        _ret_departure_row("Tram 2", "A", "10:00", minutes="10"),
        _ret_departure_row("Tram 9", "B", "10:01", minutes="11"),
    )
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    departures = await ret_client.async_get_departures(
        "schiekade", max_results=5, line_filter=["2"]
    )

    assert len(departures) == 1
    assert departures[0]["line"] == "2"
    assert departures[0]["destination"] == "A"


@pytest.mark.asyncio
async def test_get_departures_stop_slug_in_url(ret_client, mock_session):
    """Stop ID is lowercased and spaces become hyphens in the request URL."""
    html = _ret_page(_ret_departure_row("Metro A", "X", "08:00", minutes="5"))
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    await ret_client.async_get_departures("Centraal Station", max_results=3)

    mock_session.get.assert_called_once()
    url = mock_session.get.call_args[0][0]
    assert url.endswith("/centraal-station.html")


@pytest.mark.asyncio
async def test_get_departures_network_error(ret_client, mock_session):
    """ClientError from aiohttp is propagated."""
    mock_session.get.side_effect = ClientError("Network error")

    with pytest.raises(ClientError):
        await ret_client.async_get_departures("beurs")


@pytest.mark.asyncio
async def test_get_departures_empty_html(ret_client, mock_session):
    """A departure board with no rows yields an empty list."""
    html = _ret_page('<div class="busline__display busline__display--departures"></div>')
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    departures = await ret_client.async_get_departures("beurs")

    assert departures == []


async def test_page_without_departure_board_is_an_error(ret_client, mock_session):
    """A page with no board at all is reported, not read as "no service"."""
    attach_get_with_response(
        mock_session, mock_aiohttp_response(text="<html><body><h1>Beurs</h1></body></html>")
    )

    with pytest.raises(RETMarkupError):
        await ret_client.async_get_departures("beurs")


async def test_unreadable_departure_rows_are_an_error(ret_client, mock_session):
    """Rows that have lost their line and time fields are reported."""
    html = _ret_page('<a class="modal__toggle--generated"><span>Tram 8</span></a>')
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    with pytest.raises(RETMarkupError):
        await ret_client.async_get_departures("beurs")


@pytest.mark.asyncio
@freeze_time("2024-11-16 12:00:00+01:00")
async def test_delayed_departure_stays_today_with_delay(ret_client, mock_session):
    """A scheduled time just in the past is a delayed departure, not tomorrow's."""
    html = _ret_page(_ret_departure_row("Tram 8", "Nesselande", "11:50", minutes="5"))
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    departures = await ret_client.async_get_departures("beurs")

    assert len(departures) == 1
    dep = departures[0]
    assert dep["scheduled_time"].day == 16
    assert (dep["scheduled_time"].hour, dep["scheduled_time"].minute) == (11, 50)
    # Actual departure is now + 5 minutes -> 15 minutes late
    assert (dep["actual_time"].hour, dep["actual_time"].minute) == (12, 5)
    assert dep["delay"] == 15


@pytest.mark.asyncio
@freeze_time("2024-11-16 12:00:00+01:00")
async def test_far_past_time_rolls_to_tomorrow(ret_client, mock_session):
    """Times more than a few hours in the past belong to tomorrow."""
    html = _ret_page(_ret_departure_row("Metro A", "Binnenhof", "01:00", minutes=None))
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    departures = await ret_client.async_get_departures("beurs")

    assert len(departures) == 1
    assert departures[0]["scheduled_time"].day == 17
    assert departures[0]["delay"] == 0


@pytest.mark.asyncio
async def test_validate_stop_success(ret_client, mock_session):
    """Validation succeeds when departures can be fetched."""
    html = _ret_page(_ret_departure_row("Tram 1", "Y", "09:00", minutes="15"))
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    assert await ret_client.async_validate_stop("beurs") is True


@pytest.mark.asyncio
async def test_validate_stop_client_error_propagates(ret_client, mock_session):
    """A network failure is not reported as an invalid stop."""
    mock_session.get.side_effect = ClientError("Connection reset")

    with pytest.raises(ClientError):
        await ret_client.async_validate_stop("beurs")


@pytest.mark.asyncio
async def test_validate_stop_timeout_propagates(ret_client, mock_session):
    """A timeout is not reported as a valid stop."""
    mock_session.get.side_effect = TimeoutError()

    with pytest.raises(TimeoutError):
        await ret_client.async_validate_stop("beurs")


@pytest.mark.asyncio
async def test_validate_stop_rejects_path_characters(ret_client, mock_session):
    """A stop ID that is not a plain slug is rejected without a request."""
    assert await ret_client.async_validate_stop("../../home/contact") is False
    assert await ret_client.async_validate_stop("beurs?x=1") is False
    mock_session.get.assert_not_called()


def _inactive_halt_page() -> str:
    return """<html><body>
<div class="timetable__notice">
<p class="timetable__notice__content">
Op dit moment wordt er op deze lijn niet gereden. Kies een andere stop.
</p>
</div>
</body></html>"""


@pytest.mark.asyncio
async def test_centraal_station_alias_uses_rotterdam_centraal(ret_client, mock_session):
    """The documented centraal-station slug is a dead RET page; use the live halt."""
    attach_get_router(
        mock_session,
        [
            ("/centraal-station.html", mock_aiohttp_response(text=_inactive_halt_page())),
            (
                "/rotterdam-centraal.html",
                mock_aiohttp_response(
                    text=_ret_page(
                        _ret_departure_row("Tram 5", "Carnisselande", "12:00", minutes="8")
                    )
                ),
            ),
        ],
    )

    departures = await ret_client.async_get_departures("centraal-station")

    assert len(departures) == 1
    assert departures[0]["line"] == "5"
    assert departures[0]["destination"] == "Carnisselande"


@pytest.mark.asyncio
async def test_inactive_halt_without_alias_is_empty(ret_client, mock_session):
    """A halt RET marks out of service yields no departures."""
    attach_get_with_response(mock_session, mock_aiohttp_response(text=_inactive_halt_page()))

    departures = await ret_client.async_get_departures("unknown-halt")

    assert departures == []


@pytest.mark.asyncio
async def test_search_resolves_inactive_slug_to_live_halt(ret_client, mock_session):
    """RET halte search is used when the requested slug is out of service."""
    attach_get_router(
        mock_session,
        [
            (
                "tx_retsearch_search",
                mock_aiohttp_response(
                    json_data={
                        "count": 1,
                        "results": [
                            {
                                "title": "Rotterdam Centraal",
                                "url": "/home/reizen/halte/rotterdam-centraal.html",
                            }
                        ],
                    }
                ),
            ),
            ("/dead-halt.html", mock_aiohttp_response(text=_inactive_halt_page())),
            (
                "/rotterdam-centraal.html",
                mock_aiohttp_response(
                    text=_ret_page(
                        _ret_departure_row("Metro E", "Slinge", "09:00", minutes="4")
                    )
                ),
            ),
        ],
    )

    departures = await ret_client.async_get_departures("dead-halt")

    assert len(departures) == 1
    assert departures[0]["line"] == "E"


@pytest.mark.asyncio
async def test_validate_stop_rejects_inactive_halt(ret_client, mock_session):
    """Validation fails when RET says the halt is not in service."""
    attach_get_router(
        mock_session,
        [
            ("/ghost-stop.html", mock_aiohttp_response(text=_inactive_halt_page())),
            (
                "tx_retsearch_search",
                mock_aiohttp_response(json_data={"count": 0, "results": []}),
            ),
        ],
    )

    assert await ret_client.async_validate_stop("ghost-stop") is False


@pytest.mark.asyncio
async def test_validate_stop_accepts_alias_for_inactive_page(ret_client, mock_session):
    """centraal-station validates once the live rotterdam-centraal page is found."""
    attach_get_router(
        mock_session,
        [
            ("/centraal-station.html", mock_aiohttp_response(text=_inactive_halt_page())),
            (
                "/rotterdam-centraal.html",
                mock_aiohttp_response(
                    text=_ret_page(_ret_departure_row("Tram 3", "Keizerswaard", "10:00"))
                ),
            ),
        ],
    )

    assert await ret_client.async_validate_stop("centraal-station") is True


@pytest.mark.asyncio
async def test_unresolvable_stop_is_not_searched_again_on_the_next_poll(ret_client):
    """A stop with no halt page triggers one website search, not one per poll."""
    search = AsyncMock(return_value=[])
    with (
        patch.object(ret_client, "_async_fetch_halt_html", new=AsyncMock(return_value=None)),
        patch.object(ret_client, "_async_search_halt_slugs", new=search),
    ):
        assert await ret_client.async_get_departures("ghost-stop") == []
        assert await ret_client.async_get_departures("ghost-stop") == []

    assert search.call_count == 1


@freeze_time("2024-11-16 12:00:00+01:00")
async def test_halt_page_is_parsed_once_per_poll(ret_client, mock_session):
    """One poll parses the halt page a single time."""
    html = _ret_page(_ret_departure_row("Tram 8", "Nesselande", "12:10", minutes="10"))
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    with patch(
        "custom_components.ret_ns_departures.api_ret.BeautifulSoup",
        wraps=BeautifulSoup,
    ) as parser:
        departures = await ret_client.async_get_departures("beurs")

    assert len(departures) == 1
    assert parser.call_count == 1


@pytest.mark.asyncio
@freeze_time("2024-11-16 12:00:15+01:00")
async def test_departures_leaving_nu_or_zero_minutes_are_kept(ret_client, mock_session):
    """Vehicles departing 'nu' or in '0' minutes are not dropped."""
    html = _ret_page(
        _ret_departure_row("Tram 8", "Nesselande", "11:58", minutes="nu"),
        _ret_departure_row("Metro E", "Slinge", "12:00", minutes="0"),
    )
    attach_get_with_response(mock_session, mock_aiohttp_response(text=html))

    departures = await ret_client.async_get_departures(
        "beurs", max_results=5, line_filter=["8", "e"]
    )

    assert len(departures) == 2
    by_line = {dep["line"]: dep for dep in departures}
    assert by_line["8"]["delay"] == 2
    assert by_line["E"]["delay"] == 0


@pytest.mark.asyncio
async def test_oversized_ret_html_declared_length_is_rejected(ret_client, mock_session):
    """RET HTML responses declaring more than MAX_RET_HTML_BYTES fail before reading."""
    response = mock_aiohttp_response(text="<html></html>")
    response.content_length = MAX_RET_HTML_BYTES + 1
    attach_get_with_response(mock_session, response)

    with pytest.raises(ClientError):
        await ret_client.async_get_departures("beurs")


@pytest.mark.asyncio
async def test_oversized_ret_html_stream_is_rejected(ret_client, mock_session):
    """RET HTML responses without Content-Length fail once streamed bytes pass the cap."""
    response = mock_aiohttp_response()
    response.content_length = None
    response.charset = "utf-8"
    set_body(response, b"a" * (MAX_RET_HTML_BYTES + 1), chunk_size=1024 * 1024)
    attach_get_with_response(mock_session, response)

    with pytest.raises(ClientError):
        await ret_client.async_get_diversions()
