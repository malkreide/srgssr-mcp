"""Unit tests with mocked HTTP responses (fast, CI-safe).

Each tool covers three scenarios:
1. Happy path  — 200 with realistic payload, typed Pydantic response checked
2. Error path  — 4xx/5xx, tool returns ToolErrorResponse instead of raising
3. Edge case   — empty list / boundary input

Tools are called directly (the @mcp.tool decorator does not wrap them);
input is constructed via the Pydantic models from server.py.
"""

import asyncio
import json  # noqa: F401  (still used by some assertions)
import re
from unittest.mock import create_autospec

import httpx
import pytest
import respx
from mcp.server.mcpserver import Context
from pydantic import ValidationError

from srgssr_mcp._models import (
    AudioEpisodesResponse,
    AudioLivestreamsResponse,
    AudioShowsResponse,
    DailyBriefingResponse,
    ElectionsResponse,
    EpgProgramsResponse,
    ToolErrorResponse,
    VideoEpisodesResponse,
    VideoLivestreamsResponse,
    VideoShowsResponse,
    VotationResultResponse,
    VotationsResponse,
    WeatherCurrentResponse,
    WeatherForecast7dayResponse,
    WeatherForecast24hResponse,
    WeatherLocationsResponse,
)
from srgssr_mcp.server import (
    AudioEpisodesInput,
    AudioShowsInput,
    BusinessUnit,
    DailyBriefingInput,
    EpgProgramsInput,
    PolisListInput,
    PolisResultInput,
    VideoEpisodesInput,
    VideoLivestreamsInput,
    VideoShowsInput,
    WeatherForecastInput,
    WeatherSearchInput,
    mcp,
    srgssr_audio_get_episodes,
    srgssr_audio_get_livestreams,
    srgssr_audio_get_shows,
    srgssr_daily_briefing,
    srgssr_epg_get_programs,
    srgssr_polis_get_elections,
    srgssr_polis_get_votation_results,
    srgssr_polis_get_votations,
    srgssr_video_get_episodes,
    srgssr_video_get_livestreams,
    srgssr_video_get_shows,
    srgssr_weather_current,
    srgssr_weather_forecast_7day,
    srgssr_weather_forecast_24h,
    srgssr_weather_search_location,
)

WEATHER_BASE = "https://api.srgssr.ch/srf-meteo/v2"
FORECAST_POINT = f"{WEATHER_BASE}/forecastpoint/47.3769,8.5417"
VIDEO_BASE = "https://api.srgssr.ch/videometadata/v2"
AUDIO_BASE = "https://api.srgssr.ch/audiometadata/v2"
VIDEO_SHOWS = f"{VIDEO_BASE}/tv_shows/alphabetical"
AUDIO_SHOWS = f"{AUDIO_BASE}/radioshows/byChannel"
AUDIO_CHANNEL = "69e8ac16-4327-4af4-b873-fd5cd6e895a7"
EPG_BASE = "https://api.srgssr.ch/epg/v3"
POLIS_BASE = "https://api.srgssr.ch/polis-api/v2"
POLIS_CASES = f"{POLIS_BASE}/cases"
POLIS_LOCATIONS = f"{POLIS_BASE}/locations"


def _epg_station(bu: str = "srf", broadcast_type: str = "tv", channel: str = "srf-1") -> str:
    """The exact EPG station URL the code under test must build.

    Pinned rather than pattern-matched on purpose: a mock that accepts any
    path under EPG_BASE would keep passing if a call site silently kept the
    old ``/programs?bu=&channel=`` endpoint.
    """
    return f"{EPG_BASE}/{bu}/{broadcast_type}/stations/{channel}"


# ---------------------------------------------------------------------------
# Weather: search_location
# ---------------------------------------------------------------------------


@respx.mock
async def test_weather_search_location_happy_path():
    respx.get(f"{WEATHER_BASE}/geolocationNames").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 1, "name": "Zürich", "province": "ZH", "plz": 8001, "geolocation": {"id": "100001"}},
                {"id": 2, "name": "Zürich Flughafen", "province": "ZH", "plz": 8058, "geolocation": {"id": "100002"}},
            ],
        )
    )
    result = await srgssr_weather_search_location(WeatherSearchInput(query="Zürich"))
    assert isinstance(result, WeatherLocationsResponse)
    assert result.count == 2
    assert result.locations[0].id == "100001"
    assert result.locations[0].name == "Zürich"
    assert result.locations[0].postal_code == "8001"


@respx.mock
async def test_weather_search_by_postal_code_uses_the_zip_parameter():
    """v2 has no combined search term — a postal code goes to `zip`, a name to `name`."""
    route = respx.get(f"{WEATHER_BASE}/geolocationNames").mock(
        return_value=httpx.Response(200, json=[{"id": 1, "name": "Zürich", "geolocation": {"id": "100001"}}])
    )
    result = await srgssr_weather_search_location(WeatherSearchInput(query="8001"))
    assert isinstance(result, WeatherLocationsResponse)
    assert route.calls.last.request.url.params["zip"] == "8001"
    assert "name" not in route.calls.last.request.url.params


@respx.mock
async def test_weather_search_accepts_a_single_object_response():
    """The endpoint answers with a bare object for some queries and an array for others."""
    respx.get(f"{WEATHER_BASE}/geolocationNames").mock(
        return_value=httpx.Response(200, json={"id": 7, "name": "Chur", "geolocation": {"id": "100007"}})
    )
    result = await srgssr_weather_search_location(WeatherSearchInput(query="Chur"))
    assert isinstance(result, WeatherLocationsResponse)
    assert result.count == 1
    assert result.locations[0].id == "100007"


@respx.mock
async def test_weather_forecast_point_id_comes_from_the_geolocation_lookup():
    """The coordinates are not usable as an id.

    The spec describes the path parameter as '[lat],[lon]' rounded to four
    digits, which reads like they are — but /forecastpoint/47.3769,8.5417
    answers 404 against the live API. The coordinates resolve to a station
    first, and that station's id goes into the path.
    """
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    route = respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"hours": [], "days": []})
    )
    await srgssr_weather_current(WeatherForecastInput(latitude=47.376887, longitude=8.541694))
    assert route.calls.last.request.url.path.endswith("/forecastpoint/100001")


@respx.mock
async def test_weather_no_station_for_coordinates_is_an_error():
    """An empty geolocation lookup must not become an empty forecast."""
    respx.get(f"{WEATHER_BASE}/geolocations").mock(return_value=httpx.Response(200, json=[]))
    result = await srgssr_weather_current(WeatherForecastInput(latitude=47.3769, longitude=8.5417))
    assert isinstance(result, ToolErrorResponse)
    assert "keinen Standort" in result.message
    # The caller can fix this with other coordinates — it is not the configuration.
    assert result.message.startswith("Eingabefehler:"), result.message
    assert result.error_type == "InputError"


@respx.mock
async def test_weather_explicit_geolocation_id_skips_the_lookup():
    """A known id means one request instead of two."""
    lookup = respx.get(f"{WEATHER_BASE}/geolocations").mock(return_value=httpx.Response(200, json=[{"id": 1}]))
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"hours": [], "days": []})
    )
    await srgssr_weather_current(WeatherForecastInput(latitude=47.3769, longitude=8.5417, geolocation_id="100001"))
    assert not lookup.called


@respx.mock
async def test_weather_explicit_geolocation_id_wins_over_coordinates():
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    route = respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"hours": [], "days": []})
    )
    await srgssr_weather_current(WeatherForecastInput(latitude=47.3769, longitude=8.5417, geolocation_id="100001"))
    assert route.calls.last.request.url.path.endswith("/forecastpoint/100001")


@respx.mock
async def test_weather_all_three_tools_share_one_endpoint():
    """v2 has no current/24h/7day split — one payload carries hours and days."""
    payload = {
        "hours": [{"date_time": "2026-04-30T12:00", "TTT_C": 9.0, "symbol_code": 3}],
        "days": [{"date_time": "2026-04-30", "TN_C": 4, "TX_C": 12, "symbol_code": 3}],
    }
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    route = respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json=payload)
    )
    coords = {"latitude": 47.3769, "longitude": 8.5417}
    current = await srgssr_weather_current(WeatherForecastInput(**coords))
    hourly = await srgssr_weather_forecast_24h(WeatherForecastInput(**coords))
    daily = await srgssr_weather_forecast_7day(WeatherForecastInput(**coords))

    assert current.current.temperature_c == 9.0
    assert hourly.hours[0].temperature_c == 9.0
    assert daily.days[0].temperature_max_c == 12
    assert route.call_count == 3


@respx.mock
async def test_weather_search_location_handles_500():
    respx.get(f"{WEATHER_BASE}/geolocationNames").mock(return_value=httpx.Response(500, text="Internal Server Error"))
    result = await srgssr_weather_search_location(WeatherSearchInput(query="Bern"))
    assert isinstance(result, ToolErrorResponse)
    assert "500" in result.message or "Fehler" in result.message


@respx.mock
async def test_weather_search_location_empty_results():
    respx.get(f"{WEATHER_BASE}/geolocationNames").mock(return_value=httpx.Response(200, json=[]))
    result = await srgssr_weather_search_location(WeatherSearchInput(query="Atlantis"))
    assert isinstance(result, WeatherLocationsResponse)
    assert result.count == 0
    assert result.locations == []


# ---------------------------------------------------------------------------
# Weather: current
# ---------------------------------------------------------------------------


@respx.mock
async def test_weather_current_happy_path():
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "hours": [
                    {
                        "date_time": "2026-04-30T12:00:00+02:00",
                        "TTT_C": 18.5,
                        "symbol_code": 1,
                        "FF_KMH": 12,
                        "DD_DEG": 270,
                        "RRR_MM": 0.0,
                        "RELHUM_PERCENT": 65,
                    }
                ]
            },
        )
    )
    result = await srgssr_weather_current(WeatherForecastInput(latitude=47.3769, longitude=8.5417))
    assert isinstance(result, WeatherCurrentResponse)
    assert result.current.temperature_c == 18.5
    assert result.current.weather_code == 1
    assert result.current.relative_humidity_pct == 65


@respx.mock
async def test_weather_current_handles_429():
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(429, text="Too Many Requests")
    )
    result = await srgssr_weather_current(WeatherForecastInput(latitude=47.3769, longitude=8.5417))
    assert isinstance(result, ToolErrorResponse)
    assert "429" in result.message or "Rate-Limit" in result.message


@respx.mock
async def test_weather_current_returns_typed_response():
    payload = {"hours": [{"date_time": "2026-04-30T12:00", "TTT_C": 5.0}]}
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json=payload)
    )
    result = await srgssr_weather_current(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, WeatherCurrentResponse)
    assert result.current.temperature_c == 5.0
    assert result.latitude == 47.0
    assert result.longitude == 8.0


# ---------------------------------------------------------------------------
# Weather: forecast_24h
# ---------------------------------------------------------------------------


@respx.mock
async def test_weather_forecast_24h_happy_path():
    hours = [
        {
            "date_time": f"2026-04-30T{h:02d}:00",
            "TTT_C": 10 + h % 5,
            "RRR_MM": 0.0,
            "symbol_code": 1,
        }
        for h in range(24)
    ]
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"hours": hours})
    )
    result = await srgssr_weather_forecast_24h(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, WeatherForecast24hResponse)
    assert result.count == 24
    assert result.hours[0].timestamp == "2026-04-30T00:00"
    assert result.hours[-1].timestamp == "2026-04-30T23:00"


@respx.mock
async def test_weather_forecast_24h_handles_404():
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(404, text="Not Found")
    )
    result = await srgssr_weather_forecast_24h(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message or "nicht gefunden" in result.message


@respx.mock
async def test_weather_forecast_24h_empty_returns_empty_hours():
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"unexpected": "shape"})
    )
    result = await srgssr_weather_forecast_24h(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, WeatherForecast24hResponse)
    assert result.count == 0
    assert result.hours == []


# ---------------------------------------------------------------------------
# Weather: forecast_7day
# ---------------------------------------------------------------------------


@respx.mock
async def test_weather_forecast_7day_happy_path():
    days = [
        {
            "date_time": f"2026-05-{d:02d}",
            "TN_C": 5 + d,
            "TX_C": 15 + d,
            "RRR_MM": 1.0,
            "symbol_code": 2,
        }
        for d in range(1, 8)
    ]
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"days": days})
    )
    result = await srgssr_weather_forecast_7day(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, WeatherForecast7dayResponse)
    assert result.count == 7
    assert result.days[0].date == "2026-05-01"
    assert result.days[-1].date == "2026-05-07"


@respx.mock
async def test_weather_forecast_7day_handles_401():
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(401, text="Unauthorized")
    )
    result = await srgssr_weather_forecast_7day(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, ToolErrorResponse)
    assert "401" in result.message or "Credentials" in result.message


@respx.mock
async def test_weather_forecast_7day_typed_payload():
    days = [{"date_time": "2026-05-01", "TN_C": 5, "TX_C": 15}]
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"days": days})
    )
    result = await srgssr_weather_forecast_7day(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, WeatherForecast7dayResponse)
    assert result.count == 1
    assert result.days[0].date == "2026-05-01"
    assert result.days[0].temperature_min_c == 5
    assert result.days[0].temperature_max_c == 15


# ---------------------------------------------------------------------------
# Video: get_shows
# ---------------------------------------------------------------------------


@respx.mock
async def test_video_get_shows_happy_path():
    respx.get(VIDEO_SHOWS).mock(
        return_value=httpx.Response(
            200,
            json={
                "total": 2,
                "showList": [
                    {"id": "srf-tagesschau", "title": "Tagesschau", "description": "Nachrichten"},
                    {"id": "srf-meteo", "title": "Meteo", "description": "Wetter"},
                ],
            },
        )
    )
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF, character_filter="a"))
    assert isinstance(result, VideoShowsResponse)
    titles = [s.title for s in result.shows]
    ids = [s.id for s in result.shows]
    assert "Tagesschau" in titles
    assert "srf-tagesschau" in ids
    assert "Meteo" in titles


@respx.mock
async def test_video_get_shows_handles_403():
    respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(403, text="Forbidden"))
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.RTS, character_filter="a"))
    assert isinstance(result, ToolErrorResponse)
    assert "403" in result.message or "verweigert" in result.message


@respx.mock
async def test_video_get_shows_has_more_follows_the_next_cursor():
    """v2 paginates with an opaque `next` token, not offsets — has_more mirrors it."""
    respx.get(VIDEO_SHOWS).mock(
        return_value=httpx.Response(
            200,
            json={
                "next": "https://api.srgssr.ch/videometadata/v2/tv_shows/alphabetical?next=abc",
                "showList": [{"id": f"s{i}", "title": f"T{i}"} for i in range(20)],
            },
        )
    )
    result = await srgssr_video_get_shows(
        VideoShowsInput(business_unit=BusinessUnit.SRF, character_filter="a", page=1, page_size=20)
    )
    assert isinstance(result, VideoShowsResponse)
    # v2 reports no catalogue size, so total is what this call returned.
    assert result.total == 20
    assert result.count == 20
    assert result.has_more is True


@respx.mock
async def test_video_get_shows_fans_out_over_every_letter():
    """Without character_filter the tool must cover the whole alphabet.

    The v2 API has no "all shows" call — it groups by leading character. If the
    fan-out silently covered only some letters, the model would present a
    partial catalogue as complete.
    """
    seen_filters: list[str] = []

    def _handler(request):
        seen_filters.append(request.url.params["characterFilter"])
        letter = request.url.params["characterFilter"]
        return httpx.Response(200, json={"showList": [{"id": f"show-{letter}", "title": f"Show {letter}"}]})

    respx.get(VIDEO_SHOWS).mock(side_effect=_handler)
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF))
    assert isinstance(result, VideoShowsResponse)
    assert sorted(seen_filters) == sorted([*"abcdefghijklmnopqrstuvwxyz", "#"])
    assert result.count == 27


@respx.mock
async def test_video_get_shows_fan_out_deduplicates():
    respx.get(VIDEO_SHOWS).mock(
        return_value=httpx.Response(200, json={"showList": [{"id": "same", "title": "Immer dieselbe"}]})
    )
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF))
    assert isinstance(result, VideoShowsResponse)
    assert result.count == 1


@respx.mock
async def test_video_get_shows_total_outage_is_an_error_not_an_empty_list():
    """If every bucket fails, an empty catalogue would be a lie.

    This is the failure mode a fan-out invites: 27 swallowed errors look
    exactly like 27 empty letters, and the model reports "SRF has no shows".
    """
    respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(500, text="upstream down"))
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF))
    assert isinstance(result, ToolErrorResponse)
    assert "500" in result.message


@respx.mock
async def test_video_get_shows_partial_outage_still_returns_what_worked():
    def _handler(request):
        if request.url.params["characterFilter"] == "q":
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"showList": [{"id": "ok", "title": "Da"}]})

    respx.get(VIDEO_SHOWS).mock(side_effect=_handler)
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF))
    assert isinstance(result, VideoShowsResponse)
    assert result.count == 1


@respx.mock
async def test_audio_get_shows_requires_a_channel_and_fans_out():
    seen: list[str] = []

    def _handler(request):
        assert request.url.params["channelId"] == AUDIO_CHANNEL
        seen.append(request.url.params["characterFilter"])
        return httpx.Response(200, json={"showList": []})

    respx.get(AUDIO_SHOWS).mock(side_effect=_handler)
    result = await srgssr_audio_get_shows(AudioShowsInput(business_unit=BusinessUnit.SRF, channel_id=AUDIO_CHANNEL))
    assert isinstance(result, AudioShowsResponse)
    assert len(seen) == 27


def test_audio_shows_input_requires_channel_id():
    with pytest.raises(ValidationError):
        AudioShowsInput(business_unit=BusinessUnit.SRF)  # type: ignore[call-arg]


def test_character_filter_rejects_multi_character_values():
    for bad in ("ab", "A", "1", ""):
        with pytest.raises(ValidationError):
            VideoShowsInput(business_unit=BusinessUnit.SRF, character_filter=bad)


@respx.mock
async def test_video_get_shows_has_more_false_without_cursor():
    respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(200, json={"showList": [{"id": "s1", "title": "T"}]}))
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF, character_filter="a"))
    assert isinstance(result, VideoShowsResponse)
    assert result.has_more is False


# ---------------------------------------------------------------------------
# Video: get_episodes
# ---------------------------------------------------------------------------


@respx.mock
async def test_video_get_episodes_happy_path():
    respx.get(f"{VIDEO_BASE}/latest_episodes/shows/srf-tagesschau").mock(
        return_value=httpx.Response(
            200,
            json={
                "total": 1,
                "episodeList": [
                    {
                        "id": "ep-001",
                        "title": "Tagesschau vom 30.04.2026",
                        "date": "2026-04-30",
                        "duration": 1500,
                        "description": "Hauptausgabe",
                    }
                ],
            },
        )
    )
    result = await srgssr_video_get_episodes(
        VideoEpisodesInput(business_unit=BusinessUnit.SRF, show_id="srf-tagesschau")
    )
    assert isinstance(result, VideoEpisodesResponse)
    assert result.episodes[0].title == "Tagesschau vom 30.04.2026"
    assert result.episodes[0].id == "ep-001"
    assert result.episodes[0].duration_sec == 1500


@respx.mock
async def test_video_get_episodes_handles_404():
    respx.get(f"{VIDEO_BASE}/latest_episodes/shows/does-not-exist").mock(
        return_value=httpx.Response(404, text="Not Found")
    )
    result = await srgssr_video_get_episodes(
        VideoEpisodesInput(business_unit=BusinessUnit.SRF, show_id="does-not-exist")
    )
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message or "nicht gefunden" in result.message


