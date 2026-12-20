#!/usr/bin/env python3
"""Was hat der geplante Live-Lauf festgestellt — clear, finding oder unknown?

WARUM DAS EIN SKRIPT IST UND KEIN YAML-BLOCK
--------------------------------------------
`if: failure()` kennt zwei Antworten: rot und nicht rot. Ein Live-Lauf hat
drei, und die dritte ist die, die zaehlt:

  clear    Die Suite ist gelaufen und war gruen.
  finding  Die Suite ist gelaufen und etwas ist gefallen.
  unknown  Die Suite ist NICHT gelaufen — und niemand weiss, ob der Vertrag
           mit der Quelle noch haelt.

Ein gescheitertes `pip install`, ein Timeout, eine umbenannte Marke: alles
`unknown`, alles sieht unter `if: failure()` aus wie ein gebrochener Vertrag.
Und ein Lauf, in dem jeder Test uebersprungen wurde, sieht unter jedem
Exit-Code-Check aus wie Erfolg.

Diese Einordnung entscheidet, ob ein Issue aufgeht oder zugeht. Sie in einen
`run:`-Block zu schreiben hiesse, den einzigen Teil des Workflows, der etwas
behauptet, an die einzige Stelle zu legen, an der ihn niemand testen kann.
Deshalb steht sie hier, neben ihrem Test.

DER UEBERSPRUNGENE LAUF
-----------------------
Gemessen am 7.8.2026 an `swiss-transport-mcp`: Ohne `TRANSPORT_API_KEY`
ueberspringt die Live-Suite alle sechs Tests, und pytest endet mit 0. Ein
woechentlicher Job haette gemeldet: gruen. Geprueft haette er nichts — und ein
offenes Issue haette er zugemacht, mit einem Vergleich, den es nie gab.

`tests - skipped == 0` ist deshalb `unknown` und nicht `clear`. Ein Secret, das
niemand gesetzt hat, ist kein gruener Vertrag mit der Quelle; es ist gar keiner.

DIE QUELLE IST DAS JUNIT-XML, NICHT DER EXIT-CODE
-------------------------------------------------
Der Exit-Code von pytest sagt 0 fuer «alles gruen» und fuer «alles
uebersprungen» dasselbe. Das XML zaehlt Tests, Fehler, Fehlschlaege und
Uebersprungene getrennt, also wird es gelesen. Fehlt es, ist pytest gar nicht
bis zum Schreiben gekommen — auch das ist `unknown`, und zwar mit Grund.

WENN PYTEST NIE GESTARTET WURDE, IST DER EXIT-CODE EINE ERFINDUNG
-----------------------------------------------------------------
Bricht der Workflow ab, bevor er pytest aufruft — etwa weil ein Secret fehlt —,
dann hat er keinen Exit-Code zu melden. Wer an dieser Stelle einen erfindet,
schickt den Leser hinter einer Ursache her, die es nicht gibt: In
`swiss-ip-mcp` stand dort `--pytest-exit 127`, und diese Einordnung machte
daraus «pytest ist nicht bis zum Schreiben gekommen (Exit 127)» — 127 heisst
«command not found», also die Suche nach einem fehlenden Binary, wo in
Wahrheit nie ein Aufruf stattgefunden hatte.

Deshalb `--not-started`: Wer pytest nicht startet, sagt selbst warum, und diese
Einordnung reicht den Grund durch, statt einen zu konstruieren. Sie sieht dann
auch nicht ins XML — ein liegengebliebener Report aus einem frueheren Schritt
belegt nichts ueber einen Lauf, der nicht stattgefunden hat.

EIN FINDING SAGT, WAS GEFALLEN IST — UND OB DIE QUELLE UEBERHAUPT ANTWORTETE
-------------------------------------------------------------------------
Vom 9.10.2026 an fielen jede Nacht dieselben drei Polis-Tests, jedes Mal mit
HTTP 503 vom Gateway. Das Issue hiess «possible API schema drift», und fuenf
rote Naechte lang (9.–13.10.) sagten die Kommentare darunter nur «Still
failing». Dass die Quelle gar nicht geantwortet hatte — und zwar nur Polis —,
stand allein im Log.

Ein Schema laesst sich nur an einer Antwort pruefen. Meldet das Gateway 502,
503 oder 504, kam keine, und der Lauf sagt ueber das Schema nichts. Dasselbe
gilt fuer einen Timeout: Vom 14.12.2026 an hingen die Video-Abfragen jedes Mal
das ganze Zeitbudget lang, und im Issue stand dafuer «ohne HTTP-Status» — die
Lesart einer gefallenen Zusicherung. Der Lauf
bleibt trotzdem ein `finding`: ein Werkzeug, das seit Tagen nicht antwortet, gehoert
ins Issue. Aber der Grund nennt jetzt die gefallenen Tests und ihren Status,
damit das Issue selbst sagt, was ein Blick ins Log sonst erst zeigen muss.

Den Status liest diese Einordnung aus der `message` des Testfalls. Dort steht
er nur, weil `tests/test_live.py` die Meldung des Werkzeugs als Text
uebergibt (`_describe`) — ein Objekt kuerzt pytest ohne `-v` auf 240 Zeichen,
und der Schnitt fiel genau vor den Status.

Aufruf:
    python scripts/classify_live_run.py live-report.xml
    python scripts/classify_live_run.py live-report.xml --pytest-exit 1
    python scripts/classify_live_run.py live-report.xml --not-started "kein Secret"

Gibt `state=...` und `reason=...` auf stdout aus und haengt beides an
`$GITHUB_OUTPUT` an, wenn die Variable gesetzt ist. Der Exit-Code ist immer 0:
Ueber rot oder gruen entscheidet der Workflow, nicht dieser Reporter.
"""

