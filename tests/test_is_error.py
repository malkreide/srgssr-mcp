"""Ein Fehler muss am Protokoll-Flag erkennbar sein, nicht nur im Inhalt.

Die Werkzeuge geben bei einem Fehlschlag ein ``ToolErrorResponse`` zurueck,
mit ``is_error: true`` im Inhalt. Bis 2.x setzte das SDK dazu
``CallToolResult.isError`` auf ``false`` — ein Client, der nur das Flag liest
(eine Shell-Pipeline ueber mcpfs, eine Wiederholungsschleife), hielt die
Fehlermeldung fuer eine Antwort.

Geprueft ueber einen echten ``Client``: nur dort ist ``is_error`` zu sehen.
Die zwei Kontrollen halten die Grenze in beide Richtungen fest — ein Erfolg
bleibt ein Erfolg, und ein Teilfehlschlag im Aggregat bleibt ein Ergebnis.
"""

from __future__ import annotations

import re

import httpx
import respx
from mcp import Client

from srgssr_mcp.server import mcp

POLIS_BASE = "https://api.srgssr.ch/polis-api/v2"
WEATHER_BASE = "https://api.srgssr.ch/srf-meteo/v2"
EPG_BASE = "https://api.srgssr.ch/epg/v3"


@respx.mock
async def test_fehlschlag_kommt_als_fehler_mit_umschlag() -> None:
    respx.get(url__regex=rf"^{re.escape(POLIS_BASE)}/.*").mock(return_value=httpx.Response(400))
    async with Client(mcp) as client:
        result = await client.call_tool("srgssr_polis_get_votations", {"params": {}})

    assert result.is_error is True, "ein 400 ist keine Auskunft ueber Abstimmungen"
    envelope = result.structured_content["result"]
    assert envelope["is_error"] is True
    assert envelope["error_type"] == "HTTPStatusError"
    assert envelope["source"], "die Herkunftsangaben bleiben im Umschlag"


@respx.mock
async def test_erfolg_bleibt_erfolg() -> None:
    """Positivkontrolle: dasselbe Flag, ein Werkzeug, das antwortet."""
    respx.get(f"{WEATHER_BASE}/geolocationNames").mock(
        return_value=httpx.Response(
            200,
            json=[{"id": 1, "name": "Zürich", "province": "ZH", "plz": 8001, "geolocation": {"id": "100001"}}],
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("srgssr_weather_search_location", {"params": {"query": "Zürich"}})

    assert result.is_error is False


@respx.mock
async def test_teilfehlschlag_im_briefing_bleibt_ergebnis() -> None:
    """Fehlt das Wetter, traegt das Programm die Antwort trotzdem."""
    respx.get(f"{WEATHER_BASE}/geolocations").mock(return_value=httpx.Response(400))
    respx.get(url__regex=rf"^{re.escape(WEATHER_BASE)}/forecastpoint/.*").mock(return_value=httpx.Response(400))
    respx.get(url__regex=rf"^{re.escape(EPG_BASE)}/.*").mock(
        return_value=httpx.Response(200, json={"programList": [{"startTime": "19:30", "title": "Tagesschau"}]})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "srgssr_daily_briefing",
            {
                "params": {
                    "business_unit": "srf",
                    "channel_id": "srf-1",
                    "date": "2026-04-30",
                    "latitude": 47.3769,
                    "longitude": 8.5417,
                }
            },
        )

    assert result.is_error is False
    payload = result.structured_content
    payload = payload.get("result", payload)
    assert payload["weather"]["is_error"] is True
    assert payload["epg"]["programs"][0]["title"] == "Tagesschau"