@respx.mock
async def test_video_get_episodes_empty_list():
    respx.get(f"{VIDEO_BASE}/latest_episodes/shows/empty-show").mock(
        return_value=httpx.Response(200, json={"total": 0, "episodeList": []})
    )
    result = await srgssr_video_get_episodes(VideoEpisodesInput(business_unit=BusinessUnit.SRF, show_id="empty-show"))
    assert isinstance(result, VideoEpisodesResponse)
    assert result.show_id == "empty-show"
    assert result.count == 0
    assert result.episodes == []


# ---------------------------------------------------------------------------
# Video: get_livestreams
# ---------------------------------------------------------------------------


@respx.mock
async def test_video_get_livestreams_happy_path():
    respx.get(f"{VIDEO_BASE}/tv_channels").mock(
        return_value=httpx.Response(
            200,
            json={"channelList": [{"id": "srf1", "title": "SRF 1"}, {"id": "srf2", "title": "SRF zwei"}]},
        )
    )
    result = await srgssr_video_get_livestreams(VideoLivestreamsInput(business_unit=BusinessUnit.SRF))
    assert isinstance(result, VideoLivestreamsResponse)
    names = [c.name for c in result.channels]
    ids = [c.id for c in result.channels]
    assert "SRF 1" in names
    assert "srf1" in ids


@respx.mock
async def test_video_get_livestreams_handles_500():
    respx.get(f"{VIDEO_BASE}/tv_channels").mock(return_value=httpx.Response(500, text="Server Error"))
    result = await srgssr_video_get_livestreams(VideoLivestreamsInput(business_unit=BusinessUnit.RSI))
    assert isinstance(result, ToolErrorResponse)
    assert "500" in result.message or "Fehler" in result.message


@respx.mock
async def test_video_get_livestreams_typed_payload():
    respx.get(f"{VIDEO_BASE}/tv_channels").mock(
        return_value=httpx.Response(200, json={"channelList": [{"id": "rtr", "title": "RTR"}]})
    )
    result = await srgssr_video_get_livestreams(VideoLivestreamsInput(business_unit=BusinessUnit.RTR))
    assert isinstance(result, VideoLivestreamsResponse)
    assert result.count == 1
    assert result.channels[0].id == "rtr"
    assert result.channels[0].name == "RTR"


# ---------------------------------------------------------------------------
# Audio: get_shows
# ---------------------------------------------------------------------------


@respx.mock
async def test_audio_get_shows_happy_path():
    respx.get(AUDIO_SHOWS).mock(
        return_value=httpx.Response(
            200,
            json={
                "total": 1,
                "showList": [{"id": "echo", "title": "Echo der Zeit", "description": "Hintergrund"}],
            },
        )
    )
    result = await srgssr_audio_get_shows(
        AudioShowsInput(business_unit=BusinessUnit.SRF, channel_id=AUDIO_CHANNEL, character_filter="a")
    )
    assert isinstance(result, AudioShowsResponse)
    assert result.shows[0].title == "Echo der Zeit"
    assert result.shows[0].id == "echo"


@respx.mock
async def test_audio_get_shows_handles_401():
    respx.get(AUDIO_SHOWS).mock(return_value=httpx.Response(401, text="Unauthorized"))
    result = await srgssr_audio_get_shows(
        AudioShowsInput(business_unit=BusinessUnit.SRF, channel_id=AUDIO_CHANNEL, character_filter="a")
    )
    assert isinstance(result, ToolErrorResponse)
    assert "401" in result.message or "Credentials" in result.message


@respx.mock
async def test_audio_get_shows_alternative_keys():
    respx.get(AUDIO_SHOWS).mock(
        return_value=httpx.Response(
            200,
            json={"shows": [{"id": "x", "name": "Alt-Format-Show", "lead": "lead-text"}]},
        )
    )
    result = await srgssr_audio_get_shows(
        AudioShowsInput(business_unit=BusinessUnit.SRF, channel_id=AUDIO_CHANNEL, character_filter="a")
    )
    assert isinstance(result, AudioShowsResponse)
    titles = [s.title for s in result.shows]
    assert "Alt-Format-Show" in titles


# ---------------------------------------------------------------------------
# Audio: get_episodes
# ---------------------------------------------------------------------------


@respx.mock
async def test_audio_get_episodes_happy_path():
    respx.get(f"{AUDIO_BASE}/episodeComposition/shows/echo").mock(
        return_value=httpx.Response(
            200,
            json={"episodeList": [{"id": "e1", "title": "Folge 1", "date": "2026-04-30", "duration": 1800}]},
        )
    )
    result = await srgssr_audio_get_episodes(AudioEpisodesInput(business_unit=BusinessUnit.SRF, show_id="echo"))
    assert isinstance(result, AudioEpisodesResponse)
    assert result.episodes[0].title == "Folge 1"
    assert result.episodes[0].id == "e1"
    assert result.episodes[0].duration_sec == 1800


@respx.mock
async def test_audio_get_episodes_handles_429():
    respx.get(f"{AUDIO_BASE}/episodeComposition/shows/foo").mock(return_value=httpx.Response(429, text="Slow down"))
    result = await srgssr_audio_get_episodes(AudioEpisodesInput(business_unit=BusinessUnit.RTS, show_id="foo"))
    assert isinstance(result, ToolErrorResponse)
    assert "429" in result.message or "Rate-Limit" in result.message


@respx.mock
async def test_audio_get_episodes_typed_payload():
    respx.get(f"{AUDIO_BASE}/episodeComposition/shows/foo").mock(
        return_value=httpx.Response(
            200,
            json={"episodeList": [{"id": "x", "title": "T", "duration": 60}]},
        )
    )
    result = await srgssr_audio_get_episodes(AudioEpisodesInput(business_unit=BusinessUnit.RTS, show_id="foo"))
    assert isinstance(result, AudioEpisodesResponse)
    assert result.count == 1
    assert result.episodes[0].id == "x"
    assert result.episodes[0].duration_sec == 60


# ---------------------------------------------------------------------------
# Audio: get_livestreams
# ---------------------------------------------------------------------------


@respx.mock
async def test_audio_get_livestreams_happy_path():
    respx.get(f"{AUDIO_BASE}/radio/channels").mock(
        return_value=httpx.Response(
            200,
            json={"channelList": [{"id": "srf3", "title": "Radio SRF 3"}]},
        )
    )
    result = await srgssr_audio_get_livestreams(VideoLivestreamsInput(business_unit=BusinessUnit.SRF))
    assert isinstance(result, AudioLivestreamsResponse)
    assert result.channels[0].name == "Radio SRF 3"
    assert result.channels[0].id == "srf3"


@respx.mock
async def test_audio_get_livestreams_handles_500():
    respx.get(f"{AUDIO_BASE}/radio/channels").mock(return_value=httpx.Response(500, text="Boom"))
    result = await srgssr_audio_get_livestreams(VideoLivestreamsInput(business_unit=BusinessUnit.SWI))
    assert isinstance(result, ToolErrorResponse)
    assert "500" in result.message or "Fehler" in result.message


@respx.mock
async def test_audio_get_livestreams_empty():
    respx.get(f"{AUDIO_BASE}/radio/channels").mock(return_value=httpx.Response(200, json={"channelList": []}))
    result = await srgssr_audio_get_livestreams(VideoLivestreamsInput(business_unit=BusinessUnit.SWI))
    assert isinstance(result, AudioLivestreamsResponse)
    assert result.business_unit == "swi"
    assert result.count == 0
    assert result.channels == []


# ---------------------------------------------------------------------------
# EPG: get_programs
# ---------------------------------------------------------------------------


@respx.mock
async def test_epg_get_programs_happy_path():
    respx.get(_epg_station()).mock(
        return_value=httpx.Response(
            200,
            json={
                "programList": [
                    {
                        "startTime": "20:00",
                        "title": "Tagesschau",
                        "subtitle": "Hauptausgabe",
                        "description": "Nachrichten",
                    },
                    {"startTime": "20:15", "title": "Meteo"},
                ]
            },
        )
    )
    result = await srgssr_epg_get_programs(
        EpgProgramsInput(business_unit=BusinessUnit.SRF, channel_id="srf-1", date="2026-04-30")
    )
    assert isinstance(result, EpgProgramsResponse)
    titles = [p.title for p in result.programs]
    assert "Tagesschau" in titles
    assert "Meteo" in titles
    assert result.programs[0].start_time == "20:00"


@respx.mock
async def test_epg_get_programs_parses_station_payload_shape():
    """The station endpoint answers with ``programs`` and nested ``dateTimes``.

    The ``programList`` fixtures above only exercise the legacy fallbacks, so
    without this test the parsing of the shape actually served in production
    would be uncovered.
    """
    route = respx.get(_epg_station()).mock(
        return_value=httpx.Response(
            200,
            json={
                "programs": [
                    {
                        "title": "Tagesschau",
                        "dateTimes": {"startTime": "2026-04-30T19:30:00+02:00"},
                        "shortDescription": "Hauptausgabe",
                        "longDescription": "Die Hauptausgabe der Nachrichten.",
                    }
                ]
            },
        )
    )
    result = await srgssr_epg_get_programs(
        EpgProgramsInput(business_unit=BusinessUnit.SRF, channel_id="srf-1", date="2026-04-30")
    )
    assert isinstance(result, EpgProgramsResponse)
    assert route.called
    assert route.calls.last.request.url.params["date"] == "2026-04-30"
    program = result.programs[0]
    assert program.title == "Tagesschau"
    assert program.start_time == "2026-04-30T19:30:00+02:00"
    assert program.subtitle == "Hauptausgabe"
    assert program.description == "Die Hauptausgabe der Nachrichten."


@respx.mock
async def test_epg_get_programs_radio_uses_radio_path_segment():
    """broadcast_type is a path segment, not a query parameter."""
    route = respx.get(_epg_station(broadcast_type="radio", channel="srf-3")).mock(
        return_value=httpx.Response(200, json={"programs": []})
    )
    result = await srgssr_epg_get_programs(
        EpgProgramsInput(
            business_unit=BusinessUnit.SRF,
            broadcast_type="radio",
            channel_id="srf-3",
            date="2026-04-30",
        )
    )
    assert isinstance(result, EpgProgramsResponse)
    assert result.count == 0
    assert route.called


@respx.mock
async def test_epg_resource_uses_the_station_endpoint():
    """Regression guard for the resource drifting off the tool's endpoint."""
    route = respx.get(_epg_station()).mock(return_value=httpx.Response(200, json={"programs": []}))
    list(await mcp.read_resource("epg://srf/srf-1/2026-04-30"))
    assert route.called
    assert route.calls.last.request.url.params["date"] == "2026-04-30"


def test_epg_station_registry_matches_what_the_api_reported():
    """Pinned to the values the gateway itself enumerated on 2026-07-31.

    An unsupported station comes back as 400.01.004/005/006 listing the valid
    inputs; that is where these came from. Pinning them means a silent edit
    (or a well-meant "correction" to srf1-style ids) fails here rather than in
    production.
    """
    from srgssr_mcp.tools.epg import EPG_STATIONS

    assert EPG_STATIONS[("srf", "tv")] == ("srf-1", "srf-2", "srf-info")
    assert EPG_STATIONS[("rts", "tv")] == ("rts-1", "rts-2", "rts-info")
    assert EPG_STATIONS[("rsi", "tv")] == ("la-1", "la-2")
    assert EPG_STATIONS[("rsi", "radio")] == ("rete-uno", "rete-due", "rete-tre")
    # RTS radio is the odd one out: upper case with an underscore.
    assert EPG_STATIONS[("rts", "radio")] == (
        "LA1ERE",
        "ESPACE2",
        "COULEUR3",
        "OPTION_MUSIQUE",
    )
    assert "srf-musikwelle" in EPG_STATIONS[("srf", "radio")]


@respx.mock
async def test_epg_bad_station_hint_names_the_valid_ids():
    """The API answers a wrong station with 400, not 404 — the hint must still
    reach the caller, and it must name the ids that work."""
    respx.get(_epg_station(channel="srf1")).mock(
        return_value=httpx.Response(
            400,
            json={
                "code": "400.01.004",
                "message": "srf1 is not a supported SRF tv station",
            },
        )
    )
    result = await srgssr_epg_get_programs(
        EpgProgramsInput(business_unit=BusinessUnit.SRF, channel_id="srf1", date="2026-04-30")
    )
    assert isinstance(result, ToolErrorResponse)
    assert "srf-1" in result.message
    assert "srf-info" in result.message
    assert "Bindestrich" in result.message


@respx.mock
async def test_epg_radio_hint_lists_radio_stations_not_tv():
    respx.get(_epg_station(bu="rsi", broadcast_type="radio", channel="bogus")).mock(
        return_value=httpx.Response(400, json={"code": "400.01.005"})
    )
    result = await srgssr_epg_get_programs(
        EpgProgramsInput(
            business_unit=BusinessUnit.RSI,
            broadcast_type="radio",
            channel_id="bogus",
            date="2026-04-30",
        )
    )
    assert isinstance(result, ToolErrorResponse)
    assert "rete-uno" in result.message
    assert "la-1" not in result.message  # that is the TV list


@respx.mock
async def test_dead_basepath_is_diagnosed_instead_of_swallowed():
    """A 302 to the developer portal must name the URL as the problem.

    Regression guard for how four basepaths (/video/v3, /audio/v3,
    /forecasts/v2.0/weather, /polis/v1) survived a release. The gateway
    answers an unregistered path with 302 rather than 404; raise_for_status()
    does raise on that, but it landed in the generic branch of _handle_error
    and produced "API-Fehler 302:" plus the redirect's empty body — a status
    code and nothing else.
    """
    respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(302, headers={"location": "https://developer.srgssr.ch/"}))
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF, character_filter="a"))
    assert isinstance(result, ToolErrorResponse)
    assert "Konfigurationsfehler" in result.message
    assert "302" in result.message
    assert "tv_shows/alphabetical" in result.message
    assert "Unerwarteter Fehler" not in result.message


@respx.mock
async def test_redirect_guard_leaves_success_and_client_errors_alone():
    respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(200, json={"showList": [{"id": "s", "title": "T"}]}))
    ok = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF, character_filter="a"))
    assert isinstance(ok, VideoShowsResponse)

    respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(404, text="nope"))
    missing = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF, character_filter="a"))
    assert isinstance(missing, ToolErrorResponse)
    # Still the plain 404 path, not the redirect diagnosis.
    assert "404" in missing.message
    assert "Gateway nicht registriert" not in missing.message


def test_raise_for_redirect_covers_the_whole_3xx_range():
    from srgssr_mcp._http import _raise_for_redirect

    request = httpx.Request("GET", "https://api.srgssr.ch/gone/v1/x")
    for status in (301, 302, 303, 307, 308):
        with _pytest.raises(ValueError, match=str(status)):
            _raise_for_redirect(httpx.Response(status, request=request, headers={"location": "/elsewhere"}))
    # 2xx and 4xx pass through untouched; raise_for_status handles the latter.
    for status in (200, 204, 404, 500):
        _raise_for_redirect(httpx.Response(status, request=request))


def test_handle_error_attaches_hint_on_400_as_well_as_404():
    req = httpx.Request("GET", "https://api.srgssr.ch/epg/v3/srf/tv/stations/x")
    for status in (400, 404):
        err = httpx.HTTPStatusError("boom", request=req, response=httpx.Response(status, text="nope", request=req))
        msg = _server._handle_error(err, not_found_hint="nimm srf-1")
        assert "nimm srf-1" in msg, f"hint missing on {status}"


def test_handle_error_leaves_other_statuses_alone():
    req = httpx.Request("GET", "https://api.srgssr.ch/epg/v3/x")
    err = httpx.HTTPStatusError("boom", request=req, response=httpx.Response(500, text="nope", request=req))
    msg = _server._handle_error(err, not_found_hint="nimm srf-1")
    assert "nimm srf-1" not in msg


# Wortlaut aus dem nächtlichen Live-Lauf vom 13.10.2026 (Run 38391355382): so
# antwortete das Gateway ab dem 9.10. auf jede Polis-Anfrage.
_GATEWAY_503_BODY = (
    '{"fault":{"faultstring":"The Service is temporarily unavailable",'
    '"detail":{"errorcode":"messaging.adaptors.http.flow.ServiceUnavailable"}}}'
)


@pytest.mark.parametrize("status", [502, 503, 504])
def test_handle_error_names_an_unreachable_upstream_instead_of_echoing_its_body(status):
    req = httpx.Request("GET", "https://api.srgssr.ch/polis-api/v2/cases")
    err = httpx.HTTPStatusError(
        "boom", request=req, response=httpx.Response(status, text=_GATEWAY_503_BODY, request=req)
    )
    msg = _server._handle_error(err)
    assert msg.startswith(f"Fehler {status}:"), msg
    assert "nicht erreichbar" in msg
    assert "andere Parameter" in msg, "the point of the message: retrying with other input will not help"
    assert "fault" not in msg and "errorcode" not in msg, "gateway body leaked into the model-facing message"


def test_handle_error_keeps_a_500_generic():
    """A 500 is the service answering — the request may be its cause, so no outage claim."""
    req = httpx.Request("GET", "https://api.srgssr.ch/polis-api/v2/cases")
    err = httpx.HTTPStatusError("boom", request=req, response=httpx.Response(500, text="nope", request=req))
    msg = _server._handle_error(err)
    assert msg == "API-Fehler 500: nope"


@respx.mock
async def test_polis_gateway_503_reaches_the_caller_as_unreachable(caplog):
    """End to end through the tool, with the body the gateway really sent."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()  # a cached case list from an earlier test would skip the 503
    respx.get(f"{POLIS_BASE}/cases").mock(return_value=httpx.Response(503, text=_GATEWAY_503_BODY))
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert result.message.startswith("Fehler 503:"), result.message
    assert "ServiceUnavailable" not in result.message
    # The errorcode is what a report to SRG SSR needs — it moves to the log, not away.
    assert "messaging.adaptors.http.flow.ServiceUnavailable" in caplog.text


# Am 29.11.2026 antwortete `polis-api/v2/cases` mit HTTP 200 und einem Rumpf,
# der kein JSON war («Expecting value: line 1 column 1 (char 0)»). Alle drei
# Polis-Werkzeuge meldeten daraufhin «Konfigurationsfehler» samt Parsertext.


def test_handle_error_names_a_non_json_reply_instead_of_a_config_fault():
    msg = _server._handle_error(_http_mod.NonJsonResponseError(200))
    assert msg.startswith("Fehler: SRG SSR hat mit HTTP 200 geantwortet"), msg
    assert "kein JSON" in msg
    assert "anderen Parametern" in msg, "the point for the model: retrying with other input will not help"
    assert "Konfigurationsfehler" not in msg


def test_a_non_json_reply_is_not_a_value_error():
    """The ValueError branch is for configuration faults; a parser error must not fall into it."""
    assert not issubclass(_http_mod.NonJsonResponseError, ValueError)


@respx.mock
@pytest.mark.parametrize(
    ("body", "content_type"),
    [("", None), ("<html><body>Wartungsarbeiten</body></html>", "text/html")],
    ids=["empty", "html"],
)
async def test_polis_non_json_reply_reaches_the_caller_as_such(caplog, body, content_type):
    """End to end, in the 29.11. shape: HTTP 200, a body that is not JSON."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()  # a cached case list from an earlier test would skip the request
    headers = {"content-type": content_type} if content_type else {}
    respx.get(POLIS_CASES).mock(return_value=httpx.Response(200, text=body, headers=headers))
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "NonJsonResponseError"
    assert result.message.startswith("Fehler: SRG SSR hat mit HTTP 200 geantwortet"), result.message
    assert "Konfigurationsfehler" not in result.message
    assert "Expecting value" not in result.message, "parser text leaked into the model-facing message"
    # The body is what tells a maintenance page from an empty reply — it goes to the log.
    assert "upstream_non_json" in caplog.text
    if body:
        assert "Wartungsarbeiten" in caplog.text