from __future__ import annotations

import argparse
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

CLEAR = "clear"
FINDING = "finding"
UNKNOWN = "unknown"

# Das Werkzeug nennt den Status vorn in seiner Meldung: «Fehler 404: …»,
# «Fehler 503: …», «API-Fehler 500: …» (srgssr_mcp._http._handle_error).
_STATUS = re.compile(r"\bFehler (\d{3})\b")

# Das Gateway hat geantwortet, der Dienst dahinter nicht. Dieselbe Menge wie
# `srgssr_mcp._http.UPSTREAM_UNAVAILABLE_STATUSES`; das Skript bleibt bei der
# Standardbibliothek, der Test haelt beide gegeneinander.
UNREACHABLE = frozenset({502, 503, 504})

# Die Quelle hat innerhalb des Zeitbudgets gar nicht geantwortet. Ein Timeout
# hat keinen Status, und «ohne HTTP-Status» hiess bis dahin: eine Zusicherung
# ist gefallen, also womoeglich eine Drift. Vom 14.12.2026 an standen die
# haengenden Video- und Audio-Abfragen genau so im Issue. Erkannt wird die
# Meldung des Werkzeugs (`_handle_error`); der Test haelt beide gegeneinander.
TIMEOUT = "Timeout"
_TIMEOUT = re.compile(r"\bTimeout überschritten\b")

# Die Quelle hat geantwortet, aber nicht mit JSON. Am 29.11.2026 kam
# `polis-api/v2/cases` mit HTTP 200 und einem Rumpf, der kein JSON war; im
# Issue stand «ohne HTTP-Status». Bewusst nicht in der Sammelzeile «ueber das
# Schema sagt dieser Lauf nichts»: Eine Antwort, die kein JSON ist, kann auch
# eine geaenderte Schnittstelle sein — den Rumpf zeigt das Log
# (`upstream_non_json`).
NON_JSON = "kein JSON"
_NON_JSON = re.compile(r"\bHTTP (\d{3}) geantwortet, aber nicht mit lesbaren Daten \(kein JSON\)")

# Der Name `api.srgssr.ch` liess sich nicht aufloesen, es ging keine Anfrage
# hinaus. Bis zum 18.12.2026 hiess das «Konfigurationsfehler: SSRF blocked:
# cannot resolve host …» und waere hier «ohne HTTP-Status» geworden. Bewusst
# nicht «Quelle nicht erreichbar»: Ob die Quelle steht, weiss der Lauf nicht —
# gescheitert ist die Namensaufloesung auf dem Runner. Erkannt wird die
# Meldung des Werkzeugs (`_handle_error`); der Test haelt beide gegeneinander.
DNS = "Namensaufloesung"
_DNS = re.compile(r"\(Namensauflösung fehlgeschlagen\)")