@respx.mock
async def test_the_non_json_message_carries_the_real_status():
    """A 204 with no body is no JSON either — and the message must not say 200."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_CASES).mock(return_value=httpx.Response(204))
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert "HTTP 204" in result.message, result.message


@respx.mock
async def test_a_non_json_token_reply_is_named_but_its_body_never_logged(monkeypatch, caplog):
    """The token endpoint's body is where a working token lives — even when it is not JSON."""
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "k")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "s")
    _server.get_settings.cache_clear()
    _server._token_cache["access_token"] = None
    _server._token_cache["expires_at"] = 0.0
    respx.post(_server.TOKEN_URL).mock(
        return_value=httpx.Response(200, text="access_token=TOPSECRET123&expires_in=3600")
    )
    try:
        with pytest.raises(_http_mod.NonJsonResponseError):
            await _server._get_access_token()
    finally:
        _server.get_settings.cache_clear()
    assert "upstream_non_json" in caplog.text
    assert "TOPSECRET123" not in caplog.text, "token endpoint body reached the log"


@respx.mock
async def test_epg_get_programs_handles_404():
    respx.get(_epg_station()).mock(return_value=httpx.Response(404, text="Not Found"))
    result = await srgssr_epg_get_programs(
        EpgProgramsInput(business_unit=BusinessUnit.SRF, channel_id="srf-1", date="2026-04-30")
    )
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message or "nicht gefunden" in result.message


def test_epg_invalid_date_format_rejected_by_pydantic():
    with pytest.raises(ValidationError):
        EpgProgramsInput(business_unit=BusinessUnit.SRF, channel_id="srf-1", date="30-04-2026")


# ---------------------------------------------------------------------------
# Polis: get_votations
# ---------------------------------------------------------------------------


@respx.mock
async def test_polis_get_votations_happy_path():
    respx.get(f"{POLIS_BASE}/votations").mock(
        return_value=httpx.Response(
            200,
            json={
                "Items": [
                    {"id": "v1", "Title": "Bildungsinitiative", "EventDate": "2024-09-22"},
                    {"id": "v2", "Title": "Klimaschutz-Referendum", "EventDate": "2024-11-24"},
                ],
                "language": "de",
            },
        )
    )
    result = await srgssr_polis_get_votations(PolisListInput())
    assert isinstance(result, VotationsResponse)
    titles = [v.title for v in result.votations]
    ids = [v.id for v in result.votations]
    assert "Bildungsinitiative" in titles
    assert "v1" in ids


@respx.mock
async def test_polis_get_votations_handles_500():
    respx.get(f"{POLIS_BASE}/votations").mock(return_value=httpx.Response(500, text="Server down"))
    result = await srgssr_polis_get_votations(PolisListInput())
    assert isinstance(result, ToolErrorResponse)
    assert "500" in result.message or "Fehler" in result.message


@respx.mock
async def test_polis_canton_is_resolved_to_a_location_id():
    """v2 has no canton filter — the abbreviation becomes a locationid.

    Passing `canton=ZH` straight through, as the code used to, meant the API
    ignored it and returned every canton while the response still claimed to
    be filtered.
    """
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    locations = respx.get(POLIS_LOCATIONS).mock(
        return_value=httpx.Response(
            200,
            json={
                "Location": [
                    {"id": 1, "LocationName": "Bern"},
                    {"id": 26, "LocationName": "Zürich"},
                ]
            },
        )
    )
    route = respx.get(f"{POLIS_BASE}/votations").mock(return_value=httpx.Response(200, json={"Items": []}))
    await srgssr_polis_get_votations(PolisListInput(canton="zh"))
    assert locations.called
    assert route.calls.last.request.url.params["locationid"] == "26"
    assert "canton" not in route.calls.last.request.url.params
    _clear_reference_cache()


@respx.mock
async def test_polis_unknown_canton_is_an_error_not_an_unfiltered_list():
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_LOCATIONS).mock(
        return_value=httpx.Response(200, json={"Location": [{"id": 1, "LocationName": "Bern"}]})
    )
    result = await srgssr_polis_get_votations(PolisListInput(canton="XX"))
    assert isinstance(result, ToolErrorResponse)
    assert "XX" in result.message
    # It said "Konfigurationsfehler: Kanton 'XX' nicht gefunden" — a typo
    # reported as if the credentials were wrong.
    assert result.message.startswith("Eingabefehler:"), result.message
    assert result.error_type == "InputError"
    _clear_reference_cache()


def test_polis_year_extraction_handles_both_date_formats():
    """The payload is .NET-XML-derived, so dates come in two shapes.

    An epoch-milliseconds value is the trap: taking the first four digits of
    /Date(1601164800000)/ yields 1601, which passes as a year, falls outside
    every sane filter, and turns a full result set into an empty period
    without any error. The plausibility check is what makes that loud.
    """
    from srgssr_mcp.tools.polis import _year_of

    assert _year_of({"EventDate": "2020-09-27T00:00:00"}) == 2020
    assert _year_of({"EventDate": "/Date(1601164800000)/"}) == 2020
    assert _year_of({"EventDate": "/Date(1601164800000+0200)/"}) == 2020
    assert _year_of({"EventDate": "27.09.2020"}) == 2020
    assert _year_of({"EventDate": "1900-01-01"}) == 1900
    # Unreadable rather than silently wrong.
    assert _year_of({"EventDate": None}) is None
    assert _year_of({}) is None
    assert _year_of({"EventDate": "kein Datum"}) is None


@respx.mock
async def test_polis_implausible_year_counts_as_unparseable():
    """A year outside 1800–2100 is a misread, and must not filter silently."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_CASES).mock(
        return_value=httpx.Response(200, json={"Case": [{"id": 1, "EventDate": "0001-01-01T00:00:00"}]})
    )
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert "nicht auswerten" in result.message
    assert result.message.startswith("Datenfehler:"), result.message
    _clear_reference_cache()


@respx.mock
async def test_polis_unparseable_case_dates_are_an_error():
    """570 cases and not one readable date is a bug, not an empty period.

    Returning [] there would have the model report "no votations between 2020
    and 2024" when the truth is that the date field changed shape.
    """
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_CASES).mock(
        return_value=httpx.Response(200, json={"Case": [{"id": 1, "EventDate": None}, {"id": 2}]})
    )
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert "nicht auswerten" in result.message
    assert result.message.startswith("Datenfehler:"), result.message
    _clear_reference_cache()


@respx.mock
async def test_polis_empty_period_is_not_an_error():
    """Dates that parse but fall outside the range are a legitimate empty."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_CASES).mock(return_value=httpx.Response(200, json={"Case": [{"id": 1, "EventDate": "1999-03-07"}]}))
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, VotationsResponse)
    assert result.count == 0
    _clear_reference_cache()


@respx.mock
async def test_polis_year_range_is_resolved_via_cases():
    """v2 has no year filter — a range becomes one request per voting day."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_CASES).mock(
        return_value=httpx.Response(
            200,
            json={
                "Case": [
                    {"id": 100, "EventDate": "2024-09-22", "Title": "September"},
                    {"id": 101, "EventDate": "2019-05-19", "Title": "Mai"},
                ]
            },
        )
    )
    route = respx.get(f"{POLIS_BASE}/votations").mock(
        return_value=httpx.Response(200, json={"Items": [{"id": "v1", "Title": "T", "EventDate": "2024-09-22"}]})
    )
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2024, year_to=2024))
    assert isinstance(result, VotationsResponse)
    # Only the 2024 voting day is fetched; 2019 is outside the range.
    assert route.call_count == 1
    assert route.calls.last.request.url.params["caseid"] == "100"
    _clear_reference_cache()


# ---------------------------------------------------------------------------
# Polis: get_votation_results
# ---------------------------------------------------------------------------


@respx.mock
async def test_polis_get_votation_results_happy_path():
    respx.get(f"{POLIS_BASE}/votations/v1").mock(
        return_value=httpx.Response(
            200,
            json={
                "Title": "Bildungsinitiative",
                "EventDate": "2024-09-22",
                "result": {
                    "yesPercentage": 52.3,
                    "noPercentage": 47.7,
                    "accepted": True,
                    "turnout": 45.1,
                },
                "cantonalResults": [
                    {"canton": "ZH", "yesPercentage": 55.0, "accepted": True},
                    {"canton": "BE", "yesPercentage": 48.0, "accepted": False},
                ],
            },
        )
    )
    result = await srgssr_polis_get_votation_results(PolisResultInput(votation_id="v1"))
    assert isinstance(result, VotationResultResponse)
    assert result.title == "Bildungsinitiative"
    assert result.votation_id == "v1"
    # raw upstream payload is preserved under .result
    assert result.result["result"]["yesPercentage"] == 52.3
    assert result.result["result"]["accepted"] is True
    cantonal = result.result["cantonalResults"]
    cantons = [c["canton"] for c in cantonal]
    assert "ZH" in cantons


@respx.mock
async def test_polis_get_votation_results_handles_404():
    respx.get(f"{POLIS_BASE}/votations/missing").mock(return_value=httpx.Response(404, text="Not Found"))
    result = await srgssr_polis_get_votation_results(PolisResultInput(votation_id="missing"))
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message or "nicht gefunden" in result.message


@respx.mock
async def test_polis_get_votation_results_pending_outcome():
    respx.get(f"{POLIS_BASE}/votations/v2").mock(
        return_value=httpx.Response(
            200,
            json={"Title": "Pending", "EventDate": "2026-05-01", "result": {}},
        )
    )
    result = await srgssr_polis_get_votation_results(PolisResultInput(votation_id="v2"))
    assert isinstance(result, VotationResultResponse)
    assert result.title == "Pending"
    # Pending = result dict empty / no accepted flag
    assert result.result["result"] == {}


# ---------------------------------------------------------------------------
# Polis: get_elections
# ---------------------------------------------------------------------------


@respx.mock
async def test_polis_get_elections_happy_path():
    respx.get(f"{POLIS_BASE}/elections").mock(
        return_value=httpx.Response(
            200,
            json={
                "Case": {"id": "c1", "Title": "Nationalratswahlen 2023", "EventDate": "2023-10-22"},
                "Elections": {"Election": [{"id": "e1", "Official": {}}]},
                "language": "de",
            },
        )
    )
    result = await srgssr_polis_get_elections(PolisListInput())
    assert isinstance(result, ElectionsResponse)
    assert result.elections[0].title == "Nationalratswahlen 2023"
    assert result.elections[0].id == "e1"


@respx.mock
async def test_polis_get_elections_handles_403():
    respx.get(f"{POLIS_BASE}/elections").mock(return_value=httpx.Response(403, text="Forbidden"))
    result = await srgssr_polis_get_elections(PolisListInput())
    assert isinstance(result, ToolErrorResponse)
    assert "403" in result.message or "verweigert" in result.message


@respx.mock
async def test_polis_get_elections_empty_typed_payload():
    respx.get(f"{POLIS_BASE}/elections").mock(
        return_value=httpx.Response(
            200,
            json={"Elections": {"Election": []}},
        )
    )
    result = await srgssr_polis_get_elections(PolisListInput())
    assert isinstance(result, ElectionsResponse)
    assert result.total == 0
    assert result.count == 0
    assert result.elections == []


# ---------------------------------------------------------------------------
# ARCH-002: Tool description quality (length + structured tags)
# ---------------------------------------------------------------------------


async def test_tool_descriptions_meet_length_requirement():
    """Median tool-description length must be ≥100 chars (ARCH-002)."""
    tools = await mcp.list_tools()
    lengths = sorted(len(t.description or "") for t in tools)
    median = lengths[len(lengths) // 2]
    assert median >= 100, f"Median description length {median} < 100"


async def test_tool_descriptions_have_use_case_tag_coverage():
    """At least 80% of tools must carry a <use_case> tag (ARCH-002)."""
    tools = await mcp.list_tools()
    with_use_case = sum(1 for t in tools if "<use_case>" in (t.description or ""))
    coverage = with_use_case / len(tools)
    assert coverage >= 0.8, f"<use_case> coverage {coverage:.0%} < 80% ({with_use_case}/{len(tools)} tools)"


async def test_tool_descriptions_carry_structured_tags():
    """Every tool description must include use_case, important_notes and example tags."""
    tools = await mcp.list_tools()
    missing: list[str] = []
    for t in tools:
        desc = t.description or ""
        for tag in ("<use_case>", "<important_notes>", "<example>"):
            if tag not in desc:
                missing.append(f"{t.name} missing {tag}")
    assert not missing, "Structured tags missing:\n" + "\n".join(missing)


# ---------------------------------------------------------------------------
# ARCH-003: Fuzzy search and suggestion engines for empty results
# ---------------------------------------------------------------------------


@respx.mock
async def test_weather_search_location_fuzzy_retry_with_ascii_fold():
    """Ascii-folded variant ('Zurich') hits when original ('Zürich') misses.

    SDK-002 typed model: the matched variant + tried list now live as
    structured fields on WeatherLocationsResponse.
    """
    route = respx.get(f"{WEATHER_BASE}/geolocationNames").mock(
        side_effect=[
            httpx.Response(200, json=[]),
            httpx.Response(
                200,
                json=[{"id": 1, "name": "Zürich", "province": "ZH", "plz": 8001, "geolocation": {"id": "100001"}}],
            ),
        ]
    )
    result = await srgssr_weather_search_location(WeatherSearchInput(query="Zürich"))
    assert isinstance(result, WeatherLocationsResponse)
    assert result.locations[0].name == "Zürich"
    assert result.locations[0].id == "100001"
    # The variant which produced the hit is annotated in the response model
    assert len(result.tried) >= 2
    # matched_variant is one of the tried variants and not the empty one
    assert result.matched_variant in result.tried
    assert route.call_count >= 2


@respx.mock
async def test_weather_search_location_empty_includes_tried_variants():
    """All variants empty → response carries empty list and full tried trace."""
    respx.get(f"{WEATHER_BASE}/geolocationNames").mock(return_value=httpx.Response(200, json=[]))
    result = await srgssr_weather_search_location(WeatherSearchInput(query="Atlantis"))
    assert isinstance(result, WeatherLocationsResponse)
    assert result.count == 0
    assert result.locations == []
    # the suggestion engine surface is replaced by the tried-variants list
    assert len(result.tried) >= 1
    assert result.query == "Atlantis"


@respx.mock
async def test_video_get_episodes_404_returns_typed_error():
    """404 on show_id surfaces the localised 404 message in the typed error.

    The video-episodes tool currently does not pass a not_found_hint into
    _build_error_response — only EPG and Polis-results do. The recovery hint
    therefore lives on those tools' error messages, not here.
    """
    respx.get(f"{VIDEO_BASE}/latest_episodes/shows/typo-id").mock(return_value=httpx.Response(404, text="Not Found"))
    result = await srgssr_video_get_episodes(VideoEpisodesInput(business_unit=BusinessUnit.SRF, show_id="typo-id"))
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message
    assert "nicht gefunden" in result.message
    assert result.error_type == "HTTPStatusError"


@respx.mock
async def test_video_get_episodes_empty_list_returns_typed_response():
    """Empty episode list → typed response with count=0 (no suggestion engine)."""
    respx.get(f"{VIDEO_BASE}/latest_episodes/shows/empty-show").mock(
        return_value=httpx.Response(200, json={"total": 0, "episodeList": []})
    )
    result = await srgssr_video_get_episodes(VideoEpisodesInput(business_unit=BusinessUnit.SRF, show_id="empty-show"))
    assert isinstance(result, VideoEpisodesResponse)
    assert result.count == 0
    assert result.show_id == "empty-show"


@respx.mock
async def test_audio_get_episodes_404_includes_recovery_hint():
    respx.get(f"{AUDIO_BASE}/episodeComposition/shows/missing").mock(return_value=httpx.Response(404, text="Not Found"))
    result = await srgssr_audio_get_episodes(AudioEpisodesInput(business_unit=BusinessUnit.RTS, show_id="missing"))
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message
    # audio episodes tool currently does not append a tool-name hint to its
    # 404 message; check the user-facing 404 wording instead.
    assert "nicht gefunden" in result.message


@respx.mock
async def test_polis_get_votation_results_404_includes_recovery_hint():
    """404 on votation_id should suggest srgssr_polis_get_votations."""
    respx.get(f"{POLIS_BASE}/votations/missing").mock(return_value=httpx.Response(404, text="Not Found"))
    result = await srgssr_polis_get_votation_results(PolisResultInput(votation_id="missing"))
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message
    assert "srgssr_polis_get_votations" in result.message


@respx.mock
async def test_polis_get_votations_empty_returns_typed_response():
    """Empty result still produces a structured VotationsResponse (no suggestion text)."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_LOCATIONS).mock(
        return_value=httpx.Response(
            200,
            json={
                "Location": [
                    {"id": 18, "LocationName": "Graubünden"},
                    {"id": 9, "LocationName": "Zug"},
                ]
            },
        )
    )
    respx.get(POLIS_CASES).mock(
        return_value=httpx.Response(200, json={"Case": [{"id": 100, "EventDate": "2020-09-27"}]})
    )
    respx.get(f"{POLIS_BASE}/votations").mock(return_value=httpx.Response(200, json={"Items": []}))
    result = await srgssr_polis_get_votations(PolisListInput(canton="GR", year_from=2020, year_to=2021))
    assert isinstance(result, VotationsResponse)
    assert result.count == 0
    assert result.canton == "GR"
    assert result.year_from == 2020
    assert result.year_to == 2021
    _clear_reference_cache()


@respx.mock
async def test_polis_get_elections_empty_returns_typed_response():
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    respx.get(POLIS_LOCATIONS).mock(
        return_value=httpx.Response(
            200,
            json={
                "Location": [
                    {"id": 18, "LocationName": "Graubünden"},
                    {"id": 9, "LocationName": "Zug"},
                ]
            },
        )
    )
    respx.get(POLIS_CASES).mock(
        return_value=httpx.Response(200, json={"Case": [{"id": 100, "EventDate": "2020-09-27"}]})
    )
    respx.get(f"{POLIS_BASE}/elections").mock(return_value=httpx.Response(200, json={"Elections": {"Election": []}}))
    result = await srgssr_polis_get_elections(PolisListInput(canton="ZG", year_from=2024))
    assert isinstance(result, ElectionsResponse)
    assert result.count == 0
    assert result.canton == "ZG"
    _clear_reference_cache()


@respx.mock
async def test_epg_get_programs_404_includes_recovery_hint():
    respx.get(_epg_station(channel="bogus")).mock(return_value=httpx.Response(404, text="Not Found"))
    result = await srgssr_epg_get_programs(
        EpgProgramsInput(business_unit=BusinessUnit.SRF, channel_id="bogus", date="2026-04-30")
    )
    assert isinstance(result, ToolErrorResponse)
    assert "404" in result.message
    # The hint names the ids that work instead of pointing at the livestream
    # tools, whose ids come from a different API and need not match.
    assert "srf-1" in result.message


@respx.mock
async def test_video_get_shows_empty_returns_typed_response():
    respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(200, json={"total": 0, "showList": []}))
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SWI, character_filter="a"))
    assert isinstance(result, VideoShowsResponse)
    assert result.count == 0
    assert result.business_unit == "swi"


# ---------------------------------------------------------------------------
# ARCH-007: Capability aggregation (parallel weather + EPG fan-out)
# ---------------------------------------------------------------------------


def _briefing_input(**overrides) -> DailyBriefingInput:
    defaults = dict(
        business_unit=BusinessUnit.SRF,
        channel_id="srf-1",
        date="2026-04-30",
        latitude=47.3769,
        longitude=8.5417,
    )
    defaults.update(overrides)
    return DailyBriefingInput(**defaults)


@respx.mock
async def test_daily_briefing_combines_weather_and_epg():
    """Both upstream calls succeed → markdown briefing carries both sections."""
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    weather_route = respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "hours": [
                    {
                        "date_time": "2026-04-30T18:00",
                        "TTT_C": 14.0,
                        "RRR_MM": 0.0,
                        "symbol_code": 1,
                    }
                ]
            },
        )
    )
    epg_route = respx.get(_epg_station()).mock(
        return_value=httpx.Response(
            200,
            json={
                "programList": [
                    {
                        "startTime": "19:30",
                        "title": "Tagesschau",
                        "description": "Die Hauptausgabe der Nachrichten.",
                    }
                ]
            },
        )
    )

    result = await srgssr_daily_briefing(_briefing_input())

    assert isinstance(result, DailyBriefingResponse)
    assert result.business_unit == "srf"
    assert result.channel_id == "srf-1"
    assert result.date == "2026-04-30"
    assert isinstance(result.weather, WeatherForecast24hResponse)
    assert result.weather.hours[0].temperature_c == 14.0
    assert isinstance(result.epg, EpgProgramsResponse)
    assert result.epg.programs[0].title == "Tagesschau"
    assert weather_route.called
    assert epg_route.called


@respx.mock
async def test_daily_briefing_emits_ctx_progress():
    """SDK-003: mit einem Context berichtet der Aggregator Fortschritt um den
    `asyncio.gather`-Fan-out, damit ein Client Lebenszeichen sieht.

    Der Doppel des Contexts kommt aus `create_autospec(Context)` und nicht mehr
    von Hand. Das ist der eigentliche Punkt dieses Tests.

    Vorher stand hier ein `_StubCtx` mit ``async def info(self, message, **extra)``
    — und damit genau die Annahme, die zu widerlegen war: dass `Context.info`
    freie Schluesselwoerter nimmt. Auf `mcp` 2.x tut es das nicht
    (``info(data, *, logger_name=None)``), also endeten alle 15 Werkzeuge in
    einem `TypeError`, sobald ein echter Client sie aufrief. Der Stub konnte das
    nicht sehen, weil er die Signatur des Codes nachbaute statt die des SDK.
    `autospec` leitet die Signatur aus der echten Klasse ab und faellt bei einem
    falschen Aufruf mit `TypeError`.

    Die `ctx.info`-Aufrufe sind inzwischen weg (Spec 2026-07-28 setzt die
    Logging-Capability ab, SEP-2577 — die Begruendung steht in
    `srgssr_mcp/tools/__init__.py`), deshalb prueft dieser Test nur noch den
    Fortschritt. Dass ein Werkzeug mit einem **echten** Context durchlaeuft,
    steht in `tests/test_spec_2026_07_28.py`; ein Doppel kann das grundsaetzlich
    nicht zusichern.
    """
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"hours": []})
    )
    respx.get(_epg_station()).mock(return_value=httpx.Response(200, json={"programList": []}))

    ctx = create_autospec(Context, instance=True)

    await srgssr_daily_briefing(
        DailyBriefingInput(
            business_unit=BusinessUnit.SRF,
            channel_id="srf-1",
            date="2026-04-30",
            latitude=47.0,
            longitude=8.0,
        ),
        ctx=ctx,
    )

    # Zwei Meldungen: 0/2 vor dem Fan-out, 2/2 danach.
    fortschritt = [call.args for call in ctx.report_progress.await_args_list]
    assert len(fortschritt) == 2, fortschritt
    assert fortschritt[0][0] == 0.0
    assert fortschritt[1][0] == 2.0


async def test_der_context_doppel_laesst_die_alte_aufrufform_nicht_durch():
    """Gegenprobe zum Doppel selbst — ohne die sagt der Test oben nichts.

    Ein `autospec`-Doppel ist nur dann besser als der handgeschriebene Stub,
    wenn es einen falschen Aufruf wirklich ablehnt. Hier steht, dass es das tut:
    dieselbe Zeile, die im `src/` stand, an demselben Doppel.
    """
    ctx = create_autospec(Context, instance=True)

    with pytest.raises(TypeError):
        await ctx.info("srgssr_daily_briefing invoked", business_unit="srf")

    # Positivkontrolle: die Form, die die Signatur vorsieht, geht durch — sonst
    # wuerde die Zusicherung darueber auch bei einem kaputten Doppel halten.
    await ctx.info({"event": "srgssr_daily_briefing invoked", "business_unit": "srf"})


@respx.mock
async def test_tools_accept_no_ctx_unchanged():
    """SDK-003: omitting ``ctx`` (the existing call shape) must keep working —
    no test in the suite passes ctx, and the optional default must not break."""
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(
            200,
            json={"hours": [{"date_time": "2026-04-30T12:00", "TTT_C": 10.0}]},
        )
    )
    result = await srgssr_weather_current(WeatherForecastInput(latitude=47.0, longitude=8.0))
    assert isinstance(result, WeatherCurrentResponse)
    assert result.current.temperature_c == 10.0


# ---------------------------------------------------------------------------
# SDK-002 Option A: typed Pydantic responses always carry provenance fields.
# (The previous JSON envelope / Markdown footer dual-format tests are obsolete
# now that every tool returns a strict response model — provenance is enforced
# by the type system on every return path. The minimal sanity check below
# guards against a regression where ProvenanceFields is silently dropped.)
# ---------------------------------------------------------------------------


@respx.mock
async def test_typed_response_carries_provenance_fields():
    """Every typed Response inherits ProvenanceFields → source / license /
    provenance_url / fetched_at are present on the model itself."""
    respx.get(f"{WEATHER_BASE}/geolocationNames").mock(
        return_value=httpx.Response(
            200,
            json={"geolocationList": [{"id": "1", "name": "Zürich", "canton": "ZH", "postalCode": "8001"}]},
        )
    )
    result = await srgssr_weather_search_location(WeatherSearchInput(query="Zürich"))
    assert isinstance(result, WeatherLocationsResponse)
    assert result.source == "SRG SSR Public API V2"
    assert "SRG SSR" in result.license
    assert result.provenance_url == "https://developer.srgssr.ch"
    assert result.fetched_at is not None
    assert result.count == 1
    assert result.locations[0].id == "1"


@respx.mock
async def test_daily_briefing_runs_upstreams_in_parallel():
    """asyncio.gather should kick off both calls before either resolves."""
    inflight = 0
    peak = 0

    async def _trace(request):
        nonlocal inflight, peak
        inflight += 1
        peak = max(peak, inflight)
        # yield to the event loop so the sibling coroutine gets a chance to start
        await asyncio.sleep(0)
        inflight -= 1
        if "/24hour" in str(request.url):
            return httpx.Response(200, json={"hours": []})
        return httpx.Response(200, json={"programList": []})

    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(side_effect=_trace)
    respx.get(_epg_station()).mock(side_effect=_trace)

    await srgssr_daily_briefing(_briefing_input())

    assert peak == 2, f"expected concurrent fan-out (peak=2), saw peak={peak}"


@respx.mock
async def test_daily_briefing_partial_failure_renders_remaining_section():
    """When EPG returns 404 the weather section must still render (graceful degradation)."""
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "hours": [
                    {
                        "date_time": "2026-04-30T12:00",
                        "TTT_C": 22.5,
                        "RRR_MM": 0.0,
                        "symbol_code": 2,
                    }
                ]
            },
        )
    )
    respx.get(_epg_station(channel="bogus")).mock(return_value=httpx.Response(404, text="Not Found"))

    result = await srgssr_daily_briefing(_briefing_input(channel_id="bogus"))

    assert isinstance(result, DailyBriefingResponse)
    # Weather side renders normally as typed response
    assert isinstance(result.weather, WeatherForecast24hResponse)
    assert result.weather.hours[0].temperature_c == 22.5
    # EPG side carries a typed error with the recovery hint
    assert isinstance(result.epg, ToolErrorResponse)
    assert "404" in result.epg.message
    assert "srf-1" in result.epg.message


@respx.mock
async def test_daily_briefing_returns_typed_sub_responses():
    respx.get(f"{WEATHER_BASE}/geolocations").mock(
        return_value=httpx.Response(200, json=[{"id": 100001, "default_name": "Zürich"}])
    )
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(
        return_value=httpx.Response(200, json={"hours": [{"date_time": "2026-04-30T00:00"}]})
    )
    respx.get(_epg_station()).mock(
        return_value=httpx.Response(200, json={"programList": [{"startTime": "08:00", "title": "Echo der Zeit"}]})
    )

    result = await srgssr_daily_briefing(_briefing_input())

    assert isinstance(result, DailyBriefingResponse)
    assert result.channel_id == "srf-1"
    assert result.business_unit == "srf"
    assert isinstance(result.weather, WeatherForecast24hResponse)
    assert result.weather.hours[0].timestamp == "2026-04-30T00:00"
    assert isinstance(result.epg, EpgProgramsResponse)
    assert result.epg.programs[0].title == "Echo der Zeit"


# ---------------------------------------------------------------------------
# Settings / Inversion-of-Control (ARCH-004)
# ---------------------------------------------------------------------------

import pytest as _pytest  # noqa: E402

from srgssr_mcp import server as _server  # noqa: E402
from srgssr_mcp.server import Settings  # noqa: E402


def test_settings_reads_credentials_from_env(monkeypatch):
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "env-key")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "env-secret")
    monkeypatch.delenv("SRGSSR_MCP_TRANSPORT", raising=False)
    s = Settings()
    assert s.consumer_key.get_secret_value() == "env-key"
    assert s.consumer_secret.get_secret_value() == "env-secret"
    assert s.transport == "stdio"
    assert s.host == "127.0.0.1"
    assert s.port == 8000


def test_settings_transport_override(monkeypatch):
    monkeypatch.setenv("SRGSSR_MCP_TRANSPORT", "sse")
    monkeypatch.setenv("SRGSSR_MCP_HOST", "0.0.0.0")
    monkeypatch.setenv("SRGSSR_MCP_PORT", "9001")
    s = Settings()
    assert s.transport == "sse"
    assert s.host == "0.0.0.0"
    assert s.port == 9001


def test_settings_rejects_invalid_transport(monkeypatch):
    monkeypatch.setenv("SRGSSR_MCP_TRANSPORT", "carrier-pigeon")
    with _pytest.raises(ValidationError):
        Settings()


def test_require_credentials_raises_when_missing(monkeypatch):
    monkeypatch.delenv("SRGSSR_CONSUMER_KEY", raising=False)
    monkeypatch.delenv("SRGSSR_CONSUMER_SECRET", raising=False)
    # _env_file=None disables .env auto-loading, so a local/CI workspace with
    # a populated .env cannot make this test pass nondeterministically.
    s = Settings(_env_file=None)
    with _pytest.raises(ValueError, match="SRGSSR_CONSUMER_KEY"):
        s.require_credentials()


def test_secrets_not_leaked_in_repr(monkeypatch):
    """SecretStr must mask the value in repr/str/dict to prevent log leaks."""
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "super-key-12345")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "super-secret-67890")
    s = Settings(_env_file=None)
    rendered = repr(s)
    assert "super-key-12345" not in rendered
    assert "super-secret-67890" not in rendered
    # Plain str of SecretStr also masks
    assert "super-key-12345" not in str(s.consumer_key)
    assert "super-secret-67890" not in str(s.consumer_secret)
    # But require_credentials() still returns the cleartext for actual use
    key, secret = s.require_credentials()
    assert key == "super-key-12345"
    assert secret == "super-secret-67890"


def test_get_credentials_uses_settings(monkeypatch):
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "via-settings")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "shh")
    _server.get_settings.cache_clear()
    try:
        assert _server._get_credentials() == ("via-settings", "shh")
    finally:
        _server.get_settings.cache_clear()


def test_settings_cache_refreshes_after_ttl(monkeypatch):
    """SEC-013: rotated env credentials are picked up after SETTINGS_TTL_SECONDS."""
    from srgssr_mcp import config as _config

    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "key-v1")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "secret-v1")
    _config.get_settings.cache_clear()

    s1 = _config.get_settings()
    assert s1.consumer_key.get_secret_value() == "key-v1"

    # Rotate creds in the env, but stay within the TTL window — cache holds.
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "key-v2")
    s2 = _config.get_settings()
    assert s2.consumer_key.get_secret_value() == "key-v1", "cache should still be warm before TTL elapses"

    # Simulate TTL elapse: directly age the cache entry.
    _config._settings_cache["loaded_at"] -= _config.SETTINGS_TTL_SECONDS + 1.0
    s3 = _config.get_settings()
    assert s3.consumer_key.get_secret_value() == "key-v2", "cache must refresh after TTL elapses"

    _config.get_settings.cache_clear()


def test_transport_kwargs_carry_host_and_port(monkeypatch):
    """mcp 2.x: the bind travels as run() kwargs, not via mutated settings."""
    monkeypatch.setenv("SRGSSR_MCP_HOST", "10.0.0.5")
    monkeypatch.setenv("SRGSSR_MCP_PORT", "7777")
    monkeypatch.setenv("SRGSSR_MCP_TRANSPORT", "streamable-http")
    monkeypatch.delenv("SRGSSR_MCP_MOUNT_PATH", raising=False)
    _server.get_settings.cache_clear()
    try:
        kwargs = _server._transport_kwargs(_server.get_settings())
        assert kwargs == {"host": "10.0.0.5", "port": 7777}
    finally:
        _server.get_settings.cache_clear()


def test_settings_no_longer_carries_host_port_mount_path():
    """The 1.x assignment path is gone — and it fails loudly, not silently.

    ``_transport_kwargs`` replaced ``mcp.settings.host = ...``. If someone
    reintroduces the assignment, pydantic raises instead of ignoring it, so
    this pins the reason the indirection exists.
    """
    for field in ("host", "port", "mount_path"):
        assert not hasattr(mcp.settings, field)
        with pytest.raises(ValueError, match=f'has no field "{field}"'):
            setattr(mcp.settings, field, "x")


def test_transport_kwargs_stdio_is_empty(monkeypatch):
    """stdio takes no bind arguments; run() would ignore them silently."""
    monkeypatch.setenv("SRGSSR_MCP_TRANSPORT", "stdio")
    monkeypatch.setenv("SRGSSR_MCP_HOST", "10.0.0.5")
    _server.get_settings.cache_clear()
    try:
        assert _server._transport_kwargs(_server.get_settings()) == {}
    finally:
        _server.get_settings.cache_clear()


def test_mount_path_maps_to_message_path_for_sse(monkeypatch):
    """``mount_path`` has no 2.x counterpart; ``message_path`` is the nearest.

    In 1.x it only rewrote the advertised message endpoint while the route
    stayed at ``/messages/``. 2.x uses one value for both, so the route moves
    too — a real semantic change, recorded here rather than papered over.
    """
    monkeypatch.setenv("SRGSSR_MCP_TRANSPORT", "sse")
    monkeypatch.setenv("SRGSSR_MCP_MOUNT_PATH", "/srg")
    _server.get_settings.cache_clear()
    try:
        assert _server._transport_kwargs(_server.get_settings())["message_path"] == "/srg/messages/"
    finally:
        _server.get_settings.cache_clear()


def test_mount_path_is_not_passed_to_streamable_http(monkeypatch):
    """1.x run() never forwarded mount_path to streamable-http — it was a
    no-op. Passing it now would be a TypeError, so it must stay dropped."""
    monkeypatch.setenv("SRGSSR_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("SRGSSR_MCP_MOUNT_PATH", "/srg")
    _server.get_settings.cache_clear()
    try:
        assert "message_path" not in _server._transport_kwargs(_server.get_settings())
    finally:
        _server.get_settings.cache_clear()


def test_main_dispatches_to_configured_transport(monkeypatch):
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "k")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "s")
    monkeypatch.setenv("SRGSSR_MCP_TRANSPORT", "streamable-http")
    monkeypatch.delenv("SRGSSR_MCP_MOUNT_PATH", raising=False)
    monkeypatch.delenv("SRGSSR_MCP_HOST", raising=False)
    monkeypatch.delenv("SRGSSR_MCP_PORT", raising=False)
    _server.get_settings.cache_clear()

    calls: list[dict] = []

    def _fake_run(self, transport="stdio", **kwargs):
        calls.append({"transport": transport, **kwargs})

    monkeypatch.setattr(type(mcp), "run", _fake_run)
    try:
        _server.main()
    finally:
        _server.get_settings.cache_clear()

    assert calls == [{"transport": "streamable-http", "host": "127.0.0.1", "port": 8000}]


def test_main_defaults_to_stdio(monkeypatch):
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "k")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "s")
    monkeypatch.delenv("SRGSSR_MCP_TRANSPORT", raising=False)
    _server.get_settings.cache_clear()

    calls: list[dict] = []

    def _fake_run(self, transport="stdio", **kwargs):
        calls.append({"transport": transport, **kwargs})

    monkeypatch.setattr(type(mcp), "run", _fake_run)
    try:
        _server.main()
    finally:
        _server.get_settings.cache_clear()

    assert calls == [{"transport": "stdio"}]


# ---------------------------------------------------------------------------
# MCP Primitives: Resources & Prompts (ARCH-008)
# ---------------------------------------------------------------------------


async def test_resource_templates_registered():
    templates = await mcp.list_resource_templates()
    uris = {t.uri_template for t in templates}
    assert "epg://{bu}/{channel_id}/{date}" in uris
    assert "votation://{votation_id}" in uris


async def test_prompts_registered():
    prompts = await mcp.list_prompts()
    names = {p.name for p in prompts}
    assert "analyse_abstimmungsverhalten" in names
    assert "tagesbriefing_kanton" in names


@respx.mock
async def test_epg_resource_returns_json_envelope():
    respx.get(_epg_station()).mock(
        return_value=httpx.Response(
            200,
            json={
                "programList": [
                    {
                        "startTime": "20:00",
                        "title": "Tagesschau",
                        "subtitle": "Hauptausgabe",
                        "description": "Nachrichten",
                    }
                ]
            },
        )
    )
    contents = list(await mcp.read_resource("epg://srf/srf-1/2026-04-30"))
    assert len(contents) == 1
    body = contents[0].content
    payload = json.loads(body)
    assert payload["business_unit"] == "srf"
    assert payload["channel_id"] == "srf-1"
    assert payload["date"] == "2026-04-30"
    assert payload["programs"][0]["title"] == "Tagesschau"
    # provenance fields preserved on the JSON envelope
    assert payload["source"] == "SRG SSR Public API V2"


async def test_epg_resource_rejects_unsupported_business_unit():
    contents = list(await mcp.read_resource("epg://rtr/rtr1/2026-04-30"))
    body = contents[0].content
    payload = json.loads(body)
    assert payload["is_error"] is True
    assert "rtr" in payload["message"].lower()


@respx.mock
async def test_epg_resource_handles_404():
    respx.get(_epg_station(channel="unknown")).mock(return_value=httpx.Response(404, text="not found"))
    contents = list(await mcp.read_resource("epg://srf/unknown/2026-04-30"))
    body = contents[0].content
    payload = json.loads(body)
    assert payload["is_error"] is True
    assert "404" in payload["message"]
    assert "srf-1" in payload["message"]