# Die Verbindung kam nicht zustande — abgewiesen, abgebrochen oder TLS. Bis zum
# 20.12.2026 hiess das «Unerwarteter Fehler … (Typ: ConnectError)» und waere
# hier «ohne HTTP-Status» geworden, also eine moegliche Drift. Wie bei DNS
# bewusst nicht «Quelle nicht erreichbar»: Es kam keine Statusantwort, und ob
# die Stoerung bei SRG SSR liegt oder auf dem Weg dorthin, weiss der Lauf
# nicht. TLS steht getrennt, weil es nicht von selbst vergeht.
CONNECT = "Verbindungsaufbau"
_CONNECT = re.compile(r"\(Verbindungsaufbau fehlgeschlagen\)")
TLS = "TLS-Aufbau"
_TLS = re.compile(r"\(TLS-Aufbau fehlgeschlagen\)")

# Keine Anfrage ist hinausgegangen: Die Art traegt die Ursache, das Label sagt
# fuer alle dasselbe.
NOT_SENT = (DNS, CONNECT, TLS)

# Die Verbindung stand, dann kam keine vollstaendige Antwort: aufgelegt mitten
# im Austausch. Bis zum 20.12.2026 hiess das
# «Unerwarteter Fehler … (Typ: RemoteProtocolError)» bzw. «ReadError» und waere
# hier «ohne HTTP-Status» geworden. Bewusst nicht unter NOT_SENT: Die Anfrage
# kann hinausgegangen sein. Und nicht «Quelle nicht erreichbar»: Wer aufgelegt
# hat, SRG SSR oder etwas dazwischen, sieht der Lauf nicht.
INCOMPLETE = "Antwort unvollstaendig"
_INCOMPLETE = re.compile(r"\(Antwort unvollständig\)")

# Es kam etwas zurueck, aber kein HTTP, das sich lesen laesst. Bis zum
# 20.12.2026 lief das unter INCOMPLETE mit. Auch hier sagt der Lauf nichts
# ueber das Schema, und nicht, wer es geschickt hat; die Anfrage ist aber
# hinausgegangen, also nicht unter NOT_SENT.
NOT_HTTP = "Antwort kein HTTP"
_NOT_HTTP = re.compile(r"\(Antwort kein HTTP\)")


Kind = int | str | tuple[str, int] | None


def _failed_cases(suites: list[ET.Element]) -> list[tuple[str, Kind]]:
    """(Testname, Art) je gefallenem Testfall.

    Die Art ist ein HTTP-Status, `TIMEOUT`, `DNS`, `CONNECT`, `TLS`,
    `INCOMPLETE`, `NOT_HTTP`, `(NON_JSON, Status)` oder None.

    Gelesen wird nur das `message`-Attribut, nicht der Traceback: Dort steht
    auch der Quelltext des Tests, und ein Kommentar mit «Fehler 404» darin
    wuerde als Status gelesen.
    """
    cases = []
    for s in suites:
        for case in s.iter("testcase"):
            for child in case:
                if child.tag in ("failure", "error"):
                    message = child.get("message") or ""
                    match = _STATUS.search(message)
                    non_json = _NON_JSON.search(message)
                    if match:
                        kind: Kind = int(match.group(1))
                    elif non_json:
                        kind = (NON_JSON, int(non_json.group(1)))
                    elif _TIMEOUT.search(message):
                        kind = TIMEOUT
                    elif _DNS.search(message):
                        kind = DNS
                    elif _CONNECT.search(message):
                        kind = CONNECT
                    elif _TLS.search(message):
                        kind = TLS
                    elif _INCOMPLETE.search(message):
                        kind = INCOMPLETE
                    elif _NOT_HTTP.search(message):
                        kind = NOT_HTTP
                    else:
                        kind = None
                    cases.append((case.get("name") or "?", kind))
                    break
    return cases