@respx.mock
async def test_votation_resource_returns_json_envelope():
    respx.get(f"{POLIS_BASE}/votations/v1").mock(
        return_value=httpx.Response(
            200,
            json={
                "title": "Maskeninitiative",
                "date": "2024-09-22",
                "result": {
                    "yesPercentage": 53.4,
                    "noPercentage": 46.6,
                    "accepted": True,
                    "turnout": 47.1,
                },
                "cantonalResults": [
                    {"canton": "ZH", "yesPercentage": 55.0, "accepted": True},
                ],
            },
        )
    )
    contents = list(await mcp.read_resource("votation://v1"))
    body = contents[0].content
    payload = json.loads(body)
    assert payload["votation_id"] == "v1"
    assert payload["title"] == "Maskeninitiative"
    assert payload["result"]["result"]["yesPercentage"] == 53.4
    assert payload["result"]["result"]["accepted"] is True
    cantons = [c["canton"] for c in payload["result"]["cantonalResults"]]
    assert "ZH" in cantons


@respx.mock
async def test_votation_resource_handles_404():
    respx.get(f"{POLIS_BASE}/votations/missing").mock(return_value=httpx.Response(404, text="not found"))
    contents = list(await mcp.read_resource("votation://missing"))
    body = contents[0].content
    payload = json.loads(body)
    assert payload["is_error"] is True
    assert "404" in payload["message"]
    assert "srgssr_polis_get_votations" in payload["message"]


async def test_analyse_abstimmungsverhalten_prompt_default_focus():
    result = await mcp.get_prompt("analyse_abstimmungsverhalten", {"votation_id": "v123"})
    text = result.messages[0].content.text
    assert "v123" in text
    assert "Stadt-Land" in text
    assert "votation://v123" in text


async def test_analyse_abstimmungsverhalten_prompt_focus_kantone():
    result = await mcp.get_prompt(
        "analyse_abstimmungsverhalten",
        {"votation_id": "v999", "focus": "kantone"},
    )
    text = result.messages[0].content.text
    assert "v999" in text
    assert "kantonale Ausreisser" in text


async def test_tagesbriefing_kanton_prompt_default():
    result = await mcp.get_prompt("tagesbriefing_kanton", {"location": "Zürich"})
    text = result.messages[0].content.text
    assert "Zürich" in text
    assert "srgssr_daily_briefing" in text
    assert "epg://srf/srf-1" in text
    assert "heutige Datum" in text


async def test_tagesbriefing_kanton_prompt_with_date_and_channel():
    result = await mcp.get_prompt(
        "tagesbriefing_kanton",
        {
            "location": "Lausanne",
            "channel_id": "rts-1",
            "business_unit": "rts",
            "date": "2026-05-01",
        },
    )
    text = result.messages[0].content.text
    assert "Lausanne" in text
    assert "rts-1" in text
    assert "epg://rts/rts-1" in text
    assert "2026-05-01" in text


# ---------------------------------------------------------------------------
# HTTP plumbing: OAuth token refresh + error mapping (OPS-001 coverage gap)
# ---------------------------------------------------------------------------


@respx.mock
async def test_oauth_token_cache_hit_skips_refresh():
    """A non-expired cached token short-circuits the OAuth round-trip."""
    token_route = respx.post(_server.TOKEN_URL).mock(
        return_value=httpx.Response(500, json={"error": "should_not_be_called"})
    )
    cleared = await _server._get_access_token()
    assert cleared == "test-token"
    assert not token_route.called


@respx.mock
async def test_oauth_token_refresh_posts_to_token_url(monkeypatch):
    """When the cache is cold, the helper acquires a new token and caches it."""
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "k")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "s")
    _server.get_settings.cache_clear()
    _server._token_cache["access_token"] = None
    _server._token_cache["expires_at"] = 0.0

    token_route = respx.post(_server.TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "fresh-token", "expires_in": 1800})
    )
    try:
        token = await _server._get_access_token()
    finally:
        _server.get_settings.cache_clear()

    assert token == "fresh-token"
    assert token_route.called
    request = token_route.calls.last.request
    # Basic auth header carries base64(key:secret)
    assert request.headers["Authorization"].startswith("Basic ")
    assert _server._token_cache["access_token"] == "fresh-token"
    assert _server._token_cache["expires_at"] > 0


def test_handle_error_names_an_input_error_as_such():
    msg = _server._handle_error(_http_mod.InputError("Kanton 'XX' nicht gefunden."))
    assert msg == "Eingabefehler: Kanton 'XX' nicht gefunden."


def test_handle_error_names_a_source_data_error_as_such():
    msg = _server._handle_error(_http_mod.SourceDataError("Datumsfeld unlesbar."))
    assert msg == "Datenfehler: Datumsfeld unlesbar."


@pytest.mark.parametrize("cls", ["InputError", "SourceDataError"])
def test_tool_errors_are_not_value_errors(cls):
    """The ValueError branch means configuration; a tool's own error must not fall into it."""
    assert not issubclass(getattr(_http_mod, cls), ValueError)


def test_handle_error_value_error_returns_config_message():
    msg = _server._handle_error(ValueError("SRGSSR_CONSUMER_KEY missing"))
    assert msg.startswith("Konfigurationsfehler")
    assert "SRGSSR_CONSUMER_KEY" in msg


def test_handle_error_timeout_returns_localized_message():
    msg = _server._handle_error(httpx.TimeoutException("read timed out"))
    assert "Timeout" in msg


def test_handle_error_unknown_exception_returns_unexpected_message():
    msg = _server._handle_error(RuntimeError("kaboom"))
    assert msg.startswith("Unerwarteter Fehler")
    assert "RuntimeError" in msg  # exception type is allowed (helpful, no internals)
    # OBS-002: internal exception message must not reach the user
    assert "kaboom" not in msg


def test_handle_error_default_does_not_leak_socket_internals():
    """OBS-002: a gaierror like 'getaddrinfo: nodename nor servname provided'
    must not surface in the tool result, only in the structured log."""
    import socket as _stdlib_socket

    err = _stdlib_socket.gaierror("getaddrinfo failed for host secret-internal.local")
    msg = _server._handle_error(err)
    assert "secret-internal.local" not in msg
    assert "getaddrinfo failed" not in msg
    assert "gaierror" in msg  # exception type is OK, internal details are not


def test_handle_error_status_500_includes_truncated_body():
    response = httpx.Response(500, text="x" * 500, request=httpx.Request("GET", "http://x"))
    msg = _server._handle_error(httpx.HTTPStatusError("500", request=response.request, response=response))
    assert msg.startswith("API-Fehler 500")
    # body is truncated to 200 chars
    assert msg.count("x") <= 200


def test_handle_error_404_with_hint_appends_recovery_tip():
    response = httpx.Response(404, request=httpx.Request("GET", "http://x"))
    msg = _server._handle_error(
        httpx.HTTPStatusError("404", request=response.request, response=response),
        not_found_hint="Try a different ID.",
    )
    assert "404" in msg
    assert "Try a different ID." in msg


# ---------------------------------------------------------------------------
# SSRF defense: HTTPS enforcement + host allowlist + IP blocklist (SEC-004)
# ---------------------------------------------------------------------------

import ipaddress  # noqa: E402
import socket as _socket  # noqa: E402
import struct  # noqa: E402
import sys as _sys  # noqa: E402
import time  # noqa: E402
from urllib.parse import urlparse  # noqa: E402

import httpcore  # noqa: E402

from srgssr_mcp import _http as _http_mod  # noqa: E402


def _fake_addrinfo(ip: str):
    """Build an addrinfo-shaped tuple list for a single IP, IPv4 or IPv6."""
    family = _socket.AF_INET6 if ":" in ip else _socket.AF_INET
    sockaddr = (ip, 0, 0, 0) if family == _socket.AF_INET6 else (ip, 0)
    return [(family, _socket.SOCK_STREAM, 6, "", sockaddr)]


def test_validate_url_safe_rejects_http_scheme():
    with _pytest.raises(ValueError, match="HTTPS"):
        _server._validate_url_safe("http://api.srgssr.ch/foo")


def test_validate_url_safe_rejects_file_scheme():
    with _pytest.raises(ValueError, match="SSRF blocked"):
        _server._validate_url_safe("file:///etc/passwd")


def test_validate_url_safe_rejects_ftp_scheme():
    with _pytest.raises(ValueError, match="SSRF blocked"):
        _server._validate_url_safe("ftp://api.srgssr.ch/foo")


def test_validate_url_safe_rejects_url_without_hostname():
    with _pytest.raises(ValueError, match="no hostname"):
        _server._validate_url_safe("https:///path-only")


def test_validate_url_safe_rejects_host_outside_allowlist():
    with _pytest.raises(ValueError, match="egress allowlist"):
        _server._validate_url_safe("https://evil.example.com/foo")


def test_validate_url_safe_rejects_attacker_controlled_subdomain():
    # Subtle SSRF attempt: looks similar to the allowed host but differs.
    with _pytest.raises(ValueError, match="egress allowlist"):
        _server._validate_url_safe("https://api.srgssr.ch.evil.example/foo")


def test_validate_url_safe_rejects_private_rfc1918_ip(monkeypatch):
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: _fake_addrinfo("192.168.1.1"))
    with _pytest.raises(ValueError, match="192.168.1.1"):
        _server._validate_url_safe("https://api.srgssr.ch/foo")


def test_validate_url_safe_rejects_loopback_ip(monkeypatch):
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: _fake_addrinfo("127.0.0.1"))
    with _pytest.raises(ValueError, match="127.0.0.1"):
        _server._validate_url_safe("https://api.srgssr.ch/foo")


def test_validate_url_safe_rejects_aws_metadata_link_local(monkeypatch):
    # 169.254.169.254 is the cloud-metadata IP — the canonical SSRF target.
    monkeypatch.setattr(
        _http_mod.socket,
        "getaddrinfo",
        lambda *a, **kw: _fake_addrinfo("169.254.169.254"),
    )
    with _pytest.raises(ValueError, match="169.254.169.254"):
        _server._validate_url_safe("https://api.srgssr.ch/foo")


def test_validate_url_safe_rejects_ipv6_loopback(monkeypatch):
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: _fake_addrinfo("::1"))
    with _pytest.raises(ValueError, match="blocked range"):
        _server._validate_url_safe("https://api.srgssr.ch/foo")


def test_validate_url_safe_rejects_ipv6_unique_local(monkeypatch):
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: _fake_addrinfo("fc00::1"))
    with _pytest.raises(ValueError, match="blocked range"):
        _server._validate_url_safe("https://api.srgssr.ch/foo")


# Ein Host, der sich nicht aufloesen laesst, ist kein SSRF-Befund, sondern ein
# Netzwerkfehler. Bis zum 18.12.2026 kam ein DNS-Ausfall als
# «Konfigurationsfehler: SSRF blocked: cannot resolve host 'api.srgssr.ch'
# ([Errno -2] Name or service not known)» beim Modell an — falsche Ursache, im
# Wortlaut des Sockets. Kein gemessener Vorfall: bestaetigt mit der Sonde,
# die diese Tests jetzt sind. Der Test hier stand vorher auf `ValueError` und
# hielt damit genau diesen Fehler fest.


def _unresolvable(*_a, **_kw):
    raise _socket.gaierror(_socket.EAI_NONAME, "Name or service not known")


def test_validate_url_safe_rejects_dns_failure(monkeypatch):
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _unresolvable)
    with _pytest.raises(_http_mod.NameResolutionError) as exc:
        _server._validate_url_safe("https://api.srgssr.ch/foo")
    assert exc.value.host == "api.srgssr.ch"
    assert "Name or service not known" not in str(exc.value), "the resolver's text belongs in the log"
    assert isinstance(exc.value.__cause__, _socket.gaierror), "the original error must stay reachable"


def test_an_empty_resolution_is_a_resolution_failure(monkeypatch):
    """No addresses means nothing to connect to — the same fault, not an SSRF finding."""
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: [])
    with _pytest.raises(_http_mod.NameResolutionError):
        _server._validate_url_safe("https://api.srgssr.ch/foo")


def test_a_resolution_failure_is_not_a_value_error():
    """The ValueError branch means configuration; a DNS outage must not fall into it."""
    assert not issubclass(_http_mod.NameResolutionError, ValueError)


def test_handle_error_names_a_dns_failure_as_a_network_fault():
    msg = _server._handle_error(_http_mod.NameResolutionError("api.srgssr.ch"))
    assert msg.startswith("Fehler: Der Server von SRG SSR ist von hier aus nicht erreichbar"), msg
    assert "(Namensauflösung fehlgeschlagen)" in msg
    assert "andere Parameter" in msg, "the point for the model: retrying with other input will not help"
    assert "Später erneut versuchen" in msg
    assert "Konfigurationsfehler" not in msg


@respx.mock
async def test_dns_failure_reaches_the_model_without_socket_text(monkeypatch, caplog):
    """End to end through a tool: the model gets the cause, the log gets the resolver's words."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()  # a cached case list from an earlier test would skip the lookup
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _unresolvable)
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "NameResolutionError"
    assert "(Namensauflösung fehlgeschlagen)" in result.message, result.message
    for leak in ("Errno", "Name or service not known", "gaierror", "SSRF", "Konfigurationsfehler"):
        assert leak not in result.message, f"{leak!r} reached the model"
    # The resolver's words move to the log, not away.
    assert "dns_resolution_failed" in caplog.text
    assert "Name or service not known" in caplog.text


# Scheitert der Verbindungsaufbau erst in httpx, kommt ein `httpx.ConnectError`
# — und bis zum 20.12.2026 beim Modell «Unerwarteter Fehler … (Typ:
# ConnectError)». Gemessen am selben Tag, was darunter steckt: DNS
# (`socket.gaierror`), eine abgewiesene Verbindung (`ConnectionRefusedError`
# hinter anyios «All connection attempts failed», teils ueber `__context__`
# statt `__cause__` verkettet), TLS (`ssl.SSLError`, auch
# `SSLCertVerificationError`) und ein abgebrochener Handshake (`SSLEOFError`
# bei FIN, `ConnectionResetError` bei RST). Die Ketten hier sind echt, von
# httpx selbst erzeugt, nicht von Hand gebaut: Aendert httpx seine
# Verkettung, fallen sie. Nur das Zertifikat braucht `cryptography`, das hier
# keine Abhaengigkeit ist; seine Kette (`SSLCertVerificationError` direkt
# unter httpcore) ist gemessen, aber nicht nachgestellt.


def _free_port() -> int:
    s = _socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


async def _real_connect_error(url: str) -> httpx.ConnectError:
    async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
        with _pytest.raises(httpx.ConnectError) as exc:
            await client.get(url)
    return exc.value


async def _hangs_up_after_hello(reader, writer):
    """A TLS peer that reads the ClientHello and closes — FIN, not RST."""
    await reader.read(1)
    writer.close()


async def _answers_in_plain_http(reader, writer):
    """Not a TLS server: whatever the client sends, the answer is plain HTTP."""
    await reader.read(1)
    writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
    await writer.drain()
    await reader.read()  # stay open until the client gives up
    writer.close()


async def test_a_dns_failure_at_connect_reads_like_the_guards_own(monkeypatch, caplog):
    """The finding: same outage, two messages, depending on which lookup fails.

    The guard's lookup passes; the pin is stale by the time the connection
    opens (TTL 0 here), so the connection resolves and checks for itself, and
    that lookup fails. It stays a ConnectError, retried like one.
    """
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    monkeypatch.setattr(_http_mod, "DNS_PIN_TTL_SECONDS", 0.0)
    answers = iter([_fake_addrinfo("63.178.6.210")])

    def fails_after_the_guard(host, *args, **kwargs):
        answer = next(answers, None)
        return answer if answer is not None else _unresolvable(host, *args, **kwargs)

    # No proxy (conftest), so the shared, pinned client connects directly.
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", fails_after_the_guard)
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "ConnectError"
    assert result.message == _server._handle_error(_http_mod.NameResolutionError("api.srgssr.ch"))
    assert "Errno" not in result.message
    assert "upstream_connect_failed" in caplog.text
    assert "Name or service not known" in caplog.text


async def test_a_refused_connection_is_named_without_the_socket_text(caplog):
    err = await _real_connect_error(f"https://127.0.0.1:{_free_port()}/")
    msg = _server._handle_error(err)
    assert "(Verbindungsaufbau fehlgeschlagen)" in msg, msg
    assert "andere Parameter" in msg
    assert "Später erneut versuchen" in msg
    for leak in ("Errno", "127.0.0.1", "connection attempts", "Connect call"):
        assert leak not in msg, f"{leak!r} reached the model"
    assert "upstream_connect_failed" in caplog.text
    # The innermost cause, not just anyio's summary "All connection attempts failed".
    assert "ConnectionRefusedError" in caplog.text


async def test_a_tls_failure_is_named_without_retry_advice(caplog):
    """A certificate that is not accepted does not heal by itself — no "später erneut"."""
    server = await asyncio.start_server(_answers_in_plain_http, "127.0.0.1", 0)
    try:
        err = await _real_connect_error(f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}/")
    finally:
        server.close()
    msg = _server._handle_error(err)
    assert "(TLS-Aufbau fehlgeschlagen)" in msg, msg
    assert "andere Parameter" in msg
    assert "Später erneut" not in msg, "no retry advice for a fault that does not pass by itself"
    for leak in ("SSL", "_ssl.c", "127.0.0.1"):
        assert leak not in msg, f"{leak!r} reached the model"
    assert "upstream_connect_failed" in caplog.text
    assert "SSLError" in caplog.text


async def test_a_handshake_broken_off_is_a_connect_failure_not_a_tls_verdict(caplog):
    """`SSLEOFError` is an `SSLError`, but it says nothing about the certificate.

    The peer hung up mid-handshake; with RST instead of FIN the same event
    arrives as `ConnectionResetError`. Both may pass — so retry advice stays.
    """
    server = await asyncio.start_server(_hangs_up_after_hello, "127.0.0.1", 0)
    try:
        err = await _real_connect_error(f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}/")
    finally:
        server.close()
    msg = _server._handle_error(err)
    assert "(Verbindungsaufbau fehlgeschlagen)" in msg, msg
    assert "Später erneut versuchen" in msg
    for leak in ("TLS", "SSL", "EOF", "_ssl.c"):
        assert leak not in msg, f"{leak!r} reached the model"
    assert "SSLEOFError" in caplog.text


# Ein Proxy, der den CONNECT-Tunnel nicht aufbaut. Der Client folgt
# HTTPS_PROXY (trust_env), in einem Firmennetz also dem Firmenproxy. Bis zum
# 20.12.2026 kam das beim Modell als «Unerwarteter Fehler … (Typ:
# ProxyError)» an. Gemessen am selben Tag: httpx traegt die Antwort des
# Proxys nur als Text «<Status> <Reason>» (`httpcore` formatiert "%d %s"),
# ein eigenes Feld gibt es nicht. Der Agent-Proxy dieser Session beantwortet
# einen unaufloesbaren Namen mit `ProxyError('502 Bad Gateway')`. Die
# Gegenstelle hier ist ein lokaler Proxy, die Kette baut httpx selbst.


async def _real_proxy_error(status_line: bytes) -> httpx.ProxyError:
    async def proxy(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 " + status_line + b'\r\nProxy-Authenticate: Basic realm="corp"\r\n\r\n')
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(proxy, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    try:
        async with httpx.AsyncClient(proxy=url, trust_env=False, timeout=5) as client:
            with _pytest.raises(httpx.ProxyError) as exc:
                await client.get("https://api.srgssr.ch/oauth/v1/accesstoken")
    finally:
        server.close()
    return exc.value


@_pytest.mark.parametrize(
    "status_line, refused",
    [
        (b"407 Proxy Authentication Required", True),
        (b"403 Forbidden", True),
        (b"502 Bad Gateway", False),
        (b"429 Too Many Requests", False),
    ],
    ids=["407", "403", "502", "429"],
)
async def test_a_proxy_refusal_names_the_proxy_status_not_its_words(status_line, refused, caplog):
    status, reason = status_line.decode().split(" ", 1)
    msg = _server._handle_error(await _real_proxy_error(status_line))
    assert f"(Proxy-Antwort {status})" in msg, msg
    assert "Proxy dieses Servers" in msg
    assert "andere Parameter" in msg
    # The status, not the proxy's own words: those are in the log.
    for leak in (reason, "realm", "127.0.0.1", "Unerwarteter Fehler"):
        assert leak not in msg, f"{leak!r} reached the model"
    if refused:
        assert msg.startswith("Konfigurationsfehler:"), msg
        assert "Später erneut" not in msg, "a proxy that refuses refuses the next time too"
    else:
        assert "Später erneut versuchen" in msg
    assert "upstream_proxy_failed" in caplog.text
    assert status_line.decode() in caplog.text


async def test_a_proxy_asking_for_credentials_says_so():
    msg = _server._handle_error(await _real_proxy_error(b"407 Proxy Authentication Required"))
    assert "Anmeldung" in msg, msg


def test_a_proxy_error_without_a_readable_status_is_still_a_proxy_error():
    """Defensive: httpcore writes "%d %s" today. Should that change, the
    parametrised test above fails on the real chains — and the model still
    hears that the proxy was in the way, not "unerwarteter Fehler"."""
    msg = _server._handle_error(httpx.ProxyError("tunnel refused"))
    assert "Proxy dieses Servers" in msg, msg
    assert "Proxy-Antwort" not in msg
    assert "tunnel refused" not in msg
    assert "Später erneut versuchen" in msg


async def test_a_proxy_refusal_reaches_the_model_through_a_tool(monkeypatch):
    """End to end: the shared client behind a proxy that wants credentials."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    async def proxy(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(proxy, "127.0.0.1", 0)
    try:
        _clear_reference_cache()
        # The guard resolves on this machine even behind a proxy; keep it off the network.
        monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **k: _fake_addrinfo("63.178.6.210"))
        _http_mod._http_client = httpx.AsyncClient(
            proxy=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", trust_env=False
        )
        result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    finally:
        server.close()
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "ProxyError"
    assert "(Proxy-Antwort 407)" in result.message, result.message


# Ein Proxy, der selbst nicht erreichbar ist. Bis zum 20.12.2026 hiess das wie
# ein Ausfall der Quelle: «Die Verbindung zu SRG SSR kam nicht zustande» bzw.
# «Der Server von SRG SSR ist von hier aus nicht erreichbar». Gemessen am
# selben Tag: Die Kette ist dieselbe wie ohne Proxy (ConnectionRefusedError
# bzw. gaierror), nur die Adresse darin ist die des Proxys. Ob die Anfrage
# ueber einen Proxy lief, sagt deshalb nicht die Kette, sondern der Client —
# darum fragen diese Tests den geteilten Client, wie der Server es tut.
#
# Gemessen ist auch die Grenze: Durch einen Proxy, der den Tunnel geoeffnet
# hat, kann der TLS-Aufbau abbrechen (RST: ConnectionResetError, FIN:
# SSLEOFError). Auch das ist Ursache «connect», aber der Proxy war erreicht.


def _two_loopback_addresses(host, port, *args, **kwargs):
    """DNS answer for a proxy name with two addresses; the connects stay real."""
    if host in ("proxy.example", b"proxy.example"):
        return [(_socket.AF_INET, _socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ("127.0.0.1", "127.0.0.2")]
    raise _socket.gaierror(_socket.EAI_NONAME, "Name or service not known")


async def _through_the_shared_client(url: str = "https://api.srgssr.ch/polis-api/v2/votes", **client_kwargs):
    """A ConnectError from the client `_handle_error` consults; conftest closes it."""
    _http_mod._http_client = httpx.AsyncClient(timeout=5, **client_kwargs)
    with _pytest.raises(httpx.ConnectError) as exc:
        await _http_mod._http_client.get(url)
    return exc.value


def _connect_failures(caplog) -> list[dict]:
    return [
        r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == "upstream_connect_failed"
    ]


@_pytest.mark.parametrize("how", ["refused", "two-addresses-refused", "network-unreachable", "unresolvable"])
async def test_an_unreachable_proxy_is_not_blamed_on_srgssr(how, monkeypatch, caplog):
    port = _free_port()
    if how == "refused":
        proxy = f"http://127.0.0.1:{port}"
    elif how == "two-addresses-refused":
        # anyio then raises from an ExceptionGroup of both refusals (measured).
        monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _two_loopback_addresses)
        proxy = f"http://proxy.example:{port}"
    elif how == "network-unreachable":
        # Linux refuses a TCP connect to a multicast address with ENETUNREACH,
        # unprivileged — the same errno as a network without a route (both
        # measured 20.12.2026, the second in a network namespace with lo down).
        proxy = f"http://224.0.0.1:{port}"
    else:
        # .invalid never resolves (RFC 6761); the resolver is not patched.
        proxy = "http://proxy.invalid:3128"
    err = await _through_the_shared_client(proxy=proxy, trust_env=False)
    msg = _server._handle_error(err)
    assert "(Proxy nicht erreichbar)" in msg, msg
    assert "hat SRG SSR nicht erreicht" in msg
    assert "Später erneut versuchen" in msg
    for blame in ("Die Verbindung zu SRG SSR kam nicht zustande", "Der Server von SRG SSR"):
        assert blame not in msg, "the source is blamed for the proxy in front of it"
    for leak in ("Errno", "127.0.0", "224.0.0", "proxy.invalid", "proxy.example", str(port), "3128", "Connect call"):
        assert leak not in msg, f"{leak!r} reached the model"
    assert "attempts" not in msg and "unreachable" not in msg
    [event] = _connect_failures(caplog)
    assert event["via_proxy"] is True
    assert event["cause"] == ("dns" if how == "unresolvable" else "connect")
    if how == "two-addresses-refused":
        # anyio's group text names no address; the log has to.
        assert "127.0.0.1" in event["detail"] and "127.0.0.2" in event["detail"], event["detail"]


async def test_a_refused_connection_without_a_proxy_still_names_srgssr(caplog):
    """The same chain as a refusing proxy — only the client tells them apart."""
    err = await _through_the_shared_client(url=f"https://127.0.0.1:{_free_port()}/", trust_env=False)
    msg = _server._handle_error(err)
    assert "(Verbindungsaufbau fehlgeschlagen)" in msg, msg
    assert "Proxy" not in msg
    [event] = _connect_failures(caplog)
    assert event["via_proxy"] is False


@_pytest.mark.parametrize("no_proxy, proxied", [(None, True), ("127.0.0.1", False)], ids=["proxied", "no_proxy"])
async def test_the_servers_own_client_decides_by_https_proxy_and_no_proxy(no_proxy, proxied, monkeypatch):
    """The client as the server makes it, from the environment (trust_env).

    Through the proxy, the proxy is asked, and nothing answers. Direct, the
    connection goes through the pinned backend, which checks the address even
    though this request skips the guard: 127.0.0.1 is stopped before any
    connection (SEC-005). Until 21.12.2026 the direct request reached the port
    and was refused.
    """
    for var in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(var, raising=False)
        monkeypatch.delenv(var.lower(), raising=False)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{_free_port()}")
    if no_proxy:
        monkeypatch.setenv("NO_PROXY", no_proxy)
    client = await _http_mod._get_http_client()
    with _pytest.raises(httpx.ConnectError if proxied else _http_mod.BlockedAddressError) as exc:
        await client.get(f"https://127.0.0.1:{_free_port()}/")
    msg = _server._handle_error(exc.value)
    assert ("(Proxy nicht erreichbar)" in msg) is proxied, msg
    assert ("Der SSRF-Schutz hat die Anfrage gestoppt" in msg) is not proxied, msg


@_pytest.mark.parametrize("rst", [True, False], ids=["rst", "fin"])
async def test_a_tunnel_broken_off_after_the_proxy_answered_is_no_unreachable_proxy(rst, caplog):
    """The proxy was reached and opened the tunnel; the handshake through it broke off."""

    async def proxy(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        await reader.read(1)  # the ClientHello, through the tunnel
        if rst:
            writer.get_extra_info("socket").setsockopt(_socket.SOL_SOCKET, _socket.SO_LINGER, struct.pack("ii", 1, 0))
        writer.close()

    server = await asyncio.start_server(proxy, "127.0.0.1", 0)
    try:
        err = await _through_the_shared_client(
            proxy=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", trust_env=False
        )
    finally:
        server.close()
    msg = _server._handle_error(err)
    assert "(Verbindungsaufbau fehlgeschlagen)" in msg, msg
    assert "(Proxy nicht erreichbar)" not in msg
    [event] = _connect_failures(caplog)
    assert event["via_proxy"] is True
    assert event["root_type"] == ("ConnectionResetError" if rst else "SSLEOFError")


async def test_a_proxy_that_speaks_no_tls_keeps_the_tls_message(caplog):
    """Deliberately unchanged: through a proxy, a TLS failure may be the proxy's
    own handshake or the one with SRG SSR through the tunnel. The log says
    which way the request went."""
    server = await asyncio.start_server(_answers_in_plain_http, "127.0.0.1", 0)
    try:
        err = await _through_the_shared_client(
            proxy=f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}", trust_env=False
        )
    finally:
        server.close()
    msg = _server._handle_error(err)
    assert "(TLS-Aufbau fehlgeschlagen)" in msg, msg
    assert "(Proxy nicht erreichbar)" not in msg
    [event] = _connect_failures(caplog)
    assert event["via_proxy"] is True


async def test_an_unreachable_proxy_reaches_the_model_through_a_tool():
    from srgssr_mcp.tools.polis import _clear_reference_cache

    _clear_reference_cache()
    _http_mod._dns_pin_cache["api.srgssr.ch"] = {"ips": ("63.178.6.210",), "resolved_at": time.monotonic()}
    _http_mod._http_client = httpx.AsyncClient(proxy=f"http://127.0.0.1:{_free_port()}", trust_env=False)
    result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "ConnectError"
    assert "(Proxy nicht erreichbar)" in result.message, result.message


async def test_without_httpxs_routing_lookup_the_message_falls_back(monkeypatch):
    """`_transport_for_url` is private httpx API. Should it go, the handler
    must not fail — it says what it said before, and the tests above go red."""
    err = await _through_the_shared_client(proxy=f"http://127.0.0.1:{_free_port()}", trust_env=False)
    monkeypatch.delattr(httpx.AsyncClient, "_transport_for_url")
    msg = _server._handle_error(err)
    assert "(Verbindungsaufbau fehlgeschlagen)" in msg, msg


async def test_a_connect_error_without_a_request_does_not_break_the_handler():
    """httpx attaches the request to every error it raises; one made elsewhere
    has none, and asking for it raises RuntimeError."""
    _http_mod._http_client = httpx.AsyncClient(proxy=f"http://127.0.0.1:{_free_port()}", trust_env=False)
    err = httpx.ConnectError("All connection attempts failed")
    err.__context__ = ConnectionRefusedError(111, "Connection refused")
    msg = _server._handle_error(err)
    assert "(Verbindungsaufbau fehlgeschlagen)" in msg, msg


# Der SSRF-Schutz hinter einem Proxy. Gemessen am 20.12.2026 mit dem
# Agent-Proxy dieser Umgebung, echtem TLS und SRG SSR (Zugangsdaten als
# Attrappe): Kennt der lokale Resolver api.srgssr.ch nicht — wie in einem Netz,
# das externe Namen nur ueber den Proxy aufloest —, brach der Schutz mit «Der
# Server von SRG SSR ist von hier aus nicht erreichbar (Namensauflösung
# fehlgeschlagen)» ab, bevor ein Proxy gefragt wurde. Mit vorgewaermtem Cache
# kam dieselbe Anfrage durch (HTTP 401) und loeste lokal keinen einzigen Namen
# auf: Hinter einem Proxy verwendet keine Verbindung dieses Servers die lokale
# Aufloesung. Hier steht ein lokaler Proxy, der jeden CONNECT mit 403
# beantwortet; vorgegeben ist nur, dass der lokale Resolver den Namen nicht
# kennt.


def _proxy_env(monkeypatch, proxy: str, no_proxy: str | None = None) -> None:
    """The environment the server's client reads; conftest has emptied it."""
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    if no_proxy:
        monkeypatch.setenv("NO_PROXY", no_proxy)