def _describe_failures(cases: list[tuple[str, Kind]]) -> str:
    """Was gefallen ist, in einer Zeile — mit der Frage, ob die Quelle antwortete."""
    kinds = {kind for _, kind in cases}
    if kinds <= UNREACHABLE | {TIMEOUT, INCOMPLETE, NOT_HTTP, *NOT_SENT}:
        parts = []
        codes = sorted(k for k in kinds if k not in (TIMEOUT, INCOMPLETE, NOT_HTTP, *NOT_SENT))
        if codes:
            parts.append(f"Quelle nicht erreichbar (HTTP {'/'.join(str(c) for c in codes)})")
        if TIMEOUT in kinds:
            parts.append("keine Antwort im Zeitbudget (Timeout)")
        if INCOMPLETE in kinds:
            parts.append("keine vollstaendige Antwort")
        if NOT_HTTP in kinds:
            parts.append("keine Antwort in HTTP")
        parts.extend(f"keine Anfrage gesendet ({k} fehlgeschlagen)" for k in NOT_SENT if k in kinds)
        names = ", ".join(name for name, _ in cases)
        return f" — {' bzw. '.join(parts)}, ueber das Schema sagt dieser Lauf nichts: {names}"

    def label(kind: Kind) -> str:
        if kind is None:
            return "ohne HTTP-Status"
        if isinstance(kind, tuple):
            return f"HTTP {kind[1]}, Antwort {kind[0]}"
        if kind == TIMEOUT:
            return "Timeout, keine Antwort im Zeitbudget"
        if kind in NOT_SENT:
            return f"{kind} fehlgeschlagen, keine Anfrage gesendet"
        if kind == INCOMPLETE:
            return INCOMPLETE
        if kind == NOT_HTTP:
            return NOT_HTTP
        if kind in UNREACHABLE:
            return f"HTTP {kind}, Quelle nicht erreichbar"
        return f"HTTP {kind}"

    return ": " + ", ".join(f"{name} ({label(kind)})" for name, kind in cases)


def classify(
    report: Path,
    pytest_exit: int | None = None,
    not_started: str | None = None,
) -> tuple[str, str]:
    """(state, reason) aus einem JUnit-XML und optional dem pytest-Exit-Code.

    `not_started` schlaegt alles andere: Wurde pytest nie aufgerufen, sagt
    weder der Report noch ein Exit-Code etwas ueber den Lauf.
    """
    if not_started:
        return UNKNOWN, not_started
    if not report.is_file():
        return (
            UNKNOWN,
            f"kein Report unter {report} — pytest ist nicht bis zum Schreiben "
            "gekommen" + (f" (Exit {pytest_exit})" if pytest_exit is not None else ""),
        )
    try:
        root = ET.parse(report).getroot()
    except (ET.ParseError, OSError) as exc:
        return UNKNOWN, f"{report} ist nicht lesbar: {exc}"

    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        return UNKNOWN, f"{report} enthaelt keine testsuite"

    def total(attr: str) -> int:
        return sum(int(s.get(attr) or 0) for s in suites)

    tests, failures, errors, skipped = (
        total("tests"),
        total("failures"),
        total("errors"),
        total("skipped"),
    )

    if failures or errors:
        reason = f"{failures} Fehlschlag/Fehlschlaege und {errors} Fehler von {tests} Test(s)"
        # Ohne einzelne Testfaelle im Report bleibt es bei den Zahlen — eine
        # leere Liste waere sonst «alle nicht erreichbar», weil nichts dagegen
        # spricht.
        cases = _failed_cases(suites)
        return FINDING, reason + (_describe_failures(cases) if cases else "")
    if tests == 0:
        return (
            UNKNOWN,
            "null Tests eingesammelt — die Marke oder die Dateien haben sich "
            "bewegt, und ein Erfolg ohne Test ist kein Erfolg",
        )
    if tests - skipped == 0:
        return (
            UNKNOWN,
            f"alle {tests} Test(s) uebersprungen — meist ein fehlendes Secret oder "
            "eine nicht erfuellte Vorbedingung. Geprueft wurde nichts",
        )
    return CLEAR, f"{tests - skipped} von {tests} Test(s) ausgefuehrt, alle gruen"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="classify_live_run")
    ap.add_argument("report", type=Path, help="Pfad zum JUnit-XML von pytest")
    ap.add_argument("--pytest-exit", type=int, default=None)
    ap.add_argument(
        "--not-started",
        default=None,
        help="Grund, warum pytest gar nicht erst aufgerufen wurde. Setzt `unknown`.",
    )
    args = ap.parse_args(argv)

    state, reason = classify(args.report, args.pytest_exit, args.not_started)
    print(f"state={state}")
    print(f"reason={reason}")

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        # Zeilenumbruch raus, bevor der Grund in `$GITHUB_OUTPUT` geht: Die
        # `key=value`-Form endet an der ersten neuen Zeile, und was danach
        # steht, liest der Runner als naechstes Output. Ein Grund aus einer
        # Parser-Meldung oder aus `--not-started` koennte so ein `state=clear`
        # nachschieben und den roten Lauf gruen faerben.
        flat = " ".join(reason.split())
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"state={state}\n")
            fh.write(f"reason={flat}\n")
    # Immer 0: Ueber rot oder gruen entscheidet der Workflow.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