def _internal_only_dns(resolved: list):
    """A resolver that knows no external name for api.srgssr.ch; records every lookup."""
    real = _socket.getaddrinfo

    def resolve(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        resolved.append(name)
        if name == "api.srgssr.ch":
            raise _socket.gaierror(_socket.EAI_NONAME, "Name or service not known")
        return real(host, *args, **kwargs)

    return resolve


async def _proxy_refusing_every_connect(connects: list):
    async def proxy(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        connects.append(head.split(b"\r\n", 1)[0].decode())
        writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
        await writer.drain()
        writer.close()

    return await asyncio.start_server(proxy, "127.0.0.1", 0)


async def test_behind_a_proxy_a_tool_call_is_not_stopped_by_local_dns(monkeypatch):
    """The client is created as the server creates it, from HTTPS_PROXY, and
    not before the tool runs — so the guard has to see it first."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    connects, resolved = [], []
    server = await _proxy_refusing_every_connect(connects)
    try:
        _proxy_env(monkeypatch, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
        monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _internal_only_dns(resolved))
        _clear_reference_cache()
        result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    finally:
        server.close()
    assert isinstance(result, ToolErrorResponse)
    assert "(Proxy-Antwort 403)" in result.message, result.message
    assert "Namensauflösung" not in result.message
    assert connects == ["CONNECT api.srgssr.ch:443 HTTP/1.1"]
    assert "api.srgssr.ch" not in resolved, "the guard resolved a name no connection uses"


async def test_behind_a_proxy_the_token_request_is_not_stopped_by_local_dns(monkeypatch):
    monkeypatch.setenv("SRGSSR_CONSUMER_KEY", "k")
    monkeypatch.setenv("SRGSSR_CONSUMER_SECRET", "s")
    _server.get_settings.cache_clear()
    _server._token_cache["access_token"] = None
    _server._token_cache["expires_at"] = 0.0
    connects, resolved = [], []
    server = await _proxy_refusing_every_connect(connects)
    try:
        _proxy_env(monkeypatch, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
        monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _internal_only_dns(resolved))
        with _pytest.raises(httpx.ProxyError):
            await _server._get_access_token()
    finally:
        server.close()
        _server.get_settings.cache_clear()
    assert connects == ["CONNECT api.srgssr.ch:443 HTTP/1.1"]
    assert "api.srgssr.ch" not in resolved


@_pytest.mark.parametrize("route", ["no_proxy-for-the-host", "no-proxy-at-all"])
async def test_without_a_proxy_for_the_host_the_guard_resolves_as_before(route, monkeypatch):
    resolved = []
    if route == "no_proxy-for-the-host":
        _proxy_env(monkeypatch, f"http://127.0.0.1:{_free_port()}", no_proxy="api.srgssr.ch")
        await _http_mod._get_http_client()
    else:
        _http_mod._http_client = httpx.AsyncClient(trust_env=False)
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _internal_only_dns(resolved))
    with _pytest.raises(_http_mod.NameResolutionError):
        _server._validate_url_safe("https://api.srgssr.ch/polis-api/v2/votes")
    assert resolved == ["api.srgssr.ch"]


@_pytest.mark.parametrize(
    "url, refusal",
    [("http://api.srgssr.ch/polis-api/v2/votes", "only HTTPS"), ("https://example.org/", "egress allowlist")],
    ids=["scheme", "allowlist"],
)
async def test_behind_a_proxy_scheme_and_allowlist_still_hold(url, refusal, monkeypatch):
    # ALL_PROXY too: with HTTPS_PROXY alone an http:// URL goes direct, and the
    # scheme case would not test the proxy at all (the counter-check found it).
    _proxy_env(monkeypatch, f"http://127.0.0.1:{_free_port()}")
    monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{_free_port()}")
    await _http_mod._get_http_client()
    with _pytest.raises(ValueError, match=refusal):
        _server._validate_url_safe(url)


@_pytest.mark.parametrize("no_proxy, logged", [(None, 1), ("api.srgssr.ch", 0)], ids=["proxied", "no_proxy"])
async def test_the_log_says_once_that_the_address_check_is_the_proxys(no_proxy, logged, monkeypatch, caplog):
    _proxy_env(monkeypatch, f"http://127.0.0.1:{_free_port()}", no_proxy=no_proxy)
    await _http_mod._get_http_client()
    await _http_mod._get_http_client()
    events = [
        r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == "ssrf_ip_check_left_to_proxy"
    ]
    assert len(events) == logged, events
    if logged:
        assert events[0]["host"] == "api.srgssr.ch"


# Die Gegenstelle legt mitten im Austausch auf. Gemessen am 20.12.2026, an der
# Quelle vor der Antwort, mitten im Rumpf und am Proxy beim CONNECT (die ersten
# beiden auch ueber TLS): Mit FIN kommt `RemoteProtocolError`, mit RST
# `ReadError` (darunter `ConnectionResetError`). Dasselbe Ereignis, zwei Typen
# — beide oder keiner. Bis dahin hiess alles «Unerwarteter Fehler». Eine
# Antwort, die kein HTTP ist, steht weiter unten: Sie ist kein Abbruch.

_HANG_UPS = {
    # id: (what the peer sends before hanging up, RST?, via proxy?, type, root text in the log)
    "before-response-fin": (b"", False, False, httpx.RemoteProtocolError, "Server disconnected"),
    "before-response-rst": (b"", True, False, httpx.ReadError, "Connection reset by peer"),
    "mid-body-fin": (
        b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n0123456789",
        False,
        False,
        httpx.RemoteProtocolError,
        "peer closed connection",
    ),
    "mid-body-rst": (
        b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n0123456789",
        True,
        False,
        httpx.ReadError,
        "Connection reset by peer",
    ),
    "proxy-fin": (b"", False, True, httpx.RemoteProtocolError, "Server disconnected"),
    "proxy-rst": (b"", True, True, httpx.ReadError, "Connection reset by peer"),
}


def _hanging_up(send: bytes, rst: bool):
    async def peer(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        if send:
            writer.write(send)
            await writer.drain()
            await asyncio.sleep(0.05)
        if rst:  # linger on, timeout 0: close sends RST instead of FIN
            writer.get_extra_info("socket").setsockopt(_socket.SOL_SOCKET, _socket.SO_LINGER, struct.pack("ii", 1, 0))
        writer.close()

    return peer


async def _real_hang_up(case: str) -> Exception:
    send, rst, via_proxy, expected_type, _ = _HANG_UPS[case]
    return await _real_exchange(send, rst, via_proxy, expected_type)


async def _real_exchange(send: bytes, rst: bool, via_proxy: bool, expected_type: type) -> Exception:
    server = await asyncio.start_server(_hanging_up(send, rst), "127.0.0.1", 0)
    address = f"127.0.0.1:{server.sockets[0].getsockname()[1]}"
    if via_proxy:
        client = httpx.AsyncClient(proxy=f"http://{address}", trust_env=False, timeout=5)
        url = "https://api.srgssr.ch/polis-api/v2/votes"
    else:
        # Plain HTTP: the same hang-ups over TLS arrive as the same types (measured).
        client = httpx.AsyncClient(trust_env=False, timeout=5)
        url = f"http://{address}/polis-api/v2/votes"
    try:
        async with client:
            with _pytest.raises(expected_type) as exc:
                await client.get(url)
    finally:
        server.close()
    return exc.value


@_pytest.mark.parametrize("case", list(_HANG_UPS))
async def test_a_hang_up_is_named_whoever_hung_up_and_however(case, caplog):
    msg = _server._handle_error(await _real_hang_up(case))
    assert "(Antwort unvollständig)" in msg, msg
    assert "andere Parameter" in msg
    assert "Später erneut versuchen" in msg
    for leak in (
        "Server disconnected",
        "peer closed",
        "Errno",
        "reset",
        "127.0.0.1",
        "Unerwarteter Fehler",
    ):
        assert leak not in msg, f"{leak!r} reached the model"
    assert "upstream_response_incomplete" in caplog.text
    assert _HANG_UPS[case][4] in caplog.text


async def test_a_proxy_hanging_up_reaches_the_model_through_a_tool():
    """The finding of 20.12.2026: a proxy that hangs up on the CONNECT."""
    from srgssr_mcp.tools.polis import _clear_reference_cache

    server = await asyncio.start_server(_hanging_up(b"", False), "127.0.0.1", 0)
    try:
        _clear_reference_cache()
        _http_mod._dns_pin_cache["api.srgssr.ch"] = {"ips": ("63.178.6.210",), "resolved_at": time.monotonic()}
        _http_mod._http_client = httpx.AsyncClient(
            proxy=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", trust_env=False
        )
        result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    finally:
        server.close()
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "RemoteProtocolError"
    assert "(Antwort unvollständig)" in result.message, result.message


# Und beim Senden? Gemessen am 20.12.2026: Legt die Gegenseite auf, waehrend
# der Rumpf noch hinausgeht, scheitert in httpcore das Schreiben mit
# `WriteError` — und httpcore 1.0.9 verschluckt ihn ueber HTTP/1.1 und liest
# weiter («Servers can sometimes close the request pre-emptively and then
# respond with a well formed HTTP error response»). Bei httpx kommt `ReadError`
# an, darunter `ConnectionResetError` oder `BrokenPipeError`. Ein
# `httpx.WriteError` erreicht `_handle_error` in diesem Stack also nicht und ist
# deshalb nicht abgebildet. Faellt dieser Test mit einem `WriteError`, hat sich
# das geaendert — dann braucht er einen Zweig.
#
# Ein Rumpf in einem Stueck reicht dafuer nicht: anyio legt ihn auf asyncio in
# den Transportpuffer, das Schreiben scheitert gar nicht erst, und erst das
# Lesen meldet den Abbruch (gemessen mit 16 MB). Ein zweiter Teil nach dem
# Auflegen erzwingt den `WriteError`; der Trace belegt, dass er entstand.


async def test_a_hang_up_while_sending_arrives_as_a_read_error(caplog):
    hung_up = asyncio.Event()

    async def peer(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.get_extra_info("socket").setsockopt(_socket.SOL_SOCKET, _socket.SO_LINGER, struct.pack("ii", 1, 0))
        writer.close()
        hung_up.set()

    async def body():
        yield b"a" * 100
        await hung_up.wait()
        await asyncio.sleep(0.1)  # let the client's transport see the RST
        yield b"b" * 100

    failed = []

    async def trace(name, info):
        if name.endswith(".failed"):
            failed.append((name, type(info["exception"]).__name__))

    server = await asyncio.start_server(peer, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/polis-api/v2/votes"
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
            with _pytest.raises(httpx.ReadError) as exc:
                await client.post(url, content=body(), extensions={"trace": trace})
    finally:
        server.close()
    # The write really failed inside httpcore, and httpcore went on to read ...
    assert ("http11.send_request_body.failed", "WriteError") in failed, failed
    assert ("http11.receive_response_headers.failed", "ReadError") in failed, failed
    # ... so the hang-up while sending gets the same message as any other.
    msg = _server._handle_error(exc.value)
    assert "(Antwort unvollständig)" in msg, msg
    assert "Unerwarteter Fehler" not in msg
    assert "upstream_response_incomplete" in caplog.text


# Und wenn etwas ankommt, das kein HTTP ist? Gemessen am 20.12.2026 gegen
# h11 0.16.0: Was h11 nicht als HTTP lesen kann, meldet es mit eigenen Texten
# («illegal status line», «bad Content-Length», …), anders als einen Abbruch
# («Server disconnected …» von httpcore, «peer closed connection …» von h11).
# Eine solche Antwort sieht beim naechsten Versuch voraussichtlich gleich aus;
# bis dahin kostete sie 4 Verbindungen und 10,2 bis 20,2 s (gemessen), und die
# Meldung riet zum erneuten Versuch. Jede Zeile ist eine echte Kette, und
# `_NOT_HTTP` in `_http.py` kennt genau diese Texte: Ein Text, den h11 spaeter
# dazunimmt, faellt auf den Abbruch zurueck — wiederholt, wie zuvor.

_H2_SETTINGS = b"\x00\x00\x00\x04\x00\x00\x00\x00\x00"  # what an HTTP/2-only server sends first

_NOT_HTTP_ANSWERS = {
    # id: (what the peer sends, via proxy?, h11's text in the log)
    "status-line": (b"GARBAGE\r\n\r\n", False, "illegal status line"),
    "http2-frame": (_H2_SETTINGS, False, "illegal request line"),
    "no-status-line": (b"\r\n\r\n", False, "no response line received"),
    "header-line": (b"HTTP/1.1 200 OK\r\nkein doppelpunkt\r\n\r\n", False, "illegal header line"),
    "continuation-line": (b"HTTP/1.1 200 OK\r\n continued\r\n\r\n", False, "continuation line at start of headers"),
    "header-too-long": (
        b"HTTP/1.1 200 OK\r\nX-Pad: " + b"a" * 200_000 + b"\r\n\r\n",
        False,
        "Receive buffer too long",
    ),
    "content-length-bad": (b"HTTP/1.1 200 OK\r\nContent-Length: zwei\r\n\r\n{}", False, "bad Content-Length"),
    "content-length-twice": (
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Length: 3\r\n\r\n{}",
        False,
        "conflicting Content-Length headers",
    ),
    "transfer-encoding-gzip": (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip\r\n\r\n",
        False,
        "Only Transfer-Encoding: chunked is supported",
    ),
    "transfer-encoding-twice": (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n",
        False,
        "multiple Transfer-Encoding headers",
    ),
    "chunk-header": (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n", False, "illegal chunk header"),
    "chunk-footer": (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}XX",
        False,
        "malformed chunk footer",
    ),
    "proxy": (b"GARBAGE\r\n\r\n", True, "illegal status line"),
}


@_pytest.mark.parametrize("case", list(_NOT_HTTP_ANSWERS))
async def test_an_answer_that_is_no_http_is_named_not_called_a_hang_up(case, caplog):
    send, via_proxy, text = _NOT_HTTP_ANSWERS[case]
    msg = _server._handle_error(await _real_exchange(send, False, via_proxy, httpx.RemoteProtocolError))
    assert "(Antwort kein HTTP)" in msg, msg
    assert "voraussichtlich nichts" in msg
    assert "Später erneut" not in msg, "the server does not retry it either"
    assert "(Antwort unvollständig)" not in msg
    for leak in (
        "illegal",
        "bytearray",
        "Content-Length",
        "Transfer-Encoding",
        "chunk",
        "GARBAGE",
        "Receive buffer",
        "127.0.0.1",
        "Unerwarteter Fehler",
    ):
        assert leak not in msg, f"{leak!r} reached the model"
    assert text not in msg, "h11's text reached the model"
    assert "upstream_response_not_http" in caplog.text
    assert text in caplog.text


async def test_a_proxy_answering_no_http_reaches_the_model_through_a_tool_once():
    from srgssr_mcp.tools.polis import _clear_reference_cache

    connections = []
    answer = _hanging_up(b"GARBAGE\r\n\r\n", False)

    async def peer(reader, writer):
        connections.append(1)
        await answer(reader, writer)

    server = await asyncio.start_server(peer, "127.0.0.1", 0)
    try:
        _clear_reference_cache()
        _http_mod._dns_pin_cache["api.srgssr.ch"] = {"ips": ("63.178.6.210",), "resolved_at": time.monotonic()}
        _http_mod._http_client = httpx.AsyncClient(
            proxy=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", trust_env=False
        )
        result = await srgssr_polis_get_votations(PolisListInput(year_from=2020, year_to=2024))
    finally:
        server.close()
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "RemoteProtocolError"
    assert "(Antwort kein HTTP)" in result.message, result.message
    assert len(connections) == 1, "an answer that is no HTTP went out more than once"


def test_validate_url_safe_rejects_when_any_resolved_ip_is_blocked(monkeypatch):
    # An attacker who controls DNS could rebind a hostname to multiple IPs:
    # one public, one private. We must reject the whole hostname.
    mixed = [
        (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
        (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0)),
    ]
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: mixed)
    with _pytest.raises(ValueError, match="10.0.0.1"):
        _server._validate_url_safe("https://api.srgssr.ch/foo")


# Eine Abweisung wegen einer nicht oeffentlichen Adresse bleibt
# «Konfigurationsfehler». Bis zum 18.12.2026 reichte sie aber den Text des
# Schutzes ans Modell durch — samt aufgeloester Adresse und gesperrtem Bereich,
# also genau die internen Netzdetails, die OBS-002 vom Modell fernhalten soll.
# Die Tests oben halten fest, dass die Exception sie weiter traegt: fuers Log.


@_pytest.mark.parametrize(
    ("ip", "blocked"),
    [("10.20.30.40", "10.0.0.0/8"), ("169.254.169.254", "169.254.0.0/16"), ("fd12:3456::1", "fc00::/7")],
    ids=["rfc1918", "metadata", "ipv6-ula"],
)
@respx.mock
async def test_a_blocked_address_reaches_the_model_without_the_address(monkeypatch, caplog, ip, blocked):
    """End to end through the video listing without a letter filter.

    That path on purpose: its fan-out logs only the error *type*
    (`show_bucket_failed`, `tool_failed`), so once the message is masked, the
    guard's own log line is the only place the address is written down.
    """
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: _fake_addrinfo(ip))
    result = await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF))
    assert isinstance(result, ToolErrorResponse)
    assert result.error_type == "BlockedAddressError"
    msg = result.message
    assert ip not in msg, f"the resolved address reached the model: {msg}"
    assert blocked not in msg, f"the blocked range reached the model: {msg}"
    assert msg.startswith("Konfigurationsfehler:"), msg
    assert "nicht öffentliche Adresse" in msg
    assert "andere Parameter" in msg, "the point for the model: retrying with other input will not help"
    assert "ssrf_blocked_address" in caplog.text
    assert ip in caplog.text
    assert blocked in caplog.text


def test_validate_url_safe_accepts_public_srgssr_host(monkeypatch):
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: _fake_addrinfo("63.178.6.210"))
    # No exception means the URL passed all three controls.
    _server._validate_url_safe("https://api.srgssr.ch/forecasts/v2.0/weather/current")


async def test_api_get_blocks_non_https_url():
    with _pytest.raises(ValueError, match="HTTPS"):
        await _server._api_get("http://api.srgssr.ch/foo")


async def test_api_get_blocks_disallowed_host():
    with _pytest.raises(ValueError, match="egress allowlist"):
        await _server._api_get("https://attacker.example.com/exfil")


async def test_safe_api_get_returns_localized_message_on_ssrf_block():
    """SSRF rejections surface as `Konfigurationsfehler` via _handle_error."""
    msg = await _server._safe_api_get("http://api.srgssr.ch/foo")
    assert isinstance(msg, str)
    assert msg.startswith("Konfigurationsfehler")
    assert "SSRF" in msg or "HTTPS" in msg


def test_handle_error_maps_ssrf_value_error_to_config_message():
    msg = _server._handle_error(ValueError("SSRF blocked: only HTTPS is permitted"))
    assert msg.startswith("Konfigurationsfehler")
    assert "SSRF" in msg


def test_token_url_is_https_and_in_allowlist():
    # The hard-coded TOKEN_URL must itself satisfy the SSRF policy.
    parsed = urlparse(_server.TOKEN_URL)
    assert parsed.scheme == "https"
    assert parsed.hostname in _server.ALLOWED_HOSTS


def test_allowed_hosts_is_pinned():
    """The allowlist is pinned to an explicit set, not to whatever the URL
    constants happen to name.

    ``test_all_base_urls_are_https_and_in_allowlist`` and
    ``test_token_url_is_https_and_in_allowlist`` only assert *membership* in
    ``ALLOWED_HOSTS`` — widening the set makes both pass by construction, so
    neither can notice a new egress destination. This one fails on any change,
    which is the point: adding a host is a security decision that goes through
    the README procedure (code + docs + test) rather than riding along with an
    endpoint fix.
    """
    assert _server.ALLOWED_HOSTS == frozenset({"api.srgssr.ch"})


def test_validate_url_safe_accepts_token_host(monkeypatch):
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", lambda *a, **kw: _fake_addrinfo("34.120.10.20"))
    # No exception means TOKEN_URL's host passed all three controls.
    _server._validate_url_safe(_server.TOKEN_URL)


def test_all_base_urls_are_https_and_in_allowlist():
    for base in (
        _server.BASE_URL,
        _server.WEATHER_BASE,
        _server.VIDEO_BASE,
        _server.AUDIO_BASE,
        _server.EPG_BASE,
        _server.POLIS_BASE,
        _server.TOKEN_URL,
    ):
        parsed = urlparse(base)
        assert parsed.scheme == "https", f"{base} must use HTTPS"
        assert parsed.hostname in _server.ALLOWED_HOSTS, f"{base} hostname must be in ALLOWED_HOSTS"


# ---------------------------------------------------------------------------
# SEC-018: Input validation hardening (Pydantic strict + extra=forbid + patterns)
# ---------------------------------------------------------------------------

from pydantic import ValidationError as _ValidationError  # noqa: E402

_TOOL_INPUT_MODELS = (
    EpgProgramsInput,
    AudioEpisodesInput,
    PolisListInput,
    PolisResultInput,
    VideoShowsInput,
    VideoEpisodesInput,
    VideoLivestreamsInput,
    WeatherSearchInput,
    WeatherForecastInput,
    DailyBriefingInput,
)


def test_all_tool_inputs_enforce_strict_mode():
    """Every tool input model must run Pydantic in strict mode (SEC-018)."""
    for model in _TOOL_INPUT_MODELS:
        cfg = model.model_config
        assert cfg.get("strict") is True, f"{model.__name__} model_config must set strict=True"


def test_all_tool_inputs_forbid_extra_fields():
    """Every tool input model must reject unknown fields (SEC-018)."""
    for model in _TOOL_INPUT_MODELS:
        cfg = model.model_config
        assert cfg.get("extra") == "forbid", f"{model.__name__} model_config must set extra='forbid'"


def test_strict_mode_rejects_string_for_int_field():
    """Strict mode must refuse implicit str→int coercion."""
    with pytest.raises(_ValidationError):
        VideoShowsInput(business_unit=BusinessUnit.SRF, page_size="20")  # type: ignore[arg-type]


def test_strict_mode_rejects_string_for_float_field():
    """Strict mode must refuse implicit str→float coercion."""
    with pytest.raises(_ValidationError):
        WeatherForecastInput(latitude="47.0", longitude=8.0)  # type: ignore[arg-type]


def test_extra_field_rejected_on_video_shows_input():
    with pytest.raises(_ValidationError):
        VideoShowsInput(business_unit=BusinessUnit.SRF, unknown_param="x")  # type: ignore[call-arg]


def test_extra_field_rejected_on_weather_forecast_input():
    with pytest.raises(_ValidationError):
        WeatherForecastInput(  # type: ignore[call-arg]
            latitude=47.0,
            longitude=8.0,
            sneaky="injected",
        )


def test_epg_channel_id_rejects_path_traversal():
    """Patterns must block path-traversal-style payloads in IDs."""
    with pytest.raises(_ValidationError):
        EpgProgramsInput(
            business_unit=BusinessUnit.SRF,
            channel_id="../../etc/passwd",
            date="2026-04-30",
        )


def test_epg_channel_id_rejects_url_injection():
    with pytest.raises(_ValidationError):
        EpgProgramsInput(
            business_unit=BusinessUnit.SRF,
            channel_id="srf1?evil=1",
            date="2026-04-30",
        )


def test_video_show_id_rejects_whitespace_injection():
    with pytest.raises(_ValidationError):
        VideoEpisodesInput(business_unit=BusinessUnit.SRF, show_id="srf tagesschau")


def test_audio_show_id_rejects_slash():
    with pytest.raises(_ValidationError):
        AudioEpisodesInput(business_unit=BusinessUnit.SRF, show_id="echo/../foo")


def test_polis_votation_id_rejects_special_chars():
    with pytest.raises(_ValidationError):
        PolisResultInput(votation_id="v1; DROP TABLE")


def test_polis_canton_rejects_digits():
    with pytest.raises(_ValidationError):
        PolisListInput(canton="Z1")


def test_polis_canton_rejects_too_short():
    with pytest.raises(_ValidationError):
        PolisListInput(canton="Z")


def test_polis_canton_accepts_valid_two_letter():
    # Sanity: legitimate kantonal cases still pass.
    p = PolisListInput(canton="zh")
    assert p.canton == "zh"


def test_weather_query_rejects_html_payload():
    with pytest.raises(_ValidationError):
        WeatherSearchInput(query="<script>alert(1)</script>")


def test_weather_query_accepts_unicode_city_name():
    # Unicode word characters (umlauts, accents) must still pass.
    assert WeatherSearchInput(query="Zürich").query == "Zürich"
    assert WeatherSearchInput(query="Genève").query == "Genève"
    assert WeatherSearchInput(query="8001").query == "8001"


def test_weather_geolocation_id_rejects_special_chars():
    with pytest.raises(_ValidationError):
        WeatherForecastInput(latitude=47.0, longitude=8.0, geolocation_id="100123;rm -rf")


def test_weather_latitude_out_of_range_rejected():
    with pytest.raises(_ValidationError):
        WeatherForecastInput(latitude=10.0, longitude=8.0)


def test_video_page_size_zero_rejected():
    with pytest.raises(_ValidationError):
        VideoShowsInput(business_unit=BusinessUnit.SRF, page_size=0)


def test_video_page_size_above_limit_rejected():
    with pytest.raises(_ValidationError):
        VideoShowsInput(business_unit=BusinessUnit.SRF, page_size=101)


def test_polis_year_out_of_range_rejected():
    with pytest.raises(_ValidationError):
        PolisListInput(year_from=1800)


def test_daily_briefing_channel_id_rejects_special_chars():
    with pytest.raises(_ValidationError):
        DailyBriefingInput(
            business_unit=BusinessUnit.SRF,
            channel_id="srf1 OR 1=1",
            date="2026-04-30",
            latitude=47.0,
            longitude=8.0,
        )


def test_daily_briefing_extra_field_rejected():
    with pytest.raises(_ValidationError):
        DailyBriefingInput(  # type: ignore[call-arg]
            business_unit=BusinessUnit.SRF,
            channel_id="srf-1",
            date="2026-04-30",
            latitude=47.0,
            longitude=8.0,
            extra_payload="x",
        )


# ---------------------------------------------------------------------------
# SDK-001: shared httpx.AsyncClient
# ---------------------------------------------------------------------------


async def test_validate_url_safe_populates_dns_pin_cache(monkeypatch):
    """SEC-005: validate records every checked address in _dns_pin_cache;
    within the TTL, connections go to them
    (see test_the_connection_uses_the_address_the_check_passed)."""
    from srgssr_mcp import _http

    _http._dns_pin_cache.clear()

    monkeypatch.setattr(
        _http_mod.socket,
        "getaddrinfo",
        lambda *_a, **_kw: _fake_addrinfo("1.2.3.4"),
    )

    _server._validate_url_safe("https://api.srgssr.ch/foo")

    cached = _http._dns_pin_cache.get("api.srgssr.ch")
    assert cached is not None
    assert cached["ips"] == ("1.2.3.4",)
    _http._dns_pin_cache.clear()


def test_the_checked_addresses_keep_the_resolvers_order_once_each(monkeypatch):
    """The order is the order connections try them in; a repeat would be
    tried twice within the one connect timeout."""
    monkeypatch.setattr(
        _http_mod.socket,
        "getaddrinfo",
        lambda *_a, **_kw: [*_fake_addrinfo("192.0.2.2"), *_fake_addrinfo("192.0.2.1"), *_fake_addrinfo("192.0.2.2")],
    )
    assert _http_mod._resolve_and_validate_addrinfo("api.srgssr.ch") == ("192.0.2.2", "192.0.2.1")


async def test_validate_url_safe_skips_dns_when_cache_warm(monkeypatch):
    """SEC-005 (codex review): a TTL-warm cache entry must short-circuit
    _validate_url_safe so a per-request getaddrinfo is NOT issued."""
    from srgssr_mcp import _http

    _http._dns_pin_cache["api.srgssr.ch"] = {
        "ips": ("9.9.9.9",),
        "resolved_at": time.monotonic(),
    }

    call_count = {"n": 0}

    def boom(*_a, **_kw):
        call_count["n"] += 1
        # If the cache short-circuit fails, we DO touch DNS — fail loudly.
        raise AssertionError("getaddrinfo must not be called on a warm cache")

    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", boom)

    _server._validate_url_safe("https://api.srgssr.ch/foo")
    assert call_count["n"] == 0
    _http._dns_pin_cache.clear()


async def test_validate_url_safe_re_resolves_after_ttl(monkeypatch):
    """SEC-005: a stale cache entry (past TTL) must trigger a fresh
    resolution + IP-allowlist re-check on the next validate call."""
    from srgssr_mcp import _http

    # Pre-populate with an entry that is just past its TTL.
    _http._dns_pin_cache["api.srgssr.ch"] = {
        "ips": ("9.9.9.9",),
        "resolved_at": time.monotonic() - _http.DNS_PIN_TTL_SECONDS - 1.0,
    }

    monkeypatch.setattr(
        _http_mod.socket,
        "getaddrinfo",
        lambda *_a, **_kw: _fake_addrinfo("4.4.4.4"),
    )

    _server._validate_url_safe("https://api.srgssr.ch/foo")
    cached = _http._dns_pin_cache.get("api.srgssr.ch")
    assert cached is not None
    assert cached["ips"] == ("4.4.4.4",), "expired entry must be replaced by fresh resolution"
    _http._dns_pin_cache.clear()


# SEC-005: eine Pruefung fuer 27 Anfragen (docs/network-egress.md, «The
# check cache is the pin»). Ohne den Cache pruefte eine Liste ohne
# Buchstabenfilter 27-mal statt einmal; bei einem drosselnden Resolver lief
# das am 21.12.2026 in jedem Aufruf in ein 2-s-Timeout. respx ersetzt den
# Transport, gezaehlt wird hier also nur der Schutz; dass auch die
# Verbindungen nicht neu aufloesen, haelt der Tabellentest darunter fest.
@respx.mock
async def test_a_listing_without_a_letter_filter_checks_the_address_once(monkeypatch):
    """One address check for 27 requests: the lookups the cache saves."""
    lookups = []

    def counting_dns(host, *_a, **_kw):
        lookups.append(host)
        return _fake_addrinfo("63.178.6.210")

    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", counting_dns)
    route = respx.get(VIDEO_SHOWS).mock(return_value=httpx.Response(200, json={"showList": []}))
    await srgssr_video_get_shows(VideoShowsInput(business_unit=BusinessUnit.SRF))
    assert route.call_count == 27
    assert lookups == ["api.srgssr.ch"]


# SEC-005: Die Verbindung geht an die Adresse, die die Pruefung durchgelassen
# hat (gepinnt seit 21.12.2026; vorher loeste httpx den Namen ein zweites Mal
# auf, gemessen 20.12.2026). Der Test haelt die Tabelle in
# docs/network-egress.md fest, Abschnitt «DNS Rebinding (SEC-005)»: Wird er
# rot, gehoert die Doku mitgeaendert. Alles auf Loopback: Die gepruefte Adresse
# ist 127.0.0.1, dort horcht ein lokaler Dienst; die Adresse nach dem Rebinding
# ist 127.0.0.2. Dafuer sperrt die Blocklist hier nur 127.0.0.2 — sonst muesste
# die gepinnte Verbindung eine echte oeffentliche Adresse ansteuern. Der Port in
# der URL fuehrt die Verbindung auf den Horcher; die Pruefung sieht nur den Host.
_CHECKED = "127.0.0.1"
_REBOUND = "127.0.0.2"


def _rebinding_resolver(first: list[str], lookups: list[str]):
    """getaddrinfo for api.srgssr.ch: ``first`` once, from then on _REBOUND."""
    answers = iter([first])
    real = _socket.getaddrinfo

    def resolve(host, port_, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        if name != "api.srgssr.ch":
            return real(host, port_, *args, **kwargs)
        ips = next(answers, [_REBOUND])
        lookups.append(",".join(ips))
        return [
            (_socket.AF_INET6 if ":" in ip else _socket.AF_INET, _socket.SOCK_STREAM, 6, "", (ip, port_ or 0))
            for ip in ips
        ]

    return resolve


async def _listen_on_checked():
    connections: list[bytes] = []

    async def checked_host(reader, writer):
        connections.append(await reader.read(5))
        writer.close()

    listener = await asyncio.start_server(checked_host, _CHECKED, 0)
    return listener, listener.sockets[0].getsockname()[1], connections


@_pytest.mark.parametrize(
    "ttl, checked_before, outcome",
    [(None, True, "checked"), (0.0, True, "guard"), (0.0, False, "connect")],
    ids=["after-a-passed-check", "stale-pin", "race"],
)
async def test_the_connection_uses_the_address_the_check_passed(ttl, checked_before, outcome, monkeypatch):
    lookups: list[str] = []
    listener, port, connections = await _listen_on_checked()
    monkeypatch.setattr(_http_mod, "_BLOCKED_IP_NETWORKS", (ipaddress.ip_network(f"{_REBOUND}/32"),))
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _rebinding_resolver([_CHECKED], lookups))
    if ttl is not None:
        monkeypatch.setattr(_http_mod, "DNS_PIN_TTL_SECONDS", ttl)
    url = f"https://api.srgssr.ch:{port}/polis-api/v2/votations"
    await _http_mod._get_http_client()  # pinned like in the server
    if checked_before:
        _server._validate_url_safe(url)  # passes: the first answer is the checked address
        assert _http_mod._dns_pin_cache["api.srgssr.ch"]["ips"] == (_CHECKED,)
    try:
        with _pytest.raises(httpx.ConnectError if outcome == "checked" else _http_mod.BlockedAddressError):
            await _http_mod._api_get(url)
    finally:
        listener.close()
        await listener.wait_closed()
    if outcome == "checked":
        # Every attempt went to the checked address, none resolved the name again.
        assert connections, "the connection did not go to the checked address"
        assert all(first.startswith(b"\x16\x03") for first in connections)  # a TLS ClientHello each
        assert lookups == [_CHECKED]
    else:
        # Blocked before any connection: by the guard (stale pin) or, in the
        # race, by the connection's own check of the rebound answer.
        assert connections == []
        assert lookups == [_CHECKED, _REBOUND]


async def test_the_connection_tries_every_checked_address_in_turn(monkeypatch):
    """Two checked addresses, the first refuses: the second gets the connection.

    The DNS has moved on by then (rebinding), so a connection that resolved
    again would reach neither.
    """
    lookups: list[str] = []
    listener, port, connections = await _listen_on_checked()
    monkeypatch.setattr(_http_mod, "_BLOCKED_IP_NETWORKS", (ipaddress.ip_network(f"{_REBOUND}/32"),))
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _rebinding_resolver(["::1", _CHECKED], lookups))
    url = f"https://api.srgssr.ch:{port}/polis-api/v2/votations"
    await _http_mod._get_http_client()
    _server._validate_url_safe(url)
    assert _http_mod._dns_pin_cache["api.srgssr.ch"]["ips"] == ("::1", _CHECKED)
    try:
        with _pytest.raises(httpx.ConnectError):
            await _http_mod._api_get(url)
    finally:
        listener.close()
        await listener.wait_closed()
    assert connections, "the second checked address was not tried"
    assert lookups == [f"::1,{_CHECKED}"]


async def test_when_every_checked_address_fails_the_chain_holds_each_attempt(monkeypatch):
    """Like anyio for a name with several addresses: one group, a member each.

    _not_connected reads the group (every attempt must have failed to
    connect); raising only the last attempt would let one stand for all.
    """
    monkeypatch.setattr(_http_mod, "_BLOCKED_IP_NETWORKS", ())
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _rebinding_resolver(["::1", _CHECKED], []))
    url = f"https://api.srgssr.ch:{_free_port()}/polis-api/v2/votations"
    await _http_mod._get_http_client()
    with _pytest.raises(httpx.ConnectError) as caught:
        await _http_mod._api_get(url)
    groups = [link for link in _http_mod._exception_chain(caught.value) if isinstance(link, BaseExceptionGroup)]
    assert len(groups) == 1
    assert len(groups[0].exceptions) == 2
    assert all(isinstance(member, OSError) for member in groups[0].exceptions)


async def test_a_connection_without_a_prior_check_checks_and_pins_for_itself(monkeypatch, caplog):
    """No guard before it (a raw request on the shared client): the connection
    resolves, checks and stores — and the next one uses what it stored, though
    DNS has moved on. A refused connection reads as it did before pinning."""
    lookups: list[str] = []
    monkeypatch.setattr(_http_mod, "_BLOCKED_IP_NETWORKS", (ipaddress.ip_network(f"{_REBOUND}/32"),))
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _rebinding_resolver([_CHECKED], lookups))
    client = await _http_mod._get_http_client()
    url = f"https://api.srgssr.ch:{_free_port()}/"
    for _ in range(2):
        with _pytest.raises(httpx.ConnectError) as caught:
            await client.get(url)
    assert lookups == [_CHECKED]
    assert _http_mod._dns_pin_cache["api.srgssr.ch"]["ips"] == (_CHECKED,)
    msg = _server._handle_error(caught.value)
    assert "(Verbindungsaufbau fehlgeschlagen)" in msg, msg
    assert _connect_failures(caplog)[-1]["cause"] == "connect"


class _RecordingBackend(httpcore.AsyncNetworkBackend):
    """Stands in for httpcore's backend; records what it is asked for."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.calls.append(("tcp", host, port))
        raise httpcore.ConnectError("refused")

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        self.calls.append(("unix", path))

    async def sleep(self, seconds):
        self.calls.append(("sleep", seconds))


async def test_the_pinned_backend_starts_no_attempt_without_time_left():
    inner = _RecordingBackend()
    _http_mod._dns_pin_cache["api.srgssr.ch"] = {"ips": ("192.0.2.1",), "resolved_at": time.monotonic()}
    with _pytest.raises(httpcore.ConnectTimeout):
        await _http_mod._PinnedBackend(inner).connect_tcp("api.srgssr.ch", 443, timeout=0.0)
    assert inner.calls == []


async def test_the_pinned_backend_passes_the_rest_through():
    inner = _RecordingBackend()
    backend = _http_mod._PinnedBackend(inner)
    await backend.connect_unix_socket("/run/x.sock")
    await backend.sleep(0.5)
    assert inner.calls == [("unix", "/run/x.sock"), ("sleep", 0.5)]


# SEC-005, Folge: Mehrere gepruefte Adressen gehen nacheinander, und bis zum
# 21.12.2026 bekam die erste den ganzen Verbindungs-Timeout. Schluckte sie
# Pakete, kam die zweite nie dran (gemessen: 4 s Timeout, ConnectTimeout, 0
# Verbindungen bei der zweiten; vor dem Pinning erreichte anyio sie nach
# 0,30 s). Jetzt bekommt jede Adresse einen gleichen Anteil der Restzeit. Die
# Uhr ist echt: Das Fake-Backend schlaeft seinen Anteil wirklich ab.
class _TimedBackend(httpcore.AsyncNetworkBackend):
    """Silent addresses sleep out their timeout, refused ones fail at once."""

    def __init__(self, silent=(), refused=()) -> None:
        self.silent, self.refused = set(silent), set(refused)
        self.calls: list[tuple[str, float | None]] = []

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.calls.append((host, timeout))
        if host in self.silent:
            await asyncio.sleep(timeout)
            raise httpcore.ConnectTimeout("timed out")
        if host in self.refused:
            raise httpcore.ConnectError("refused")
        return f"stream to {host}"

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise NotImplementedError

    async def sleep(self, seconds):
        raise NotImplementedError


def _pin(*ips: str) -> None:
    _http_mod._dns_pin_cache["api.srgssr.ch"] = {"ips": ips, "resolved_at": time.monotonic()}


async def test_a_silent_first_address_gets_only_its_share_of_the_timeout():
    _pin("192.0.2.1", "192.0.2.2")
    inner = _TimedBackend(silent={"192.0.2.1"})
    started = time.monotonic()
    stream = await _http_mod._PinnedBackend(inner).connect_tcp("api.srgssr.ch", 443, timeout=0.4)
    elapsed = time.monotonic() - started
    assert stream == "stream to 192.0.2.2"
    [(first, first_share), (second, second_share)] = inner.calls
    assert (first, second) == ("192.0.2.1", "192.0.2.2")
    assert 0.15 < first_share <= 0.2, first_share  # half of 0.4, not all of it
    assert 0.1 < second_share <= 0.2, second_share  # what the first left
    assert elapsed < 0.35, elapsed


async def test_what_a_refusal_leaves_passes_on_to_the_next_address():
    _pin("192.0.2.1", "192.0.2.2")
    inner = _TimedBackend(refused={"192.0.2.1"})
    await _http_mod._PinnedBackend(inner).connect_tcp("api.srgssr.ch", 443, timeout=0.4)
    [(_, first_share), (_, second_share)] = inner.calls
    assert first_share <= 0.2
    assert second_share > 0.35, second_share  # not a fixed half: the refusal took no time


async def test_when_every_checked_address_stays_silent_it_is_a_timeout():
    """A ConnectTimeout, as when one address had the whole timeout — not a
    connect failure, which would reach the model as a different cause."""
    _pin("192.0.2.1", "192.0.2.2")
    inner = _TimedBackend(silent={"192.0.2.1", "192.0.2.2"})
    with _pytest.raises(httpcore.ConnectTimeout):
        await _http_mod._PinnedBackend(inner).connect_tcp("api.srgssr.ch", 443, timeout=0.2)
    assert [host for host, _ in inner.calls] == ["192.0.2.1", "192.0.2.2"]


async def test_a_refusal_among_silent_addresses_is_a_connect_failure():
    """A refusal is an answer: no timeout, whatever the others did."""
    _pin("192.0.2.1", "192.0.2.2")
    inner = _TimedBackend(silent={"192.0.2.1"}, refused={"192.0.2.2"})
    with _pytest.raises(httpcore.ConnectError):
        await _http_mod._PinnedBackend(inner).connect_tcp("api.srgssr.ch", 443, timeout=0.2)


def _silent_listener(ip: str, port: int) -> list[_socket.socket]:
    """A listener on ``ip:port`` whose one queue slot is taken: Linux drops
    further SYNs and connect hangs (measured 21.12.2026). Returns the sockets
    to close."""
    hole = _socket.socket()
    hole.bind((ip, port))
    hole.listen(0)
    filler = _socket.create_connection((ip, port), timeout=1)
    probe = _socket.socket()
    probe.settimeout(0.2)
    try:
        with _pytest.raises(TimeoutError):  # the precondition, not the finding
            probe.connect((ip, port))
    finally:
        probe.close()
    return [filler, hole]


@_pytest.mark.skipif(_sys.platform != "linux", reason="silent listener measured on Linux only")
@_pytest.mark.parametrize("next_answers", [True, False], ids=["next-answers", "all-silent"])
async def test_a_checked_address_that_swallows_packets_leaves_time_for_the_next(next_answers, monkeypatch):
    """Real sockets through the shared, pinned client: the first checked
    address swallows packets. The next one is reached within the one timeout;
    if it is silent too, the model reads a timeout, as before."""
    listener, port, connections = await _listen_on_checked()
    silent = ["127.0.0.3"] if next_answers else ["127.0.0.3", "127.0.0.4"]
    sockets = [s for ip in silent for s in _silent_listener(ip, port)]
    order = ["127.0.0.3", _CHECKED if next_answers else "127.0.0.4"]
    monkeypatch.setattr(_http_mod, "_BLOCKED_IP_NETWORKS", ())
    monkeypatch.setattr(_http_mod.socket, "getaddrinfo", _rebinding_resolver(order, []))
    client = await _http_mod._get_http_client()
    started = time.monotonic()
    try:
        with _pytest.raises(httpx.ConnectError if next_answers else httpx.ConnectTimeout) as caught:
            await client.get(f"https://api.srgssr.ch:{port}/", timeout=1.0)
        elapsed = time.monotonic() - started
    finally:
        listener.close()
        await listener.wait_closed()
        for s in sockets:
            s.close()
    if next_answers:
        assert connections and connections[0].startswith(b"\x16\x03")  # a TLS ClientHello
        assert elapsed < 0.9, elapsed  # half the timeout, plus the handshake
    else:
        assert connections == []
        assert "Timeout überschritten" in _server._handle_error(caught.value)


def test_pinning_refuses_a_client_it_cannot_pin():
    """httpx internals moved: no unpinned client goes out (SEC-005)."""
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    with _pytest.raises(RuntimeError, match="SEC-005"):
        _http_mod._pin_direct_connections(client)


async def test_no_shared_client_is_left_behind_when_pinning_fails(monkeypatch):
    def cannot_pin(_client):
        raise RuntimeError("SEC-005: cannot pin")

    monkeypatch.setattr(_http_mod, "_pin_direct_connections", cannot_pin)
    with _pytest.raises(RuntimeError, match="SEC-005"):
        await _http_mod._get_http_client()
    assert _http_mod._http_client is None


async def test_shared_http_client_is_reused_across_calls():
    """SDK-001: _get_http_client() returns the same instance on repeat calls."""
    from srgssr_mcp import _http

    await _http.close_http_client()  # reset state for this test
    try:
        c1 = await _http._get_http_client()
        c2 = await _http._get_http_client()
        assert c1 is c2, "shared client must be reused, not recreated per call"
        assert isinstance(c1, httpx.AsyncClient)
        assert not c1.is_closed
    finally:
        await _http.close_http_client()


async def test_close_http_client_releases_resources():
    """SDK-001: close_http_client() closes the underlying client and clears the slot."""
    from srgssr_mcp import _http

    client = await _http._get_http_client()
    assert _http._http_client is client

    await _http.close_http_client()
    assert _http._http_client is None
    assert client.is_closed

    # A subsequent _get_http_client() call must produce a fresh, open client.
    fresh = await _http._get_http_client()
    assert fresh is not client
    assert not fresh.is_closed
    await _http.close_http_client()
