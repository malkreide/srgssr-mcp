# Änderungsprotokoll / Changelog

Alle wesentlichen Änderungen werden in dieser Datei dokumentiert.
Das Format basiert auf [Keep a Changelog](https://keepachangelog.com/de/1.0.0/).

## [Unreleased]

## [2.3.0] - 2026-12-21

Minor statt Patch, weil Aufrufer Fehler jetzt anders sehen: Meldungen, die
ihre Ursache nennen statt «Konfigurationsfehler» oder «Unerwarteter Fehler»,
und keine Wiederholungen mehr fuer Antworten, die beim naechsten Versuch
gleich ausfielen. Dazu kommt `httpcore` als direkte Abhaengigkeit (ab 1.0.9,
unter 2). Werkzeuge, Parameter und Ausgabeschemata sind unveraendert.

Zu SEC-005 stehen unter «Geändert» vier Eintraege in der Reihenfolge, in der
sie entstanden. Die ersten beiden beschreiben Zwischenstaende, die nie
veroeffentlicht wurden: das offene Fenster zwischen Pruefung und Verbindung,
dann den Pruef-Cache als akzeptiertes Restrisiko. In diesem Release geht die
Verbindung an die gepruefte Adresse, und jede gepruefte Adresse bekommt ihren
Anteil am Timeout; der letzte Eintrag, die Untergrenze von `httpcore`,
gehoert dazu.

### Behoben

- **Eine Antwort ohne JSON heisst nicht mehr «Konfigurationsfehler».** Am
  29.11.2026 antwortete `polis-api/v2/cases` mit HTTP 200 und einem Rumpf, der
  kein JSON war. `json.JSONDecodeError` ist ein `ValueError`, und so meldeten
  alle drei Polis-Werkzeuge «Konfigurationsfehler: Expecting value: line 1
  column 1 (char 0)» — eine falsche Ursache, in den Worten des Parsers.
  - Neuer Fehlertyp `NonJsonResponseError` (bewusst kein `ValueError`) fuer
    Werkzeug-Abfragen und den Token-Endpunkt. Die Meldung nennt den Status
    («SRG SSR hat mit HTTP 200 geantwortet, aber nicht mit lesbaren Daten»),
    nie den Parsertext.
  - Der Anfang des Rumpfs geht ins Log (`upstream_non_json`, mit URL, Status
    und Content-Type): Er unterscheidet eine Wartungsseite von einer leeren
    Antwort, und am 29.11. stand er in keiner Zeile. Ausgenommen ist der
    Token-Endpunkt — auch eine Antwort ohne JSON kann dort ein gueltiges
    Token tragen, und das Log des Live-Laufs ist oeffentlich.
  - `scripts/classify_live_run.py` schreibt dafuer «HTTP 200, Antwort kein
    JSON» statt «ohne HTTP-Status» — bewusst ohne die Entwarnung «ueber das
    Schema sagt dieser Lauf nichts», denn kein JSON kann auch eine geaenderte
    Schnittstelle sein.
  - Echte Konfigurationsfehler (fehlende Zugangsdaten, SSRF-Schutz,
    Gateway-Umleitung) heissen weiterhin «Konfigurationsfehler».

- **Eingabe- und Datenfehler der Werkzeuge heissen nicht mehr
  «Konfigurationsfehler».** Die Werkzeuge warfen fuer ihre eigenen Befunde
  einen `ValueError`, und `_handle_error` liest jeden `ValueError` als
  Konfigurationsfehler. Ein Tippfehler im Kantonskuerzel kam so als
  «Konfigurationsfehler: Kanton 'XX' nicht gefunden» zurueck — als lege es
  an den Zugangsdaten.
  - `InputError` → «Eingabefehler: …»: unbekanntes Kantonskuerzel (Polis),
    Koordinaten ohne Standort (SRF Meteo).
  - `SourceDataError` → «Datenfehler: …»: Abstimmungstage, deren Datumsfeld
    sich nicht lesen laesst (Polis).
  - Beide bewusst keine `ValueError`. Der Meldungstext dahinter ist
    unveraendert; `error_type` heisst jetzt `InputError` bzw.
    `SourceDataError` statt `ValueError`.

- **Ein DNS-Ausfall heisst nicht mehr «Konfigurationsfehler» und reicht
  keinen Socket-Text mehr durch.** Der SSRF-Schutz loest den Host vor jeder
  Anfrage auf und warf bei einem Fehlschlag einen `ValueError`. So kam ein
  Netzwerkproblem als «Konfigurationsfehler: SSRF blocked: cannot resolve
  host 'api.srgssr.ch' ([Errno -2] Name or service not known)» beim Modell an
  — falsche Ursache, im Wortlaut des Sockets, und das, obwohl der Docstring
  von `_validate_url_safe`, der OBS-002-Kommentar in `_handle_error` und
  beide READMEs zusicherten, Netz-Details gelangten nicht zum Client. Kein
  gemessener Vorfall: gefunden beim Trennen der Fehlerarten, bestaetigt am
  18.12.2026 mit einem Unit-Test, bevor etwas geaendert wurde.
  - Neuer Fehlertyp `NameResolutionError` (bewusst kein `ValueError`), auch
    fuer den defensiven Fall einer leeren Aufloesung. Die Meldung: «Fehler:
    Der Server von SRG SSR ist von hier aus nicht erreichbar
    (Namensauflösung fehlgeschlagen). An der Anfrage liegt es nicht, andere
    Parameter ändern daran nichts. Später erneut versuchen.» Kein
    Socket-Text, keine errno — und bewusst nicht «SRG SSR meldet …» wie beim
    503: Es ging keine Anfrage hinaus, SRG SSR hat nichts gesagt.
  - Errno und Text des Resolvers gehen ins Log (`dns_resolution_failed`);
    der `socket.gaierror` bleibt als `__cause__` erhalten.
  - **Nicht wiederholt, und das ist entschieden.** Die Aufloesung ist ein
    synchrones `getaddrinfo` im Event-Loop, sie laeuft vor dem Zeitbudget,
    und die Werkzeuge faechern auf: Ein `srgssr_video_get_shows` ohne
    Buchstabenfilter loeste am 18.12.2026 gegen einen scheiternden
    Resolver-Stub 27-mal nacheinander auf, jedes Mal den Loop blockierend.
    Eine Wiederholungsleiter haette das vervierfacht. Begruendung im
    Docstring von `_request_with_retry`, festgehalten von
    `test_a_dns_failure_is_not_retried`.
  - Echte SSRF-Abweisungen (falsches Schema, Host ausserhalb der Allowlist,
    private IP) heissen weiterhin «Konfigurationsfehler». Dass die
    IP-Blocklist dabei die aufgeloeste Adresse durchreichte, stand danach
    zuerst nur im Docstring; behoben im naechsten Eintrag.
  - `scripts/classify_live_run.py` schreibt fuer einen solchen Lauf «keine
    Anfrage gesendet (Namensaufloesung fehlgeschlagen)» statt «ohne
    HTTP-Status» — und bewusst nicht «Quelle nicht erreichbar»: Ob die
    Quelle steht, weiss ein Lauf nicht, dessen Runner den Namen nicht
    aufloesen konnte.

- **Eine SSRF-Abweisung wegen einer nicht oeffentlichen Adresse nennt dem
  Modell die Adresse nicht mehr.** Loeste `api.srgssr.ch` auf eine private,
  Loopback-, Link-Local- oder andere gesperrte Adresse auf, bekam das Modell
  «Konfigurationsfehler: SSRF blocked: host 'api.srgssr.ch' resolves to
  10.20.30.40 which is in blocked range 10.0.0.0/8» — interne Adressierung,
  etwa aus einem Split-Horizon-DNS, an das LLM weitergegeben, entgegen der
  Zusicherung von OBS-002. Kein gemessener Vorfall: bestaetigt am
  18.12.2026 mit einem Unit-Test fuer IPv4, die Metadaten-Adresse und IPv6,
  bevor etwas geaendert wurde.
  - Neuer Fehlertyp `BlockedAddressError`, bewusst **doch** ein
    `ValueError`: Es ist eine echte SSRF-Abweisung und heisst weiterhin
    «Konfigurationsfehler». `error_type` heisst jetzt `BlockedAddressError`.
  - Die Meldung: «Konfigurationsfehler: Der SSRF-Schutz hat die Anfrage
    gestoppt — api.srgssr.ch löst hier auf eine nicht öffentliche Adresse
    auf. Das liegt an der Netz- oder DNS-Umgebung dieses Servers, nicht an
    der Anfrage; andere Parameter ändern daran nichts. Adresse und
    gesperrter Bereich stehen im Server-Log (ssrf_blocked_address).» Ohne
    «spaeter erneut»: Das ist keine voruebergehende Stoerung. Ein
    Split-Horizon-Resolver antwortet jedes Mal gleich, und einen
    Rebinding-Angriff soll kein Wiederholungsrat ausloten.
  - Adresse und Bereich gehen ins Log (`ssrf_blocked_address`, Stufe
    `error`), und zwar am Schutz selbst: Video- und Audio-Listen ohne
    Buchstabenfilter protokollieren bei ihrem Fan-out nur den Fehlertyp —
    ohne diese Zeile staende die Adresse nach der Maskierung in keinem Log.
  - Der Text der Exception bleibt unveraendert, die bestehenden Tests des
    Schutzes halten ihn fest. Schema- und Allowlist-Abweisungen reichen ihren
    Text weiter durch: Er enthaelt nur Schema und Host der URL und die
    Allowlist, alles im Modul festgelegt und im README oeffentlich.

- **Ein gescheiterter Verbindungsaufbau heisst nicht mehr «Unerwarteter
  Fehler».** Scheiterte die Verbindung erst in httpx, bekam das Modell
  «Unerwarteter Fehler. Details siehe Server-Log (Typ: ConnectError).» — eine
  Meldung ohne Ursache, fuer einen Fehler, dessen Ursache bekannt ist. Am
  deutlichsten beim DNS: Ist der Pin-Cache des SSRF-Schutzes warm, loest
  nicht der Schutz auf, sondern httpx, und derselbe Ausfall hiess je nach
  Alter des Caches einmal «Namensauflösung fehlgeschlagen» und einmal
  «Unerwarteter Fehler». Kein gemessener Vorfall: Was unter
  `httpx.ConnectError` steckt, wurde am 20.12.2026 mit echten Verbindungen
  gemessen und mit Unit-Tests bestaetigt, bevor etwas geaendert wurde.
  - `_handle_error` hat einen Zweig fuer `httpx.ConnectError` und liest die
    Ursache aus der Exception-Kette:
    - `socket.gaierror` → dieselbe Meldung wie beim Schutz, Wort fuer Wort.
    - `ssl.SSLError` (Zertifikat nicht akzeptiert, Gegenstelle spricht kein
      TLS) → «Fehler: Die Verbindung zu SRG SSR kam nicht zustande
      (TLS-Aufbau fehlgeschlagen) — …», **ohne** «spaeter erneut»: Ein
      Zertifikat, das nicht akzeptiert wird, ist es einen Moment spaeter
      immer noch.
    - alles andere (abgewiesen, zurueckgesetzt, Handshake abgebrochen) →
      «Fehler: Die Verbindung zu SRG SSR kam nicht zustande
      (Verbindungsaufbau fehlgeschlagen). An der Anfrage liegt es nicht,
      andere Parameter ändern daran nichts. Später erneut versuchen.»
  - `ssl.SSLEOFError` zaehlt bewusst nicht als TLS-Befund. Es ist zwar ein
    `SSLError`, sagt aber nur, dass die Gegenstelle mitten im Handshake
    aufgelegt hat; mit RST statt FIN kommt dasselbe Ereignis als
    `ConnectionResetError` an (beides gemessen).
  - Die Ursache haengt in allen vier gemessenen Ketten (DNS, abgewiesen,
    TLS, abgebrochener Handshake) nur als `__context__` an httpcores
    `ConnectError`: Dessen Verbindungspool wirft mit `raise exc from None`
    neu und loescht damit `__cause__`. Die Kette folgt deshalb beidem; wer
    nur `__cause__` liest, erkennt keinen einzigen Fall.
  - Socket- bzw. SSL-Text gehen ins Log (`upstream_connect_failed`, mit
    Ursache und Typ der innersten Exception), nicht zum Modell — wie OBS-002
    es verlangt.
  - `scripts/classify_live_run.py` schreibt dafuer «keine Anfrage gesendet
    (Verbindungsaufbau fehlgeschlagen)» bzw. «(TLS-Aufbau fehlgeschlagen)»
    statt «ohne HTTP-Status», mit «ueber das Schema sagt dieser Lauf
    nichts». Ein DNS-Ausfall in httpx steht dort jetzt wie einer im Schutz.
  - Ein TLS-Fehler wurde dabei zunaechst weiter wie jeder Netzwerkfehler
    wiederholt, obwohl er nicht von selbst vergeht; geaendert im Eintrag zu
    den TLS-Wiederholungen unter «Geändert». Offen bleibt ein
    `httpx.ProxyError` — ein Proxy, der den Tunnel verweigert, am 20.12.2026
    hinter dem Agent-Proxy gemessen —, der weiter auf «Unerwarteter Fehler»
    fiel; behoben im naechsten Eintrag.

- **Ein Proxy, der den Tunnel nicht aufbaut, heisst nicht mehr «Unerwarteter
  Fehler».** Der Client folgt `HTTPS_PROXY`, in einem Firmennetz also dem
  Firmenproxy. Verlangte der eine Anmeldung oder liess `api.srgssr.ch` nicht
  durch, bekam das Modell «Unerwarteter Fehler. Details siehe Server-Log
  (Typ: ProxyError).» — und der Server fragte viermal nach. Kein gemessener
  Vorfall: gemessen am 20.12.2026 mit einem lokalen Proxy, der `CONNECT` mit
  407, 403, 429 oder 502 beantwortet, und hinter dem Agent-Proxy dieser
  Umgebung, der einen unaufloesbaren Namen mit `ProxyError('502 Bad
  Gateway')` beantwortet.
  - httpx traegt die Antwort des Proxys nur als Text «<Status> <Reason>»
    (httpcore 1.0.9 formatiert `"%d %s"`); `_proxy_status` liest den Status
    daraus. Das Modell bekommt den Status, nie den Reason-Text des Proxys:
    Der steht im Log (`upstream_proxy_failed`).
  - 407 → «Konfigurationsfehler: Der Proxy dieses Servers verlangt eine
    Anmeldung (Proxy-Antwort 407); die Anfrage hat SRG SSR nicht erreicht.
    …», ohne Wiederholungsrat. Andere 4xx ausser 429 → «… hat die
    Verbindung zu SRG SSR abgelehnt (Proxy-Antwort 403) …», ebenso. 5xx und
    429 → «Fehler: Der Proxy dieses Servers hat keine Verbindung zu SRG SSR
    aufgebaut (Proxy-Antwort 502) … Später erneut versuchen.»
  - Bewusst nie «Fehler 502»: `scripts/classify_live_run.py` liest «Fehler
    NNN» als Status von SRG SSR und schriebe «Quelle nicht erreichbar» — die
    Quelle beschuldigt fuer eine Antwort des Proxys davor. Eine eigene Art
    bekommt der Klassifizierer nicht: Der Live-Lauf laeuft auf
    `ubuntu-latest` ohne Proxy.
  - Nicht wiederholt wird ein 4xx des Proxys ausser 429, nach derselben
    Regel wie ein 4xx der Quelle. Vorher gemessen, mit echten Wartezeiten:
    4 CONNECTs und 10,8 bis 19,3 s je Aufruf fuer 407 und 403. Die Meldung
    sagt, ein sofortiger neuer Versuch aendere nichts, und der Server haelt
    sich vom ersten Tag an daran — beim TLS holte das erst der Eintrag unter
    «Geändert» nach.
  - Ein Proxy, der ohne Antwort auflegt, kam als `RemoteProtocolError` und
    fiel weiter auf «Unerwarteter Fehler»; behoben im naechsten Eintrag.
    Ein nicht erreichbarer Proxy kam als `ConnectError` mit der Adresse des
    Proxys und hiess «Die Verbindung zu SRG SSR kam nicht zustande» —
    gemessen am 20.12.2026; behoben im Eintrag zum nicht erreichbaren Proxy
    weiter unten.

- **Eine abgebrochene Antwort heisst nicht mehr «Unerwarteter Fehler».**
  Stand die Verbindung und kam dann keine vollstaendige Antwort, bekam das
  Modell «Unerwarteter Fehler. Details siehe Server-Log (Typ:
  RemoteProtocolError).» — oder «(Typ: ReadError)», je nachdem, wie die
  Gegenseite aufgelegt hatte. Kein gemessener Vorfall: gemessen am
  20.12.2026 mit lokalen Gegenstellen, im Klartext an der Quelle vor der
  Antwort, mitten im Rumpf (`Content-Length` und chunked) und am Proxy beim
  `CONNECT`; ueber TLS vor der Antwort und mitten im Rumpf (`Content-Length`).
  - **Dasselbe Ereignis, zwei Typen.** Legt die Gegenseite mit FIN auf,
    meldet httpx `RemoteProtocolError` («Server disconnected without sending
    a response.», «peer closed connection without sending complete message
    body …»); mit RST `ReadError` mit `ConnectionResetError` darunter. Das
    gilt in jedem gemessenen Fall, ueber TLS genauso. Wer nur
    `RemoteProtocolError` abbildet, gibt demselben Ausfall je nach Art des
    Verbindungsabbaus eine klare Meldung oder «Unerwarteter Fehler». Beide
    Typen werden deshalb abgebildet — wie schon `SSLEOFError` und
    `ConnectionResetError` im Eintrag zum Verbindungsaufbau.
  - Die Meldung: «Fehler: Auf die Anfrage an SRG SSR kam keine
    vollständige Antwort (Antwort unvollständig) — die Verbindung endete
    mitten im Austausch. Wer aufgelegt hat, SRG SSR oder ein Netzelement
    dazwischen, ist von hier aus nicht zu sehen. … Später erneut
    versuchen.» Typ und Text der innersten Exception stehen im Log
    (`upstream_response_incomplete`). Eine Antwort, die gar kein HTTP ist,
    lief hier zuerst mit; sie hat inzwischen eine eigene Meldung (unter
    «Geändert»).
  - Bewusst nicht «keine Anfrage gesendet»: Die Anfrage kann hinausgegangen
    sein. Und nicht «SRG SSR hat …»: Wer aufgelegt hat, sagt der Fehler
    nicht.
  - Beide Typen werden weiter wiederholt, jetzt von einem Test
    festgehalten: Ihr Typ sagt nicht, ob der Abbruch anhaelt, und nichts in
    ihnen spricht fuer eine Ausnahme von der Regel fuer Transportfehler.
  - `scripts/classify_live_run.py` schreibt dafuer «keine vollstaendige
    Antwort» bzw. «Antwort unvollstaendig» statt «ohne HTTP-Status», mit
    «ueber das Schema sagt dieser Lauf nichts». Anders als beim Proxy kann
    das im Live-Lauf vorkommen: Der spricht direkt mit SRG SSR.
  - Auch das Auflegen, waehrend die Anfrage noch hinausgeht, bekommt diese
    Meldung. Hier stand zuerst, es komme als `httpx.WriteError` und falle auf
    «Unerwarteter Fehler» — aus dem Typnamen geschlossen, nicht gemessen.
    Gemessen am 20.12.2026: In httpcore scheitert das Schreiben tatsaechlich
    mit `WriteError`, aber httpcore 1.0.9 verschluckt ihn ueber HTTP/1.1 und
    liest weiter; bei httpx kommt `ReadError` an, darunter
    `ConnectionResetError` oder `BrokenPipeError`. Ein Rumpf in einem Stueck
    loest nicht einmal den `WriteError` aus: anyio legt ihn auf asyncio in den
    Transportpuffer, erst das Lesen meldet den Abbruch (gemessen mit 16 MB).
    `httpx.WriteError` bleibt deshalb unabgebildet; ein Test haelt die Kette
    fest und faellt, sobald er doch ankommt.
  - Eine Antwort, die kein HTTP ist, wurde wiederholt, obwohl sie wohl beim
    naechsten Mal gleich aussieht; behoben unter «Geändert».

- **Ein nicht erreichbarer Proxy heisst nicht mehr wie ein Ausfall von SRG
  SSR.** Antwortete der Proxy selbst nicht, bekam das Modell «Die Verbindung
  zu SRG SSR kam nicht zustande (Verbindungsaufbau fehlgeschlagen)», bei
  einem unaufloesbaren Proxy-Namen «Der Server von SRG SSR ist von hier aus
  nicht erreichbar (Namensauflösung fehlgeschlagen)» — die Quelle
  beschuldigt fuer den Proxy davor. Kein gemessener Vorfall: gemessen am
  20.12.2026 mit echten Ketten, Port zu (`ConnectionRefusedError`), ein Name
  mit zwei Adressen, beide abgewiesen (eine `ExceptionGroup` von anyio),
  keine Route (`ENETUNREACH`, an einer Multicast-Adresse und in einem
  Netz-Namensraum ohne `lo`) und ein unaufloesbarer Name (`gaierror`).
  - **Die Kette unterscheidet den Proxy nicht.** Ein abgewiesener Proxy
    kommt als derselbe `ConnectionRefusedError` wie ein abgewiesenes Ziel
    ohne Proxy, nur mit einer anderen Adresse darin. Ob die Anfrage ueber
    einen Proxy lief, beantwortet deshalb der Client: `_via_proxy` fragt
    dieselbe Zuordnung ab, mit der httpx geroutet hat, samt `NO_PROXY`
    (`_transport_for_url`, private API, gelesen in httpx 0.29.0). Faellt sie
    weg, gilt «kein Proxy» — die bisherige Meldung —, und die Proxy-Tests
    werden rot.
  - Die neue Meldung kommt nur, wenn ueber einen Proxy gar keine
    TCP-Verbindung zustande kam: Name nicht aufloesbar, oder jeder Versuch
    mit `ECONNREFUSED` bzw. `ENETUNREACH` gescheitert. Durch einen Proxy
    loest dieser Server keinen anderen Namen auf und waehlt keine andere
    Adresse an; das Ziel waehlt der Proxy, und dessen Absage kommt als
    `ProxyError` (Eintrag oben). Die Meldung: «Fehler: Der Proxy dieses
    Servers ist von hier aus nicht erreichbar (Proxy nicht erreichbar); die
    Anfrage hat SRG SSR nicht erreicht. … Später erneut versuchen. Details
    stehen im Server-Log (upstream_connect_failed).»
  - **Bewusst unveraendert, beides gemessen.** Bricht der TLS-Aufbau ab,
    nachdem der Proxy den Tunnel geoeffnet hat (RST: `ConnectionResetError`,
    FIN: `SSLEOFError`), ist das ebenfalls Ursache «connect», aber der Proxy
    war erreicht; es bleibt «(Verbindungsaufbau fehlgeschlagen)». Eine Regel
    «ueber Proxy und Ursache connect» haette hier falsch gemeldet. Ein
    TLS-Fehler bleibt «(TLS-Aufbau fehlgeschlagen)»: Durch einen Proxy kann
    er vom Handschlag mit dem Proxy stammen oder von dem mit SRG SSR durch
    den Tunnel.
  - Das Log `upstream_connect_failed` traegt jetzt `via_proxy`, auch in den
    beiden unveraenderten Faellen — dort ist es die einzige Stelle, die den
    Weg zeigt. Bei mehreren Adressen nennt es jeden Versuch; bisher stand
    dort anyios «multiple connection attempts failed (2 sub-exceptions)»
    ohne eine einzige Adresse.
  - Wiederholt wird wie bisher: Ein Proxy, der neu startet, kann beim
    naechsten Versuch antworten. Der Klassifizierer bekommt keine eigene
    Art, aus demselben Grund wie beim `ProxyError`.
  - Offen: `EHOSTUNREACH` gehoert zur selben Familie, liess sich hier aber
    nicht erzeugen — die Sandbox beantwortet jede nicht routbare Adresse mit
    `ECONNREFUSED` — und behaelt deshalb die bisherige Meldung.

### Geändert

- **Ein Timeout heisst im Live-Lauf jetzt «keine Antwort», nicht «ohne
  HTTP-Status».** Vom 14.12.2026 an hingen die Abfragen an `videometadata/v2`
  und `audiometadata/v2` das ganze Zeitbudget von 25 s lang, waehrend Wetter,
  EPG und Polis mit demselben Schluessel normal antworteten. Der naechtliche
  Lauf schrieb dafuer «ohne HTTP-Status» ins Issue — die Lesart einer
  gefallenen Zusicherung, die der Issue-Text zur Schema-Drift-Suche schickt.
  - `scripts/classify_live_run.py` erkennt die Timeout-Meldung des Werkzeugs
    und schreibt «keine Antwort im Zeitbudget (Timeout), ueber das Schema
    sagt dieser Lauf nichts»; neben einem 502/503/504 steht beides.
  - `_request_with_retry` loggt beim Aufgeben `http_gave_up` mit URL,
    Parametern, Zahl der Versuche, Dauer und Fehlertyp. Bisher stand bei
    einem Timeout weder die URL noch die Dauer in irgendeiner Zeile: httpx
    protokolliert eine Anfrage erst mit der Antwort, und `str(TimeoutError())`
    ist leer.

- **Ein gescheiterter TLS-Aufbau wird nicht mehr wiederholt.** Ein
  Zertifikat, das nicht akzeptiert wird, oder eine Gegenstelle, die kein TLS
  spricht, antwortet auf jeden Versuch gleich. `_request_with_retry` schickte
  den Fehler trotzdem durch die ganze Leiter. Gemessen am 20.12.2026 gegen
  eine lokale Gegenstelle ohne TLS, mit echten Wartezeiten: 4 Handshakes und
  11,7 bis 18,8 s je Aufruf (drei Laeufe) — bis zu drei Viertel des
  Zeitbudgets von 25 s, fuer eine Antwort, die nach dem ersten Handshake
  feststand. Die Meldung an das Modell sagte schon seit dem vorigen Eintrag,
  ein sofortiger neuer Versuch aendere nichts; jetzt haelt sich auch der
  Server daran.
  - Die Schleife bricht nach dem ersten Versuch ab und loggt `http_gave_up`
    mit `attempts=1`. Erkannt wird TLS wie in `_handle_error`, ueber
    `_connect_failure`: ein `ssl.SSLError` in der Kette.
  - Ein vom Gegenueber abgebrochener Handshake (`ssl.SSLEOFError`) wird
    weiter wiederholt: Er ist kein TLS-Befund, und mit RST statt FIN kommt
    dasselbe Ereignis als `ConnectionResetError` an, das niemand von der
    Wiederholung ausnehmen wuerde.
  - Bewusst unveraendert: Ein DNS-Ausfall *in* httpx (warmer Pin-Cache) wird
    weiter wiederholt, anders als der im SSRF-Schutz. Von den drei Gruenden
    gegen die Wiederholung dort gelten zwei hier nicht: anyio loest ueber
    `loop.getaddrinfo` in einem Worker-Thread auf, nicht im Event-Loop, und
    die Aufloesung laeuft innerhalb von `asyncio.timeout`, also im Budget.

- **Eine Antwort, die kein HTTP ist, wird nicht mehr wiederholt und heisst
  nicht mehr «unvollständig».** Kam etwas zurueck, das h11 nicht als HTTP
  lesen kann, lief das als Abbruch: «(Antwort unvollständig) … Später erneut
  versuchen», und `_request_with_retry` schickte es durch die ganze Leiter.
  Gemessen am 20.12.2026 gegen eine lokale Gegenstelle, mit echten
  Wartezeiten: 4 Verbindungen und 10,2 bis 20,2 s je Aufruf (neun Laeufe:
  Textmuell, HTTP/2-Frame, kaputte Kopfzeile), fuer eine Antwort, die beim
  naechsten Mal wohl gleich aussieht. Nachher: 1 Verbindung, unter 0,1 s.
  - Neue Meldung: «Fehler: Auf die Anfrage an SRG SSR kam etwas zurück, das
    sich nicht als HTTP lesen lässt (Antwort kein HTTP). Wer es geschickt
    hat, SRG SSR oder ein Netzelement dazwischen, ist von hier aus nicht zu
    sehen. Ein sofortiger neuer Versuch ändert daran voraussichtlich
    nichts.» Der Text von h11 steht im Log (`upstream_response_not_http`).
  - Erkannt wird der Fall am Text der innersten Exception, die aus h11
    stammen muss. Zwoelf Texte sind gemessen, jeder mit einer echten Kette
    in einem Test: «illegal status line», «illegal request line» (ein
    HTTP/2-Frame von einem Server, der ALPN uebergeht), «illegal header
    line», «illegal chunk header», «malformed chunk footer», «no response
    line received», «continuation line at start of headers», «Receive buffer
    too long» (Kopf ueber 100 KB), «bad Content-Length», «conflicting
    Content-Length headers», «Only Transfer-Encoding: chunked is supported»,
    «multiple Transfer-Encoding headers». Dazu ein Proxy, der den `CONNECT`
    so beantwortet.
  - Bewusst eine Liste des Bekannten und nicht «jeder h11-Text ausser den
    Abbruechen»: Ein abgeschnittener Rumpf kommt ebenfalls aus h11 («peer
    closed connection …») und bleibt wiederholt; ein Text, den eine spaetere
    h11-Version dazunimmt, faellt auf den Abbruch zurueck — wiederholt, wie
    zuvor — statt einen Abbruch zur Absage zu machen.
  - Anders als ein abgelehntes Zertifikat ist das wahrscheinlich, nicht
    sicher: Ein Pool mit einem kaputten Backend koennte die naechste
    Verbindung richtig beantworten. Der Tausch ist bewusst gemacht.
  - Grenze: Schickt die Gegenseite eine einzelne Zeile ohne HTTP und legt
    dann auf (gemessen mit einem SSH-Banner), meldet httpcore «Server
    disconnected without sending a response.» — vom Abbruch nicht zu
    unterscheiden. Das bleibt «unvollständig» und wird wiederholt.
  - `scripts/classify_live_run.py` schreibt dafuer «keine Antwort in HTTP»
    bzw. «Antwort kein HTTP», mit «ueber das Schema sagt dieser Lauf nichts».

- **Hinter einem Proxy prueft der SSRF-Schutz keine Adresse mehr.**
  `_validate_url_safe` loeste `api.srgssr.ch` vor jeder Anfrage selbst auf
  und pruefte die Adressen gegen die Sperrliste — auch wenn der Client die
  Anfrage danach einem Proxy uebergab, der den Namen mit seinem eigenen
  Resolver aufloest. Gemessen am 20.12.2026 hinter einem echten Proxy, mit
  Antwort von SRG SSR: Mit warmem Pin-Cache kam eine Anfrage an, ohne dass
  lokal ein einziges Mal aufgeloest wurde; mit kaltem Cache und einem lokalen
  Resolver, der `api.srgssr.ch` nicht kennt — ueblich, wo nur der Proxy
  externe Namen aufloest —, hielt der Schutz jede Anfrage an, bevor der Proxy
  gefragt war: «Der Server von SRG SSR ist von hier aus nicht erreichbar
  (Namensauflösung fehlgeschlagen)». Die Pruefung galt einer Adresse, die
  keine Verbindung benutzte, und legte den Server in solchen Netzen still.
  Nachher im selben Aufbau: Antwort von SRG SSR, keine lokale Aufloesung.
  - Uebersprungen wird nur die Adresspruefung, und nur wenn der geteilte
    Client die URL ueber einen Proxy schickt. Das beantwortet dieselbe
    Zuordnung wie beim nicht erreichbaren Proxy (Eintrag unter «Behoben»),
    samt `NO_PROXY`: Nimmt `NO_PROXY` den Host aus, geht die Anfrage direkt
    und wird aufgeloest wie bisher. Schema und Allowlist gelten immer. Damit
    die Frage eine Antwort hat, legen Token-Abruf und `_api_get` den Client
    jetzt vor der Pruefung an; gibt es noch keinen, wird aufgeloest.
  - Das Log haelt es einmal pro Client fest: `ssrf_ip_check_left_to_proxy`
    mit dem Host. Ausbleibende Zeilen `ssrf_blocked_address` sollen nicht
    die einzige Spur sein.
  - **Der Preis.** Hinter einem Proxy, der selbst keine privaten Bereiche
    sperrt, sperrt sie jetzt niemand mehr. Die lokale Pruefung band die
    Aufloesung eines solchen Proxys nie; teilten sich beide Resolver einen
    Upstream, war sie immerhin ein Indiz. Was bleibt, ist TLS, gemessen mit
    einem Proxy, der `CONNECT api.srgssr.ch:443` an einen lokalen TLS-Host
    weiterreicht: Mit selbstsigniertem Zertifikat und mit einem einer
    vertrauten CA fuer einen anderen Namen sah dieser Host einen Handschlag
    und kein einziges HTTP-Byte; das Modell bekam «(TLS-Aufbau
    fehlgeschlagen)», ohne Wiederholung. Die Gegenprobe, ein Zertifikat fuer
    `api.srgssr.ch` von einer vertrauten CA, brachte ihm die ganze Anfrage
    samt Bearer-Token. Die Grenze reicht also genau so weit wie der
    Trust-Store. Wem das nicht genuegt, dem empfiehlt
    `docs/network-egress.md` weiterhin Smokescreen, der die Adresse dort
    prueft, wo die Verbindung entsteht. Der Abschnitt SEC-005 dort ist
    nachgefuehrt, ebenso README und SECURITY.
  - Die Unit-Tests sehen keinen Proxy aus der Umgebung des Rechners mehr
    (`_no_proxy_from_the_environment` in `tests/conftest.py`); die
    Live-Tests behalten ihn. Ohne das fielen in einer Umgebung mit
    Agent-Proxy fuenf Tests, die einen DNS-Ausfall oder eine private Adresse
    vorgeben — in der CI, die keinen Proxy hat, keiner.
  - Die falschen Angaben zu `PinnedDNSTransport` und zum TOCTOU-Fenster,
    hier zuerst als offen notiert, sind im Eintrag darunter behoben.

- **SEC-005: Das Fenster zwischen Pruefung und Verbindung ist offen, und
  die Doku sagt das jetzt.** Code-Kommentare und SECURITY sagten, ein
  `PinnedDNSTransport` verbinde zur geprueften Adresse bzw. der TTL-Cache
  schliesse das TOCTOU-Fenster; `docs/network-egress.md` nannte die Luecke,
  hielt sie aber «in der Praxis» fuer geschlossen. Den Transport gab es nie:
  Commit `da43df6` (SEC-005, 6.5.2026) haelt fest, dass er als Prototyp mit
  respx nicht vertraeglich war und nicht ausgeliefert wurde.
  - Gemessen am 20.12.2026 ohne Proxy, ueber `_api_get`, mit einem
    Resolver, der erst eine oeffentliche Adresse und dann `127.0.0.1`
    liefert: Hatte der Schutz mit der oeffentlichen geprueft, loeste er
    danach kein einziges Mal mehr auf. httpx loeste bei jedem der vier
    Versuche neu auf und verband sich viermal mit `127.0.0.1`, jedes Mal
    mit einem TLS-ClientHello. Mit `DNS_PIN_TTL_SECONDS = 0` sperrte der
    Schutz denselben Ablauf. Ein Resolver, der dem Schutz die oeffentliche
    und jedem Verbindungsaufbau die private Adresse gibt, kam mit und ohne
    Cache durch.
  - **Der Cache, der SEC-005 beheben sollte, oeffnet das Fenster fuer fuenf
    Minuten.** Er spart die Aufloesung des Schutzes, nicht die von httpx;
    die zweite Aufloesung, die der Audit beanstandet hatte, findet weiter
    statt.
  - Korrigiert: Kommentare und Docstrings in `_http.py`, die Zeile in
    SECURITY (DE/EN), Kontrolle 3 im README (DE/EN) und der Abschnitt
    SEC-005 in `docs/network-egress.md`, dort mit der Messung als Tabelle.
  - Entfernt: `_resolve_pinned` mit seinem Lock und `_clear_dns_pin_cache`.
    Keines von beiden hatte einen Aufrufer ausser einem Test;
    `_resolve_pinned` war fuer den Transport gebaut, der nie kam. Am
    Verhalten aendert das nichts.
  - Neu: `test_the_address_check_and_the_connection_resolve_separately`
    haelt die drei Zeilen der Tabelle fest. Bindet jemand die Verbindung an
    die gepruefte Adresse oder aendert den Cache, wird er rot, und die Doku
    muss mit.
  - Ob der Cache bleibt, hier zuerst als offen notiert, entscheidet der
    Eintrag darunter: Er bleibt. Den Wettlauf schliesst erst ein Transport,
    der zur geprueften Adresse verbindet, oder ein Proxy wie Smokescreen.
    Im Audit steht SEC-005 weiter auf «open».

- **SEC-005: Der Pruef-Cache bleibt, das Fenster ist ein akzeptiertes
  Restrisiko.** Die Entfernung war vorbereitet — der Schutz loeste bei jedem
  Aufruf auf, die Tests dafuer waren gegen den alten Code rot und danach
  gruen — und fiel nach einer Messung ihrer Kosten.
  - Gemessen am 21.12.2026 in einem Cloud-Container, dessen Resolver
    (`options timeout:2 attempts:3`, kein lokaler Cache) dichte Folgen
    drosselt: ohne Pause lief etwa jede 51. Aufloesung in ein Timeout und
    kam zwei Sekunden spaeter beim zweiten Versuch durch, mit 50 ms Abstand
    keine von 540.
  - `srgssr_video_get_shows` ohne Buchstabenfilter (27 Anfragen), zehn
    Aufrufe im Abstand von 1 s, jeder auf frischem Client gegen einen
    lokalen Horcher, ein Versuch pro Anfrage: mit Cache 1 + 27 Aufloesungen
    (Schutz + httpx), 41–75 ms pro Aufruf, kein Timeout; ohne Cache 27 + 27,
    2044–2145 ms, in jedem Aufruf ein Timeout. Ohne Abstand hatte auch mit
    Cache jeder zweite Aufruf eins. Der Schutz loest auf der Event-Loop auf;
    dort hielt ein Timeout jeden anderen Werkzeugaufruf an, ohne Cache in
    zwei von zehn Aufrufen, mit Cache in einem.
  - Der Gewinn waere klein gewesen: Wer die Antworten fuer `api.srgssr.ch`
    steuert, antwortet dem Schutz oeffentlich und der Verbindung privat; das
    kam mit und ohne Cache durch (Eintrag darueber). Klassisches Rebinding
    setzt die Kontrolle ueber die Domain voraus. Und ein Host ohne
    gueltiges Zertifikat fuer `api.srgssr.ch` bekommt einen TLS-Aufbau,
    keine Anfrage.
  - Nicht gemessen: ein warmer Verbindungs-Pool, in dem httpx seltener
    aufloest, der Schutz ohne Cache aber weiter 27-mal; und Rechner mit
    zwischenspeicherndem Resolver (macOS, Windows, systemd-resolved), wo die
    Salve vermutlich nichts kostet.
  - Neu: SEC-005 als akzeptiertes Restrisiko in SECURITY (DE/EN), mit dem,
    was das Fenster schliesst — ein Egress-Proxy oder eine Verbindung zur
    geprueften Adresse —, darauf verwiesen aus Kontrolle 3 im README
    (DE/EN); die Begruendung mit Tabelle in `docs/network-egress.md`.
    `test_a_listing_without_a_letter_filter_checks_the_address_once` haelt
    die eine Pruefung fest; faellt der Cache, wird er rot, und die
    Abwaegung gehoert neu gemacht.
  - Unveraendert: der Befund unter `audits/`. Er ist eine Momentaufnahme
    des Audits, `audit-report.md` gibt ihn woertlich wieder.
  - Das Fenster schliesst der Eintrag darunter, noch am selben Tag; dort faellt
    das Restrisiko wieder aus SECURITY.

- **SEC-005: Die Verbindung geht an die gepruefte Adresse.** Bisher loeste
  httpx `api.srgssr.ch` fuer jede neue Verbindung selbst auf, nach dem
  SSRF-Schutz und unabhaengig von ihm; das Fenster dazwischen war seit dem
  Eintrag darueber ein akzeptiertes Restrisiko. Jetzt oeffnet der geteilte
  Client seine direkten Verbindungen ueber `_PinnedBackend`, der die Adressen
  aus dem Pruef-Cache nimmt; httpx loest den Namen nicht mehr ein zweites Mal
  auf.
  - Gemessen am 21.12.2026 ohne Proxy, mit derselben Probe gegen den Code vor
    und nach der Aenderung, ein Versuch pro Anfrage. Der Resolver antwortete
    erst mit `18.184.194.200` (die Adresse von `api.srgssr.ch` an diesem Tag),
    dann mit `127.0.0.1`, wo ein Horcher Verbindungen zaehlte. Nach bestandener
    Pruefung ging die Verbindung vorher an `127.0.0.1` (ein TLS-ClientHello
    beim Horcher), jetzt an `18.184.194.200` (Antwort 401 auf die
    Attrappen-Zugangsdaten, nichts beim Horcher). Im Wettlauf — der Schutz
    bekommt die oeffentliche Adresse, die naechste Aufloesung `127.0.0.1`,
    TTL 0 — sperrt jetzt die Verbindung selbst: «Konfigurationsfehler: Der
    SSRF-Schutz hat die Anfrage gestoppt …». TLS prueft weiter gegen
    `api.srgssr.ch`, nicht gegen die Adresse.
  - Ist der Eintrag beim Verbindungsaufbau abgelaufen, loest die Verbindung
    selbst auf, prueft und speichert, in einem Worker-Thread statt auf der
    Event-Loop. Auch eine Anfrage, die am Schutz vorbeigeht, erreicht so keine
    gesperrte Adresse: Die direkte Anfrage an `127.0.0.1` in
    `test_the_servers_own_client_decides_by_https_proxy_and_no_proxy[no_proxy]`
    endet jetzt mit dem Konfigurationsfehler statt mit einer abgewiesenen
    Verbindung. Scheitert diese Aufloesung, bleibt es ein `ConnectError` mit
    derselben Meldung wie beim Schutz, wiederholt wie bisher.
  - Mehrere gepruefte Adressen werden in der Reihenfolge des Resolvers
    versucht, innerhalb des einen Verbindungs-Timeouts. Scheitern alle, haengt
    an der Kette eine Gruppe mit dem Socket-Fehler jedes Versuchs, wie bei
    anyio; `_not_connected` liest sie.
  - **Nebenwirkung: Die Aufloesungen von httpx entfallen.**
    `srgssr_video_get_shows` ohne Buchstabenfilter (27 Anfragen, frischer
    Client je Aufruf, alle Adressen lokal): vorher 1 + 27 Aufloesungen
    (Schutz + httpx), jetzt nur die eine des Schutzes. Ohne Abstand zwischen
    den Aufrufen lief vorher jeder zweite in ein 2-s-Timeout des drosselnden
    Resolvers (43–2047 ms), jetzt keiner von zehn (33–47 ms).
  - **Der Preis.** httpx 0.29.0 nimmt fuer seinen Transport kein
    Netzwerk-Backend, und ein eigener Transport schaltete `HTTPS_PROXY` und
    `NO_PROXY` aus der Umgebung ab. `_pin_direct_connections` ersetzt deshalb
    das Backend des Pools, den httpx gebaut hat — private API in httpx und
    httpcore, gelesen fuer httpx 0.29.0 und httpcore 1.0.9. Verschiebt ein
    Release sie, faellt der Server nicht still auf ungepinnte Verbindungen
    zurueck: Das Anlegen des Clients scheitert, jede Anfrage mit «SEC-005:
    cannot pin connections to checked addresses …». `httpcore` steht deshalb
    jetzt direkt in `pyproject.toml`, unter 2 (und ab 1.0.9: letzter Eintrag
    dieses Abschnitts).
  - Mehrere Adressen gehen nacheinander, nicht gestaffelt nebeneinander wie bei
    anyio; eine erste Adresse, die Pakete schluckte, verbrauchte den ganzen
    Timeout (behoben im Eintrag darunter). `api.srgssr.ch` hatte am 21.12.2026
    eine einzige IPv4-Adresse. Und zieht `api.srgssr.ch` um, folgt der Server
    bis zu fuenf Minuten spaeter.
  - Hinter einem Proxy aendert sich nichts. Gemessen mit dem Agent-Proxy dieser
    Umgebung: vorher wie nachher keine lokale Aufloesung, `_PinnedBackend` nie
    gefragt, Antwort ueber den Proxy.
  - Neu: `test_the_connection_uses_the_address_the_check_passed` ersetzt
    `test_the_address_check_and_the_connection_resolve_separately` und haelt
    die Tabelle in `docs/network-egress.md`. Dazu Tests fuer mehrere Adressen,
    ihre Reihenfolge, die Fehlerkette, die Verbindung ohne vorherige Pruefung
    und den Client, der sich nicht pinnen laesst.
  - Nachgefuehrt: SECURITY (DE/EN) — das akzeptierte Restrisiko faellt weg, die
    Zeile im Sicherheitsstatus nennt das Pinning —, Kontrolle 3 im README
    (DE/EN) und der Abschnitt SEC-005 in `docs/network-egress.md`, dessen
    Cache-Abschnitt jetzt «The check cache is the pin» heisst. Unveraendert:
    der Befund unter `audits/`.

- **SEC-005: Jede gepruefte Adresse bekommt ihren Anteil am Timeout.** Seit dem
  Pinning (Eintrag darueber) gehen mehrere Adressen nacheinander, und die erste
  bekam den ganzen Verbindungs-Timeout. Schluckte sie Pakete, kam keine weitere
  mehr dran.
  - Gemessen am 21.12.2026 mit einem lokalen Listener, dessen Warteschlange
    voll war — Linux verwirft dann jeden weiteren Verbindungsaufbau stumm —,
    dahinter ein Horcher auf der zweiten Adresse. Mit den Werten des Servers
    (Budget 25 s, also 25 s Verbindungs-Timeout beim ersten Versuch) lief
    vorher das ganze Budget ab: nach 25,03 s «Anfrage hat das Timeout
    überschritten», die zweite Adresse nie versucht. Jetzt ist sie nach 12,54 s
    erreicht. Vor dem Pinning, als anyio selbst aufloeste, waren es 0,27 s
    (gemessen mit 4 s Timeout; anyios 250 ms haengen nicht davon ab).
  - Jeder Versuch bekommt einen gleichen Teil der Restzeit. Was eine schnelle
    Abweisung uebrig laesst, geht an die naechsten; die letzte Adresse bekommt
    den ganzen Rest. Bei einer einzigen Adresse aendert sich nichts.
  - Schweigen alle Adressen, bleibt es ein Timeout mit derselben Meldung wie
    bisher (gemessen: 4,02 s bei 4 s Timeout). Ist eine Abweisung darunter, ist
    es ein gescheiterter Verbindungsaufbau: Eine Abweisung ist eine Antwort.
    Gemessen mit stummer erster und abweisender zweiter Adresse, 4 s Timeout:
    vorher nach 4,02 s «Anfrage hat das Timeout überschritten», die zweite nie
    gefragt; jetzt nach 2,02 s «… (Verbindungsaufbau fehlgeschlagen) …».
    Wiederholt werden beide gleich.
  - Nicht gemacht: Versuche gestaffelt nebeneinander starten wie anyio (Happy
    Eyeballs, 250 ms). Das braeuchte gleichzeitige Versuche samt Aufraeumen der
    Verlierer; die Aufteilung bleibt eine Schleife.
  - Neu: Tests mit einem Fake-Backend, das seinen Anteil in echter Zeit
    abschlaeft, und ein Test mit echten Sockets und dem Listener mit voller
    Warteschlange — nur unter Linux, wo dieses Verhalten gemessen ist.
    Nachgefuehrt: der Docstring von `_PinnedBackend` und der Punkt «One address
    at a time» in `docs/network-egress.md`.

- **httpcore ab 1.0.9 statt ab 1.0.0.** Seit dem Pinning steht `httpcore`
  direkt in `pyproject.toml` — mit einer Untergrenze, auf der niemand die
  Tests gefahren hatte.
  - Gemessen am 21.12.2026 mit httpx 0.27.0, aeltere Versionen mit
    `--no-deps` erzwungen: Mit 1.0.8 besteht die Suite. Mit 1.0.5 fallen vier
    TLS-Tests (ein nicht akzeptiertes Zertifikat wird wieder wiederholt und
    falsch benannt), mit 1.0.0 zehn, darunter drei Pinning-Tests
    (`anyio.EndOfStream`, wo ein `ConnectError` hingehoert). Die
    Fail-closed-Pruefung faengt davon nichts: `_PinnedBackend` sass jedes Mal
    an seinem Platz.
  - Die Grenze ist trotzdem nicht 1.0.8: Diese Version verlangt h11 vor der
    Version 0.15, und h11 vor 0.16 ist von GHSA-vqfr-h8mv-ghfj betroffen.
    Erst httpcore 1.0.9 verlangt h11 ab 0.16.
  - Installieren liess sich Aelteres schon vorher nicht: `httpcore2`, ueber
    `mcp`, verlangt h11 ab 0.16. Das sicherte eine fremde
    Abhaengigkeitskette zu, nicht diese Datei.
  - `httpx>=0.27.0` haelt: Die Suite lief am selben Tag auch mit httpx 0.27.0
    und 0.28.1 gruen, mit `_PinnedBackend` an seinem Platz.
  - Neu: `test_the_httpcore_floor_is_one_the_suite_passed_on` haelt die
    Untergrenze bei mindestens 1.0.9 — `>=`, damit ein Bump, der sie anhebt,
    gruen bleibt. Nachgefuehrt: der Punkt «The pin rests on httpx internals»
    in `docs/network-egress.md`.

## [2.2.0] - 2026-12-11

Minor statt Patch, weil Clients bei Fehlern jetzt `isError: true` sehen
statt eines gewöhnlichen Ergebnisses — ein Verhalten, das Aufrufer
bemerken.

### Release-Pfad

- **`publish.yml` lädt `mcp-publisher` in einer festen Version (v1.8.24).**
  `releases/latest` hängte den Registry-Eintrag am Zustand eines fremden
  Release: Am 11.12.2026 erschien v1.8.25 ohne Binaries, der Download lieferte
  404, und amtsblatt-mcp 0.24.0 kam auf PyPI, aber nicht in die MCP Registry.
  `curl` läuft jetzt mit `--fail` und `pipefail`, damit ein HTTP-Fehler den
  Schritt rot macht, statt eine Fehlerseite an `tar` weiterzureichen.
- **`workflow_dispatch` für einen Nachlauf derselben Version.** Ein Re-Run
  fährt die Workflow-Datei des alten Commits und sähe eine Korrektur nie.
  Damit der Nachlauf nicht an den eigenen Spuren scheitert: PyPI
  überspringt eine vorhandene Version (`skip-existing`), die Registry wertet
  ein Duplikat als Erfolg, und die `server.json`-Version kommt aus `pyproject.toml` (bei Tag-Läufen
  gegen den Tag geprüft) statt aus `GITHUB_REF_NAME`, das beim Nachlauf ein
  Branch-Name ist.

### Geaendert — Fehler kommen als `isError`

- Ein Werkzeug, das ein `ToolErrorResponse` zurueckgibt, meldet das jetzt
  auch am Protokoll-Flag: `CallToolResult.isError` ist `true`. Bisher stand
  `is_error: true` nur im Inhalt, und ein Client, der das Flag liest — eine
  Shell-Pipeline ueber mcpfs, eine Wiederholungsschleife —, nahm die Meldung
  als Antwort. Umschlag, Herkunftsangaben und Text bleiben unveraendert.
  Umgesetzt zentral in `_app.py` (`_SrgssrServer.call_tool`), nicht an den
  rund vierzig Rueckgabestellen.
- Ein Teilfehlschlag in `srgssr_daily_briefing` bleibt ein Ergebnis.
- `test_jedes_werkzeug_laeuft_mit_echtem_context_durch` war fuer die drei
  Koordinaten-Wetterwerkzeuge blind: deren leerer Rumpf endete in «kein
  Standort», und das kam bisher nicht als `isError` an. Sie laufen dort jetzt
  mit `geolocation_id` bis zum Ende durch.

### Geändert

- **Ein Gateway-503 heisst jetzt «nicht erreichbar», nicht «Schema-Drift».**
  Vom 9.10.2026 an beantwortete das SRG-SSR-Gateway jede Polis-Anfrage mit
  HTTP 503 (`messaging.adaptors.http.flow.ServiceUnavailable`); Token, Wetter,
  Video, Audio und EPG liefen mit demselben Schluessel weiter. Der naechtliche
  Lauf meldete das fuenf Naechte lang unter «Live tests failed (possible API
  schema drift)» mit nichts als «Still failing» darunter.
  - Bei 502, 503 und 504 meldet ein Werkzeug jetzt «Fehler 503: SRG SSR meldet
    den Dienst … als nicht erreichbar» und dass andere Parameter nichts
    aendern. Der Gateway-Rumpf geht ins Log (`upstream_unavailable`), wo der
    errorcode fuer eine Meldung an SRG SSR gebraucht wird. Ein 500 bleibt
    generisch — dort antwortet der Dienst selbst.
  - `scripts/classify_live_run.py` nennt bei einem Finding die gefallenen
    Tests samt HTTP-Status und sagt, wenn alle an einem 502/503/504 hingen,
    dass der Lauf ueber das Schema nichts aussagt. Der Grund steht im Issue
    und in jedem Kommentar.
  - Der Issue-Titel heisst nur noch «Live tests failed». Er ist ein Praefix
    des alten, das offene Issue behaelt also seinen Thread.
  - `tests/test_live.py` uebergibt die Meldung des Werkzeugs als Text
    (`_describe`): Ein Objekt kuerzt pytest ohne `-v` auf 240 Zeichen, und der
    Schnitt fiel genau vor den Status.

### Entfernt

- **Das Codex-Gate ist weg:** `.github/workflows/codex-gate.yml`,
  `tests/test_codex_gate.py`, `tests/test_codex_messreihe.py`, der
  Fixture-Ordner `tests/codex_gate_fixtures/` und `docs/codex-messreihe.md`
  (die Rohwerte zum entfernten `CLAUDE.md`-Abschnitt). Die dev-Abhaengigkeit
  `pyyaml` faellt mit — sie hing allein an `tests/test_codex_gate.py`.

  Dazu der Abschnitt «Wenn Codex gar nicht erst hinsieht» in `CLAUDE.md`
  (829 Zeilen), die Beschreibung des Workflows in Teil 2 und der Abschnitt
  «Vor dem Mergen» im PR-Template — sein erster Satz benannte den entfernten
  Check, seine Haekchen setzten die Codex-Review-Disziplin durch.

  **Der required Kontext `review-abgeschlossen` blockiert nicht mehr.** Ohne
  `codex-gate.yml` meldet ihn nichts; am 23.9.2026 stand PR #131 deshalb bei
  sieben gruenen Check-Runs auf `blocked`. Mit denselben sieben stand PR #136
  am 14.10.2026 auf `clean` und ging durch — der Kontext wird also nicht mehr
  gefordert. Wer den Eintrag wann entfernt hat, ist nicht gemessen; die
  Einstellung sperrt der Agent-Proxy mit HTTP 403. Hier stand bis dahin, er
  muesse noch von Hand entfernt werden.

  Der Abschnitt «Wenn ein Required Check den Merge nicht haelt» in Teil 1
  bleibt: Er handelt von Branch Protection portfolio-weit und von den zwei
  getrennten Check-APIs; Codex kommt dort nur als datiertes Beispiel vor.


## [2.1.0] - 2026-09-20

### Fixed

- **Jedes `tools/call` kam mit `isError` zurueck — bei 425 gruenen Tests.** Die
  15 Werkzeuge riefen `await ctx.info("... invoked", business_unit=bu)`. Das ist
  die Signatur von FastMCP 1.x; auf `mcp` 2.x heisst sie
  `info(data, *, logger_name=None)` und nimmt keine freien Schluesselwoerter
  mehr. Jeder Aufruf durch einen echten Client endete damit in
  `TypeError: Context.info() got an unexpected keyword argument` und einer
  Fehlerantwort. Gemessen am 17.9.2026 ueber die ASGI-App des Servers.

  **Warum es niemand gesehen hat.** Die Suite ruft die Tool-Funktionen direkt
  auf, wo `ctx` auf `None` defaultet — der `if ctx is not None`-Zweig lief nie.
  Der einzige Test, der ueberhaupt ein `ctx` durchgab, brachte ein
  handgeschriebenes `_StubCtx` mit `async def info(self, message, **extra)` mit,
  also genau die Annahme, die zu widerlegen war. Und im Coverage-Bericht standen
  diese 14 Zeilen die ganze Zeit als nicht ausgefuehrt; sie waren die Haelfte
  aller Fehlstellen unter `tools/`. Der Bericht hat den Fehler einen Monat lang
  benannt, nur hat niemand ihn als solchen gelesen.

  Eingefuehrt hatte die Aufrufe Audit-Finding SDK-003 — mit der Verifikation
  «`grep -rE 'await ctx\.(info|...)' src/` muss min. 15 Treffer liefern». Ein
  grep kann eine Signatur nicht aufrufen. Das Finding stand auf PASS, waehrend
  jeder der 15 Treffer eine Ausnahme warf.

  Behoben nicht durch Reparieren der Aufrufform, sondern durch Entfernen der
  Aufrufe: Spec `2026-07-28` setzt die Logging-Capability ab (SEP-2577), die
  Zustellung ist dort ein Opt-in pro Anfrage
  (`io.modelcontextprotocol/logLevel`), und dieser Server hat die Capability nie
  deklariert — gemessen im Handshake, `capabilities` traegt `prompts`,
  `resources`, `tools`, `experimental`. Verloren geht nichts: jedes Werkzeug
  bindet dieselben Felder eine Zeile darueber an structlog.
  `ctx.report_progress` in `srgssr_daily_briefing` bleibt; Fortschritt ist nicht
  abgesetzt. Die Begruendung im Langtext steht in
  `src/srgssr_mcp/tools/__init__.py`.

  Der Context-Doppel im Unit-Test kommt jetzt aus
  `create_autospec(Context, instance=True)` und nicht mehr von Hand — ein
  Doppel, das die Signatur des SDK ableitet statt die des Codes nachzubauen,
  kann die Annahme des Autors widerlegen. Mit eigener Gegenprobe, dass es das
  auch tut.

- **Acht Werkzeuge lehnten den Enum-String ab, den ihr eigenes `inputSchema`
  ausweist.** Die Eingabemodelle fahren `ConfigDict(strict=True)`. Fuer ein Enum
  heisst strikt bei Pydantic: es muss eine Enum-*Instanz* sein — ueber die
  Drahtform kommt aber ein JSON-String. `business_unit: "srf"`, also genau der
  Wert, den das veroeffentlichte Schema als
  `{"enum": ["srf", ...], "type": "string"}` fuehrt, kam als
  `is_instance_of`-Validierungsfehler zurueck. Betroffen waren
  `srgssr_epg_get_programs`, `srgssr_daily_briefing`, die drei
  `srgssr_video_*`- und die drei `srgssr_audio_*`-Werkzeuge; von einem Client
  aufrufbar waren damit 7 von 15.

  Auch das war von innen nicht zu sehen: jeder Unit-Test baut sein
  Eingabemodell in Python und uebergibt `BusinessUnit.SRF`, also die Instanz.
  Der JSON-Weg kam in der Suite nicht vor.

  Behoben mit `strict=False` an genau diesem Feld — keine Lockerung, sondern die
  Aufhebung der Instanz-Forderung: die Mitgliedschaft bleibt geprueft (`'SRF'`,
  `'xx'`, `1` fallen weiter durch), und der Rest des Modells bleibt strikt.
  Beide Haelften stehen als Gegenprobe im Test, damit niemand `strict` spaeter
  ganz vom `model_config` nimmt und dabei mehr oeffnet als der Befund verlangt.

### Added

- **Die Zielrevision an der Drahtform gemessen** — `tests/test_spec_2026_07_28.py`.
  Echte JSON-RPC-Anfragen durch `MCPServer.streamable_http_app()` ueber
  `httpx.ASGITransport`, in beiden Aeren, ohne Socket und ohne Credentials.
  Zugesichert sind: der moderne Einstieg ueber `server/discover` ohne
  `initialize` und ohne `Mcp-Session-Id`; die Handshake-Obergrenze **gemessen**
  statt aus einer Konstante gelesen (wer nach `2026-07-28` fragt, bekommt
  `2025-11-25`); `ttlMs` und `cacheScope` auf allen fuenf gehinweisten
  Methoden; dass die bei `2026-07-28` zurueckgezogenen Methoden (`ping`,
  `logging/setLevel`, `resources/subscribe`, `resources/unsubscribe`,
  `tasks/*`) mit `-32601` antworten; und dass jedes der 15 Werkzeuge mit einem
  **echten** `Context` durchlaeuft. Die drei `Fixed`-Eintraege daneben sind der
  Ertrag des ersten Laufs.

  Mit Gegenprobe zu der Zusicherung, auf die es ankommt: ein Kontrollserver mit
  genau der alten Aufrufform, durch dieselbe Drahtform, muss als `isError`
  herauskommen. Ein gruener Test ueber 15 Werkzeuge sagt nichts, solange nicht
  gezeigt ist, dass er den Fehler sehen wuerde.

- **Die Server-Identitaet nennt jetzt eine Version.** `MCPServer` bekam kein
  `version=`, also setzte das SDK den Leerstring — formal ein String,
  inhaltlich keine Auskunft. In der modernen Aera kostet das mehr als in der
  alten: es gibt kein `initialize`-Resultat, das die Identitaet einmal pro
  Verbindung tragen koennte, also haengt das SDK sie an das `_meta` **jedes**
  Resultats (`io.modelcontextprotocol/serverInfo`). An jeder Antwort dieses
  Servers ging `{"name": "srgssr_mcp", "version": ""}` hinaus, in beiden Aeren.
  Die Nummer kommt aus den Paket-Metadaten, nicht aus einem Literal in `src/` —
  `scripts/check_version_sync.py` erzwingt genau das. Dazu `title` und
  `website_url`, die beiden anderen Felder von `Implementation`, die ein Client
  anzeigen kann.

- **Die Werkzeuge tragen ihren Anzeigenamen in `title`.** Alle 15 hatten ihn
  ausschliesslich unter `annotations={"title": ...}`. Das ist in Spec
  `2026-07-28` die falsche Stelle: `ToolAnnotations` ist dort ausdruecklich als
  Satz von *Hinweisen* beschrieben, «including descriptive properties like
  `title`», mit dem Zusatz, ein Client solle darauf bei einem nicht
  vertrauenswuerdigen Server keine Entscheidung stuetzen. Gemessen ging
  `tools/list` ohne `title` hinaus, waehrend `prompts/list` und
  `resources/templates/list` eines trugen — ein spec-konformer Client zeigte
  fuer Werkzeuge also `srgssr_epg_get_programs` und fuer Prompts den Klartext.
  Die Annotation bleibt gleichlautend daneben, fuer Clients der Handshake-Aera,
  die nur dort lesen; ein Test haelt die beiden Stellen zusammen.

### Added

- **Frischehinweise auf den auflistenden Methoden** (SEP-2549, Spec
  `2026-07-28`): `ttlMs` 300000, `cacheScope` `public`. Das SDK setzt beides auf
  «sofort veraltet, nie geteilt» — wer nichts übergibt, lässt jeden Client bei
  jeder Verbindung neu auflisten. `resources/read` und `prompts/get` bleiben
  ohne Hinweis: das wäre eine Zusicherung über den Inhalt statt über das
  Verzeichnis.

- **Der Protokoll-Pin sicherte nur eine der beiden Spec-Aeren.** `mcp` 2.x
  bedient zwei ueber denselben Server; die erste Anfrage einer Verbindung
  entscheidet, welche gilt: der `initialize`-Handshake deckelt bei
  `2025-11-25`, der Pro-Request-Envelope erreicht `2026-07-28`.

  Die bisherige Zusicherung lautete `PIN == LATEST_PROTOCOL_VERSION` und las
  sich vollstaendig. `LATEST_PROTOCOL_VERSION` ist aber ein Alias auf die
  MODERNE Aera — gesichert war damit die Aera, in der heute praktisch niemand
  spricht, waehrend die andere frei wandern konnte. Man sieht es dem
  Konstantennamen nicht an.

  **Der Wert der Konstante aendert sich nicht.** Er war richtig, nur
  unvollstaendig beschrieben. Neu steht er gegen `LATEST_MODERN_VERSION` —
  dieselbe Zahl, aber die Aera ist benannt —, die Handshake-Obergrenze bekommt
  eine eigene Zusicherung, und ein dritter Test haelt die Alias-Eigenschaft
  fest, damit die Falle beim naechsten Lesen benannt dasteht.

  Ohne gemessenen Teil — **und diese Begruendung war falsch.** Hier stand:
  «dieser Server baut keine ASGI-App, durch die sich ein `initialize` schicken
  liesse». Er baut eine, `MCPServer.streamable_http_app()`, und
  `httpx.ASGITransport` fuehrt eine Anfrage ohne Socket hindurch. Die Messung
  war nicht unmoeglich, sie war bloss nicht gemacht — nachgezogen im Eintrag
  «Die Zielrevision an der Drahtform gemessen» weiter unten. Der
  konstantengestuetzte Teil bleibt, weil er eine andere Frage beantwortet: ob
  das SDK die Revisionen verschiebt, nicht ob dieser Server sich daran haelt.

  **README.de.md nannte `2025-06-18`, README.md `2026-07-28`** — dieselbe
  Angabe, zwei Werte, drei Revisionen auseinander.

  Dazu vier Stellen, die diesen Server als FastMCP-Server beschrieben: der
  Kommentar im Projektbaum und der Absatz zum `outputSchema`, je in beiden
  Sprachen. `pyproject.toml` haelt seit der Migration fest, dass `fastmcp`
  fallengelassen wurde und `mcp.server.fastmcp` ersatzlos entfernt ist. Ein
  Test prueft das jetzt ueber die ganze Datei, nicht nur ueber den
  Protokoll-Abschnitt — genau dort war es naemlich schon richtig.

  Der Import-Schutz in `_app.py` bleibt, wo er ist, und ein Test sagt jetzt
  auch, warum er nicht reicht: `SUPPORTED_PROTOCOL_VERSIONS` mischt beide Aeren
  in einer flachen, rueckwaertskompatiblen Liste. Aus einer Mitgliedschaft
  folgt weder, dass man vorne steht, noch in welcher Aera bedient wird.

### Added
- **Fixture-Recorder samt Aufnahme-Workflow — und der Befund, dass die alte
  Begründung zu weit ging.** `CLAUDE.md` hielt fest: «Fixtures: keine, und das
  ist gemessen». Die Messung stimmte (ohne Consumer Key antworten alle Basen
  mit 401), die Schlussfolgerung nicht. Nachgemessen: die 401 kommt von SRG SSR
  selbst — eigene Header, CONNECT geht durch —, der Host ist also erreichbar,
  es fehlen allein die Credentials. Und die liegen längst da, wo der nächtliche
  Live-Lauf sie nimmt.

  Neu ist deshalb beides: `scripts/record_fixtures.py` und
  `.github/workflows/record-fixtures.yml`, der ihn mit denselben Secrets fährt
  wie `live-test.yml`. Eine dokumentierte Lücke ohne den Weg, sie zu füllen,
  ist keine Lücke, sondern ein Loch mit Beschriftung.

  Eine Aufzeichnung je **Abfrage**, nicht je Endpunkt:
  `srgssr_weather_search_location` fächert über `_query_variants` in mehrere
  Suchen auf, `srgssr_daily_briefing` spannt EPG und Wetter nebenläufig, und
  drei Werkzeuge holen sich vorher eine ID — wie die Live-Suite es tut, denn
  eine fest eingetragene ID wäre in Wochen ein toter Verweis. Die Eingaben
  stammen aus `tests/test_live.py`: dass sie Treffer liefern, ist damit belegt
  und nicht behauptet.

- **`tests/test_record_fixtures.py` — der Recorder, gefahren gegen eine
  gemockte API.** Ein Recorder, den niemand fahren *und* niemand prüfen kann,
  wäre genau das plausibel aussehende, unwiderlegbare Artefakt, gegen das die
  ganze Konvention gerichtet ist. Seine Mechanik hängt nicht an den
  Credentials: Plan, Zuordnung nach Anfrage, Kürzung, Nachweis und der
  Token-Umgang lassen sich mit einem erfundenen Token vollständig prüfen.

  `test_jede_plan_eingabe_baut_ein_gueltiges_modell` fand beim Schreiben neun
  ungültige Eingaben auf einmal — `business_unit` will die Enum, nicht den
  String. Ohne diese Zusicherung hätte der erste echte Lauf sie nach dem
  Token-Refresh gemeldet, einzeln.

- **`srf-meteo` drosselt, und der Recorder machte viermal so viele Abrufe wie
  nötig.** Vier Werkzeuge lösen dieselbe Koordinate auf — `weather_current`,
  `_forecast_24h`, `_forecast_7day` und das Tagesbriefing. Der Recorder
  deduplizierte die *Aufzeichnungen* nach Schlüssel, aber nicht die
  *Anfragen*: acht Abrufe für zwei verschiedene URLs.

  Gemessen am 16.8.2026 gegen die echte API: der erste Abruf kam durch, der
  zweite auf dieselbe URL bekam `HTTP 429 Too Many Requests` und blieb über
  vier Retries und rund 50 Sekunden gedrosselt. `_EinmalHolen` beantwortet
  jetzt aus dem Bestand, was der Lauf schon geholt hat, und zwischen den
  Plan-Einträgen liegt eine Pause — ein Recorder ist Gast bei der Quelle.

  Derselbe 429 war auch der Grund für die unvollständige Aufzeichnung des
  Tagesbriefings, nur still: das Werkzeug degradiert, statt umzufallen.

  Umgehängt wird `_transport_for_url` und nicht `_transport` — httpx fragt
  zuerst `_mounts`, und die sind durch die Proxy-Konfiguration belegt. Der
  erste Versuch über `_transport` lief ins Leere, und der Test hat es gezeigt.

### Sicherheit / Security
- **Das OAuth-Token gelangt in keine Datei.** Diese API ist die einzige im
  Portfolio mit OAuth2: die Antwort von `/oauth/v1/accesstoken` trägt ein
  gültiges Bearer-Token, die Anfrage dorthin
  `Authorization: Basic <key:secret>`. Ein Recorder, der «jede Antwort» ablegt,
  committet beim ersten Lauf ein funktionierendes Token in ein öffentliches
  Repository.

  Drei Riegel, jeder einzeln gegengeprobt: die Token-URL ist ausgenommen
  (`NIE_AUFZEICHNEN`), der Schlüssel ist die URL **ohne jeden Header**, und vor
  dem Schreiben läuft `_pruefe_kein_geheimnis` über jede Datei *und* über
  `PROVENANCE.md` — sie bricht ab statt zu warnen, denn eine halb geschriebene
  Aufzeichnung ist wiederholbar, ein veröffentlichtes Token nicht.

  Der Workflow prüft danach ein zweites Mal, mit `grep` und ausserhalb des
  Programms, das er bewacht: ein Riegel, der im selben Programm sitzt wie das
  Geprüfte, fällt mit ihm.

  `test_der_token_refresh_ist_ueberhaupt_gelaufen` hält fest, dass der Refresh
  überhaupt stattfindet — sonst wäre «kein Token in den Aufzeichnungen» wahr
  und bedeutungslos.

- **`srgssr_daily_briefing` hatte keinerlei Drift-Deckung.** Von 15 Werkzeugen
  fehlte genau eines in der nächtlichen Live-Suite — ausgerechnet der
  Aggregator, der Wetter und EPG über zwei Produkte hinweg zusammenführt und
  damit an den meisten Stellen brechen kann. Er hat jetzt einen Live-Test.

  Dass die Lücke unbemerkt bestand, liegt an der Zählweise: 14 abgedeckte
  Werkzeuge sehen nach Vollständigkeit aus, solange niemand gegen die
  Werkzeugliste zählt. `tests/test_live_coverage.py` tut genau das — es liest
  die Namen aus dem Quellcode statt aus einer gepflegten Liste, die beim
  nächsten Werkzeug vergessen würde, und prüft zusätzlich, dass das Suchmuster
  überhaupt Werkzeuge findet (ein Muster, das nichts findet, macht jede Aussage
  darüber wahr).

  Der Live-Test selbst prüft beide Hälften des Briefings **einzeln**: der
  Aggregator hält den Graceful-Degradation-Vertrag und wirft nie, ein
  Upstream-Bruch erscheint deshalb als Feld und nicht als Ausnahme. Eine
  Zusicherung, die nur den Rückgabewert prüft, liesse einen Totalausfall
  durch.

### Documented
- **Warum dieser Server keine aufgezeichneten Fixtures hat** (`CLAUDE.md`,
  Teil 2). Die Portfolio-Konvention verlangt eine aufgezeichnete Antwort je
  externem Endpunkt; hier ist das ohne Consumer Key nicht möglich. Gemessen am
  15.08.2026: der Token-Endpunkt antwortet mit 401 — auch auf erfundene
  Zugangsdaten —, und alle fünf Produkt-Basen (`srf-meteo`, `videometadata`,
  `audiometadata`, `epg`, `polis-api`) ebenso. Einen 401 als Fixture abzulegen
  hiesse, ihn als das auszugeben, was die Quelle normalerweise sagt; deshalb
  liegt nichts im Repo. Die `CLAUDE.md` nennt Befund und Datum, damit die Lücke
  als Befund lesbar ist und nicht als Versäumnis; die Probe im Einzelnen steht
  im Docstring von `tests/test_live_coverage.py`, damit die nächste Sitzung sie
  nicht wiederholt. Getrennt, weil die `CLAUDE.md` kurz bleiben muss — eine
  lange wird überlesen und ist dann schlechter als keine.

  **Überholt, noch innerhalb desselben Releases.** Der Eintrag zum
  Fixture-Recorder weiter oben nimmt die Begründung zurück: Die 401 kam von
  SRG SSR selbst, der Host war erreichbar, es fehlten allein die Credentials —
  und die liegen dort, wo der nächtliche Live-Lauf sie nimmt. Seit dem
  16.8.2026 liegen 25 Aufzeichnungen in `tests/fixtures/` samt
  `PROVENANCE.md`, abgespielt von `tests/test_recorded_fixtures.py`. Der
  Eintrag bleibt stehen, weil die Fehlmessung zum Release gehört; wer nur die
  Überschrift liest, läse sonst das Gegenteil des Auslieferungsstands.

- **Retry-Politik gegenüber dem SRG-SSR-Gateway** (ARCH-014). Bisher gab es
  keine: Ein einzelner Netzwerkfehler, ein Timeout oder ein 503 beendete den
  Tool-Aufruf, obwohl der nächste Versuch Sekunden später geklappt hätte.

  Wiederholt werden Netzwerkfehler, Timeouts, 5xx und 429 — vier Versuche. Ein
  4xx ausser 429 scheitert weiterhin sofort; ebenso der `ValueError` aus dem
  SSRF-Guard und aus `_raise_for_redirect`, denn ein nicht registrierter
  Basispfad antwortet auch beim vierten Mal mit 302.

- **Der Token-Endpunkt wird mitgeschützt.** Er war der stillste Ausfallpunkt
  des Servers: Ist er kurz nicht erreichbar, scheiterte *jeder* Tool-Aufruf,
  und ein 401 aus einem nicht erneuerbaren Token liest sich für Nutzende als
  «falsche Credentials» — eine Diagnose, die sie einen Schlüssel prüfen lässt,
  der nie das Problem war.

- **`Retry-After` wird gelesen und schlägt die eigene Backoff-Kurve**, in
  beiden Formen nach RFC 9110 §10.2.3 (Sekundenzahl und HTTP-Datum). Ein
  unbrauchbarer Header führt zurück auf die Kurve statt zum Absturz.

- **Backoff ist gestreut (Jitter).** `2**attempt` ist deterministisch, und
  dieser Server erzeugt den Gleichtakt ohne fremde Hilfe: Die
  Aggregations-Tools fächern über `asyncio.gather` auf, also retryen mehrere
  Requests **eines** Prozesses synchron und die Last kommt als Welle zurück.
  Exponentiell `[0.5x, 1.5x]`, auf einem `Retry-After` einseitig
  `[1.0x, 1.25x]`. Deckel von 20 s je Einzelwartezeit, angewandt **nach** dem
  Jittern — die andere Reihenfolge macht den Deckel zu gar keiner Schranke.

- **Ein Gesamtbudget von 25 s für Token-Abruf und Request zusammen.** Zwei
  getrennte Budgets hätten einen kalten Cache 25 s für den Token und 25 s für
  den Aufruf ausgeben lassen — 50 s gegen einen 30-s-Client-Default, wobei
  jede Hälfte für sich harmlos aussieht. Die Deadline wird deshalb in
  `_api_get` eröffnet und durchgereicht.

  Sie hängt an `asyncio.timeout`, nicht am httpx-Timeout: httpx begrenzt pro
  Operation, und sein Read-Timeout beginnt mit jedem Chunk von vorn — eine
  langsam tröpfelnde Antwort würde das Budget sonst überdauern, ohne dass ein
  einzelner Read abläuft.

### Fixed
- **Ein aufgebrauchtes Gesamtbudget las sich als «Unerwarteter Fehler».** Es
  wirft den builtin `TimeoutError`, `_handle_error` kannte aber nur
  `httpx.TimeoutException`. Für den Aufrufer ist beides dasselbe: Es hat zu
  lange gedauert.

- **Das Nightly wäre ohne Secrets grün geblieben.** `live-test.yml` liest
  `LIVE_TEST_CONSUMER_KEY`/`_SECRET`; fehlen sie, überspringt die
  `live_credentials`-Fixture jeden Test, pytest endet mit 0 und der Lauf meldet
  Erfolg — ohne einen einzigen Endpunkt berührt zu haben. Genau diese Form von
  blindem Nightly hat vier tote Basispfade ein Release überleben lassen. Ein
  Preflight-Schritt bricht jetzt ab, wenn die Secrets fehlen: eine fehlende
  Konfiguration ist ein Fehler, keine bestandene Prüfung.

- **Ein Drift hätte jede Nacht ein neues Issue erzeugt.** Der Failure-Handler
  rief `issues.create()` ohne Prüfung auf. Eine API, die sich ändert, bleibt
  geändert — aus einem Befund wären so pro Woche sieben Issues geworden, und
  ein zugestelltes Issue-Board wird ignoriert. Der Handler sucht jetzt das
  offene Issue mit dem Label `live-tests` und kommentiert es; erst nach dem
  Schliessen legt der nächste Fehlschlag ein neues an.

### Added
- **Explizite `permissions` in `live-test.yml`** (`contents: read`,
  `issues: write`). Der Handler braucht Schreibrechte auf Issues; ohne
  Deklaration hängt das am Repo-Default, der auf read-only stehen kann — dann
  scheitert die Meldung stillschweigend genau dann, wenn sie gebraucht wird.

## [2.0.1] - 2026-08-02

### Behoben

- **`structlog` hatte keine Obergrenze, und der Index fuehrt bereits einen Major
  oberhalb der Untergrenze.** Deklariert war `structlog>=24.1.0`; auf PyPI liegt
  `26.1.0`. Das Artefakt aendert sich nicht — die Antwort des Resolvers auf
  die naechste frische Installation schon, und genau so wurde
  `swiss-energy-mcp` 0.3.3 uninstallierbar, als `mcp` 2.0.0 das Modul entfernt
  hat, das es importierte.

  Neu `structlog>=24.1.0,<27`. Die Grenze ist gemessen, nicht geraten: dieses Paket installiert
  und importiert heute gegen `structlog 26.1.0`, die Obergrenze laesst also zu,
  was nachweislich funktioniert, und stoppt nur den naechsten, unbekannten
  Major.

Ein Abhaengigkeitsbereich erreicht die Nutzenden nur ueber ein neues
Release, daher der Versions-Bump. Am Code aendert sich nichts.

## [2.0.0] – 2026-07-31

Ein Major-Release, obwohl fast alles darin eine Reparatur ist. Der Grund für
die 2: `srgssr_audio_get_shows` verlangt neu einen Pflichtparameter, und
`srgssr_weather_current` liefert Werte aus einer anderen API mit anderer
Bedeutung. Wer auf `^1.1` pinnt, bekommt keine kompatible Fortsetzung.

Was 1.1.0 tatsächlich war: 13 der 15 Tools riefen Routen auf, die es am
Gateway nicht gibt — die Basispfade `/video/v3`, `/audio/v3`,
`/forecasts/v2.0/weather` und `/polis/v1` sind dort nicht registriert, und
video/audio verwendeten unter dem korrigierten v2-Basispfad weiterhin die
v3-Unterpfade. Vollständig funktioniert hat einzig `srgssr_epg_get_programs`;
das zusammenfassende `srgssr_daily_briefing` lieferte dank Graceful
Degradation immerhin seine EPG-Hälfte und für das Wetter einen Fehler.

Alle 15 Tools sind jetzt gegen die Live-API verifiziert (Stand 2026-07-31).
Grundlage sind die OpenAPI-Specs aus dem Developer-Portal statt Rateversuche.

### Changed (BREAKING)
- **`srgssr_audio_get_shows`: `channel_id` ist neu Pflicht.** Die v2-API listet
  Radiosendungen ausschliesslich pro Kanal; eine Liste pro Unternehmenseinheit
  gibt es nicht. Gültige IDs liefert `srgssr_audio_get_livestreams`, und der
  Fehler-Hint sagt das auch. Das Tool hat dafür ein eigenes Eingabemodell
  `AudioShowsInput` statt wie bisher `VideoShowsInput` mitzubenutzen.

- **`srgssr_weather_current` meldet keine Messung mehr, sondern eine Prognose.**
  SRF Meteo v2 bietet keinen Echtzeitwert an. «Aktuell» ist jetzt das erste
  Stundenintervall der Prognose — der ehrlichste verfügbare Wert. Ein
  gleichnamiges Tool mit anderer Semantik ist ein Bruch, auch wenn die Signatur
  gleich bleibt.

- **`srgssr_video_get_shows`: neues optionales `character_filter`.** Die
  v2-API gruppiert Sendungen nach Anfangsbuchstabe und kennt keinen
  «alles»-Aufruf. Mit `character_filter` (`a`–`z` oder `#`) ist es eine
  Abfrage; ohne fächert der Server über alle 27 Buckets auf und führt
  zusammen. Der Fan-out ist der Default, weil die Alternative — still nur
  einen Buchstaben liefern — eine Teilmenge als Gesamtkatalog ausgäbe.

- **`has_more` folgt jetzt dem `next`-Cursor der API.** v2 paginiert über ein
  opakes Token statt über Offsets und meldet keine Gesamtzahl. `total` ist
  deshalb, was der Aufruf geliefert hat, und `has_more` spiegelt, ob die API
  eine Fortsetzung anbietet — statt aus `page * page_size` geschätzt zu werden.

### Added
- **3xx-Guard in `_api_get`.** Ein Basispfad, den das Gateway nicht kennt,
  wird mit `302` auf `developer.srgssr.ch` beantwortet statt mit `404`.
  `raise_for_status()` wirft darauf zwar, aber der Fehler fiel in den
  generischen Zweig von `_handle_error` und erzeugte `API-Fehler 302:` plus
  den leeren Redirect-Body: ein Statuscode und sonst nichts — kein Endpunkt,
  kein Hinweis auf die Ursache.

  Hinter dieser Meldung haben vier tote Basispfade (`/video/v3`, `/audio/v3`,
  `/forecasts/v2.0/weather`, `/polis/v1`) ein Release überlebt. Der Guard
  nennt jetzt Pfad und Redirect-Ziel und stuft es als
  «Konfigurationsfehler» ein — was ein nicht mehr existierender Basispfad
  auch ist. Gilt für Daten- und Token-Requests gleichermassen.

  Gegenprobe: ohne den Guard liefert derselbe Test `API-Fehler 302:` mit
  leerem Body, mit ihm eine Meldung, die `tv_shows/alphabetical` und das
  Redirect-Ziel nennt.

- **Sender-Register für das EPG, direkt von der API erhoben.** Die gültigen
  Sender-IDs standen bisher nirgends; `srf1` in allen Beispielen war schlicht
  falsch, und für RTS und RSI hatte niemand belastbare Werte. Der Gateway
  nennt sie selbst: eine unbekannte Station beantwortet er mit
  `400.01.004/005/006` und zählt im `info`-Feld die zulässigen Werte auf.
  Abgefragt am 2026-07-31 für alle sechs Kombinationen:

  | Unternehmenseinheit | TV | Radio |
  |---|---|---|
  | SRF | `srf-1`, `srf-2`, `srf-info` | `srf-1`, `srf-2`, `srf-2-kultur`, `srf-3`, `srf-4`, `srf-musikwelle`, `srf-virus` |
  | RTS | `rts-1`, `rts-2`, `rts-info` | `LA1ERE`, `ESPACE2`, `COULEUR3`, `OPTION_MUSIQUE` |
  | RSI | `la-1`, `la-2` | `rete-uno`, `rete-due`, `rete-tre` |

  RTS-Radio fällt aus dem Schema — Grossbuchstaben mit Unterstrich. Ein
  geratenes `rts-1` wäre dort ebenso falsch gewesen wie das alte `rts1`.

  `EPG_STATIONS` in `tools/epg.py` hält die Werte und speist zwei Stellen: die
  Tool-Description, damit das Modell gleich eine gültige ID wählt, und den
  Fehler-Hint, damit eine falsche ID in einem Schritt korrigierbar ist. Der
  bisherige Hint verwies auf `srgssr_video_get_livestreams` — ein Umweg, denn
  jene IDs stammen aus einer anderen API und müssen mit den EPG-IDs nicht
  übereinstimmen.

  **Bewusst keine Eingabe-Validierung.** Eine harte lokale Prüfung würde einen
  Request ablehnen, den die API beantworten würde, sobald SRG SSR einen Sender
  ergänzt. Echte Daten zu verweigern ist der schlechtere Fehler. Das Register
  informiert, es blockiert nicht.

### Changed
- **Polis: Jahres- und Kantonsfilter sind jetzt echte Filter.** `PolisListInput`
  bot `year_from`, `year_to` und `canton` an — **keiner dieser Parameter
  existiert in der v2-API**. Sie wurden mitgeschickt und ignoriert: Eine Frage
  nach «Abstimmungen im Kanton Bern zwischen 2010 und 2020» lieferte alles und
  sah dabei aus wie eine gefilterte Antwort. Das ist heimtückischer als ein
  Fehler, und es ist ausgerechnet die Anker-Demo-Abfrage der README.

  Die API filtert über `locationid` und `caseid`. Beides wird jetzt aufgelöst:
  Das Kantonskürzel geht über `/locations?locationtypeid=2`, der Jahresbereich
  über `/cases` in die Abstimmungstage des Zeitraums, von denen dann nur so
  viele abgefragt werden, wie die Seitengrösse verlangt. Ein unbekanntes
  Kantonskürzel ist ein Fehler statt einer stillschweigend ungefilterten
  Liste.

  `/cases?listAllCases=true` ist laut Spec langsam und «nicht öfter als einmal
  täglich» aufzurufen; die Kantons- und Fall-Listen werden deshalb sechs
  Stunden prozessweit gecacht.

- **Polis: Response-Parsing an die gemessenen Formen angepasst.** Die Spec
  lässt die `200`-Antworten leer (`content: {}`), die JSON-Schlüssel stammen
  also aus echten Antworten (2026-07-31). Sie sind XML-abgeleitet und
  uneinheitlich: Abstimmungen liegen unter `Items`, Fälle unter `Case`, Wahlen
  eine Ebene tiefer unter `Elections.Election` — ein Dict um das Array,
  weshalb eine «nimm die erste Liste»-Heuristik danebengegriffen hätte. Datum
  ist `EventDate`, Titel `Title`.

  Wahlen tragen weder Titel noch Datum: beides steht am `Case`-Objekt daneben,
  das jetzt mitgeführt wird.

- **Ein Totalausfall im Fan-out ist ein Fehler, kein leerer Katalog.**
  Schlagen alle 27 Buckets fehl, kommt eine `ToolErrorResponse` zurück. Sonst
  hätten 27 verschluckte Fehler exakt wie 27 leere Buchstaben ausgesehen und
  das Modell hätte «SRF hat keine Sendungen» berichtet. Teilausfälle liefern
  weiter, was funktioniert hat, und protokollieren `partial_result`.

- **Live-Tests entrümpelt.** `tests/test_live.py` prüfte Strings
  (`assert "TV-Sendungen" in result`), obwohl die Tools seit SDK-002
  Pydantic-Modelle zurückgeben — die Assertions konnten gegen ein `BaseModel`
  gar nicht fehlschlagen, und `_is_error` rief `str.startswith` auf einem
  Modell auf. Dazu setzten drei Tests `response_format`, ein Feld, das es seit
  SDK-002 nicht mehr gibt und das `extra="forbid"` abgelehnt hätte. Das
  Nightly, das die Pfadfehler hätte melden sollen, war damit blind. Jetzt
  typisierte Assertions auf echte Felder.

### Fixed
- **Video- und Audio-Tools auf die tatsächlichen v2-Routen umgestellt.** Der
  Basispfad war seit 1.1.0 richtig, die Pfade darunter nicht — sie stammten
  noch aus v3 und lieferten `404`. Grundlage sind jetzt die OpenAPI-Specs aus
  dem Developer-Portal (`SRGSSR Video 2.0.4`, `SRGSSR Audio 2.0.5`), nicht mehr
  Rateversuche:

  | Tool | Alt | Neu |
  |---|---|---|
  | `srgssr_video_get_shows` | `{bu}/showList` | `/tv_shows/alphabetical?bu=&characterFilter=` |
  | `srgssr_video_get_episodes` | `{bu}/showEpisodesList/{id}` | `/latest_episodes/shows/{showId}?bu=` |
  | `srgssr_video_get_livestreams` | `{bu}/channels` | `/tv_channels?bu=` |
  | `srgssr_audio_get_shows` | `{bu}/showList` | `/radioshows/byChannel?bu=&channelId=&characterFilter=` |
  | `srgssr_audio_get_episodes` | `{bu}/showEpisodesList/{id}` | `/episodeComposition/shows/{showId}?bu=` |
  | `srgssr_audio_get_livestreams` | `{bu}/channels` | `/radio/channels?bu=` |

  `bu` ist durchgehend Query-Parameter statt Pfadsegment. Episoden liegen unter
  `episodeComposition` statt `episodeList`; die alten Feldnamen bleiben als
  Fallback.

- **Wetter-Tools auf die SRF-Meteo-v2-API umgestellt.** `WEATHER_BASE` zeigte
  auf `/forecasts/v2.0/weather` — einen Basispfad, den das Gateway nicht kennt
  (`302` aufs Developer-Portal). Laut Spec `SRF Weather 2.0.1` ist es
  `/srf-meteo/v2`.

  Der Umbau geht tiefer als ein Pfadwechsel, weil v2 anders geschnitten ist:
  Es gibt **keine getrennten `current`-, `24hour`- und `7day`-Endpunkte**. Ein
  einziger Aufruf `/forecastpoint/{geolocationId}` liefert `days`,
  `three_hours` und `hours` zusammen; die drei Tools schneiden daraus
  verschiedene Arrays.

  Auch die Feldnamen sind andere: flach und in Grossbuchstaben (`TTT_C`,
  `RRR_MM`, `FF_KMH`, `DD_DEG`, `RELHUM_PERCENT`, `TN_C`/`TX_C`,
  `symbol_code`, `date_time`) statt der verschachtelten
  `values.ttt.value`-Form. `_extract_value` entfällt damit.

  Die Standortsuche liegt neu auf `/geolocationNames` und kennt keinen
  kombinierten Suchbegriff: Postleitzahlen gehen an `zip`, alles andere an
  `name`. Die Antwort kommt mal als Array, mal als einzelnes Objekt — beides
  wird normalisiert. Zurückgegeben wird die **geolocation**-ID, nicht die ID
  des Namenseintrags, denn nur erstere funktioniert am Forecast-Endpunkt.

- **Wetter: die Koordinaten taugen nicht als `geolocationId`.** Die Spec
  beschreibt den Pfadparameter als `'[lat],[lon]'` auf vier Nachkommastellen,
  was sich liest, als könnte man sie direkt einsetzen. Gemessen am 2026-07-31:
  `/forecastpoint/47.3769,8.5417` antwortet mit `404`. Die Koordinaten werden
  jetzt zuerst über `/geolocations` in eine Stations-ID aufgelöst; findet sich
  keine, ist das ein Fehler statt einer leeren Prognose. Eine explizit
  übergebene `geolocation_id` spart den Zusatz-Request.

- **Polis-Tools auf `polis-api/v2` umgestellt.** `POLIS_BASE` zeigte auf
  `/polis/v1` — ein Basispfad, den das Gateway nicht kennt. Sechs Varianten
  hatte ich erfolglos durchprobiert; die Spec `SRGSSR Polis 2.0.2` nennt
  `/polis-api/v2`, credential-frei bestätigt (`401` statt `302`).

- **Polis-Jahresfilter las die falschen vier Ziffern.** Der zweite Live-Lauf
  holte 570 Abstimmungstage und wählte davon keinen einzigen für 2020–2024 aus
  — ohne Fehler, weil die Daten sich ja lesen liessen. Nur eben falsch.

  Die API ist durchgehend .NET-XML-abgeleitet (PascalCase,
  `EventDateSpecified`-Flags), und dazu gehört die Datumsform
  `/Date(1601164800000)/`. Die ersten vier Ziffern daraus ergeben **1601** —
  eine plausibel aussehende Jahreszahl, die jeden Filter passiert und dabei
  jeden Treffer ausschliesst. Aus einem vollständigen Datensatz wurde so ein
  leerer Zeitraum, ohne dass irgendwo etwas rot wurde.

  `_year_of` versteht jetzt beide Formen — ISO-Strings und
  Epoch-Millisekunden — und prüft das Ergebnis gegen 1800–2100. Ein Wert
  ausserhalb gilt als nicht lesbar und löst denselben `case_dates_unparseable`
  -Fehler aus wie ein fehlendes Datum, statt sich als Filter zu tarnen.

- **Polis: unlesbare Falldaten sind ein Fehler, kein leerer Zeitraum.** Lässt
  sich aus vorhandenen Fällen *kein einziges* Datum lesen, wird das gemeldet
  und die Feldnamen landen im Log unter `case_dates_unparseable` — statt als
  «keine Abstimmungen in diesem Zeitraum» durchzugehen. Daten, die sich lesen
  lassen und nur ausserhalb des Bereichs liegen, bleiben ein legitimes leeres
  Ergebnis.

- **Fehler-Hints erscheinen jetzt auch bei `400`, nicht nur bei `404`.** Eine
  unbekannte Sender-ID beantwortet das EPG mit `400`, nicht mit `404` — der
  Hint, der genau für diesen Fall geschrieben ist, hätte den Aufrufer also nie
  erreicht. `400` heisst wie `404` «deine Eingabe war falsch», und erst der
  Hint macht das reparierbar. Andere Statuscodes bleiben unberührt, inklusive
  Test dafür.

- **Live-Tests scheiterten an `RuntimeError: Event loop is closed`.** Der
  geteilte `httpx.AsyncClient` wird einmal erzeugt und für die Prozesslaufzeit
  gehalten — richtig für einen Server, falsch unter pytest-asyncio, das jedem
  Test einen frischen Event-Loop gibt. Ab dem zweiten Test erbte der Lauf einen
  Client, dessen gepoolte Verbindungen zu einem bereits geschlossenen Loop
  gehörten.

  Das sah aus wie eine kaputte API und war keine: sechs der acht
  Fehlschläge im ersten echten Live-Lauf gingen darauf zurück, nicht auf die
  Endpunkte. Eine Autouse-Fixture schliesst den Client jetzt nach jedem Test,
  analog zum bestehenden DNS-Pin-Reset.

- **Zwei Live-Tests prüften noch Strings** (`assert "Wahlen" in result`,
  `assert "Volksabstimmungen" in result`) — übersehen bei der Umstellung auf
  typisierte Returns. Gegen ein `BaseModel` iteriert `in` über die Feldnamen
  und kann nie zutreffen.

### Security
- **Die `live_credentials`-Fixture gab Key und Secret zurück.** pytest druckt
  Fixture-Werte in jeden Fehlerbericht, also standen beide im Klartext zuoberst
  in der Ausgabe jedes fehlschlagenden Live-Tests — und solche Ausgaben landen
  in Issues, Chats und Bug-Reports. Kein Test hat den Rückgabewert je benutzt;
  die Tools lesen die Zugangsdaten selbst aus der Umgebung. Die Fixture gibt
  jetzt nichts mehr zurück.

- **Egress-Allowlist wieder bei genau einem Host — und die Doku stimmt dazu.**
  Mit dem Endpunkt-Fix in 1.1.0 war `srgssr-prod.apigee.net` in `ALLOWED_HOSTS`
  gelandet; dorthin gingen seither die Basic-Auth-Client-Credentials. Die
  Sicherheitsdokumentation nannte an fünf Stellen weiterhin `{"api.srgssr.ch"}`
  als vollständige Allowlist — sie beschrieb also eine engere Vertrauensgrenze,
  als der Code zog.

  Mit echten Credentials nachgemessen: **beide Token-Endpunkte liefern 200, und
  beide Tokens verhalten sich auf allen 14 geprüften Endpunkten identisch**
  (Video, Audio, EPG, Wetter, Polis, jeweils Status und Response-Grösse
  gleich). Der zweite Host war nie nötig. Die Begründung in PR #46 stützte sich
  auf die Fault-Meldung `"Invalid access token"` — die der Gateway aber auf
  *jeden* unauthentifizierten Request an einen v2-Basepath liefert, also kein
  Beleg für einen Issuer-Mismatch ist. Die tatsächliche Ursache lag bei den
  Pfaden.

  Der Host ist damit wieder draussen, statt nur dokumentiert zu sein: keine
  Client-Credentials mehr an multi-tenant-Infrastruktur unter Google-Betrieb.
  `test_allowed_hosts_is_pinned` pinnt die Menge jetzt explizit auf
  `{"api.srgssr.ch"}` — die bestehenden Wächter-Tests prüften nur
  *Mitgliedschaft* und werden durch jede Erweiterung per Konstruktion grün, sie
  konnten den neuen Egress-Zielhost gar nicht bemerken.

  Für Betreiber relevant: `docs/network-egress.md` liefert
  Kubernetes-NetworkPolicy-, Cilium-FQDN-, AWS-Security-Group- und
  Cloudflare-Zero-Trust-Beispiele. Wer sie unter 1.1.0 übernommen hätte, hätte
  den Token-Endpunkt ausgesperrt und damit jeden Request.

## [1.1.0] – 2026-07-30

### Fixed
- **API-Basispfade und EPG-Endpunkt korrigiert** (Basis: PR #46 von @aburossi).
  `/video/v3` und `/audio/v3` sind bei Apigee nicht mehr als Basepath
  registriert — sie antworten mit **302 auf `developer.srgssr.ch`**, exakt wie
  ein frei erfundener Pfad. Der Aufrufer sah davon nur `API-Fehler 302:` samt
  leerem Redirect-Body — Statuscode und sonst nichts. Neu
  `/videometadata/v2` und `/audiometadata/v2`.

  *Korrektur (2026-07-31):* Dieser Eintrag behauptete ursprünglich,
  `raise_for_status()` greife bei 302 nicht und `resp.json()` sei auf HTML
  gelaufen. Das stimmt nicht — httpx wirft auch bei 3xx. Der Fehler landete im
  generischen Zweig von `_handle_error`, nicht in einem `JSONDecodeError`. Am
  Befund und am Fix ändert das nichts, an der Begründung schon.

  Das EPG adressiert einen Tag über `/{bu}/{tv|radio}/stations/{station}` —
  Unternehmenseinheit und Sendertyp sind Pfadsegmente, nicht Query-Parameter.
  Dafür kommt `broadcast_type` (`tv`/`radio`, Default `tv`) als neues Feld an
  `srgssr_epg_get_programs`. Die Antwort heisst `programs` (nicht
  `programList`) und trägt die Zeit in `dateTimes.startTime`, den Text in
  `shortDescription`/`longDescription`; die alten Feldnamen bleiben als
  Fallback erhalten.

  Die `epg://{bu}/{channel_id}/{date}`-Resource hing am selben alten Pfad und
  wird mitgezogen. URL-Bau und Programm-Extraktion liegen jetzt in
  `_epg_station_url()` / `_extract_raw_programs()` in `tools/epg.py`, die sich
  Tool und Resource teilen — die beiden Oberflächen können nicht mehr auf
  verschiedene Endpunkte auseinanderlaufen. Die Resource-URI hat kein Feld für
  den Sendertyp und ist damit TV-only; für Radio das Tool verwenden. Das steht
  jetzt auch in der Resource-Beschreibung.

  Sender-IDs folgen der Stations-Schreibweise (`srf-1` statt `srf1`);
  Tool-Beispiele, Prompt-Default, READMEs, `EXAMPLES.md` und der Live-Test sind
  nachgezogen.

  Die EPG-Mocks in `tests/test_unit.py` matchen exakte URLs statt eines
  Präfix-Patterns — ein Mock, der jeden Pfad unter `EPG_BASE` akzeptiert, wäre
  über den nicht migrierten Resource-Aufruf grün durchgelaufen. Drei neue
  Tests decken die Station-Response-Form, den `radio`-Pfadsegment-Fall und den
  Endpunkt der Resource ab.

### Removed
- **`fastmcp` als Abhängigkeit entfernt — nichts importierte es.** Es war ein
  Rest aus der Zeit, in der dieser Server `mcp` transitiv darüber bezog; mit
  der direkten `mcp`-Deklaration wurde es überflüssig und blieb trotzdem
  stehen. Nichts schlug fehl, deshalb fiel es nicht auf.

  Gemessen in frischen venvs, nur Runtime-Abhängigkeiten: **84 → 44 Pakete**,
  also 40 weniger, und keines kommt hinzu. Was mit verschwindet, ist der Punkt:
  `redis` und `burner-redis`, `py-key-value-aio`, `pydocket`,
  `prometheus_client`, `keyring`/`SecretStorage`/`jeepney`, `Authlib`,
  `joserfc`, `websockets`, `cronsim`, `jsonschema-path`. Ein Redis-Client, ein
  Keyring-Stack und eine OAuth-Bibliothek wurden in einen read-only Server über
  öffentliche Daten installiert, wegen einer ungenutzten Zeile.

  `tests/test_dependencies.py` hält das offen in beide Richtungen: der Test
  prüft *Gleichheit* von „deklariert" und „importiert", nicht bloss Abwesenheit.
  Ein legitimer Wiedereinzug von `fastmcp` verlangt also die Deklaration zurück,
  statt den Test zu löschen. Ein zweiter Test prüft den Scanner selbst gegen
  `mcp`, damit ein kaputter Import-Scan nicht jede Gleichheit trivial erfüllt.
  Beide Richtungen sind mutationsgetestet.

  Die Dependabot-Gruppen nennen `fastmcp` nicht mehr — das Pattern wäre mit der
  Abhängigkeit toter Code geworden.

  Geprüft: 162 passed / 14 deselected (156 plus die sechs neuen Tests),
  Coverage 96.7 % gegen das 80-%-Gate, `ruff check src/` clean, und ein Install
  in einem frischen venv startet den Server mit allen 15 Tools. Kein
  `yaml`-Import im Projekt, obwohl `PyYAML` mit wegfällt.

### Changed
- **Migration auf die `mcp` 2.x Server-API.** Pin von `>=1.28.1,<2` auf
  `>=2.0.0,<3`. Die Untergrenze ist hart: 2.0.0 hat `mcp.server.fastmcp` ohne
  Kompatibilitätsschicht entfernt, dieser Code läuft also gar nicht mehr auf
  1.x — ein `>=1.x`-Bereich würde einen Resolver eine Version wählen lassen,
  die beim Import scheitert. `FastMCP` → `MCPServer`.

  Bestehende Clients sehen keinen Unterschied: der Legacy-`initialize`-Handshake
  deckelt weiterhin bei 2025-11-25 — nachgemessen, nicht aus einem
  Konstantennamen geschlossen; wer `2026-07-28` anfragt, bekommt `2025-11-25`
  zurück. mcp 2.x bedient über denselben Server aber eine zweite, „moderne"
  Ära (Per-Request-Envelope; die erste Anfrage des Clients entscheidet), die
  2026-07-28 erreicht. Ein 2.x-Client verhandelt also die neuere Revision. Kein
  Bruch, aber auch kein Protokoll-No-op.

  `PROTOCOL_VERSION` bleibt bei `2025-06-18` — der Guard gegen
  `SUPPORTED_PROTOCOL_VERSIONS` (jetzt `mcp.types.version` statt
  `mcp.shared.version`) hält, der Wert ist also weiter gültig.

- **`_build_mcp()` → `_transport_kwargs()`.** `MCPServer.settings` trägt
  `host`/`port`/`mount_path` nicht mehr; sie sind `run()`-Argumente. Die alte
  Zuweisung ist kein stiller No-op, sondern wirft `ValueError` — ein Test hält
  beides fest, damit der Grund für die Indirektion nicht verloren geht.

  `mount_path` hat in 2.x keine Entsprechung. In 1.x schrieb es nur den
  *angekündigten* Message-Endpoint um, während die Route unpräfixiert blieb —
  korrekt allein dann, wenn eine äussere ASGI-App den Server unter diesem
  Präfix einhängt. 2.x nutzt einen Wert für beides, also bildet
  `SRGSSR_MCP_MOUNT_PATH` auf `message_path` ab, wodurch die Route mitwandert.
  Für `streamable-http` wurde die Einstellung bereits in 1.x ignoriert
  (`run()` gab sie nie an `run_streamable_http_async` weiter); sie bleibt
  ignoriert, denn ein Durchreichen wäre jetzt ein `TypeError` statt eines
  stillen No-ops.

  Geprüft: 156 passed / 14 deselected gegen die 1.x-Baseline von 152 — die
  Differenz sind genau die fünf neuen Tests minus dem einen ersetzten.
  `ruff check src/`, Coverage-Gate (96.7 % gegen 80 %) und ein Install in
  einem frischen venv sind grün.

### Fixed
- **Declared `mcp` explicitly and capped it at `<2`.** This server imports
  `mcp.server.fastmcp`, but never declared `mcp` — it arrived transitively via
  `fastmcp`. `mcp` 2.0.0, published 2026-07-28, removed that module, and the
  only reason installs still work today is an upper bound inside `fastmcp-slim`,
  a package this project never names. The dependency that is actually imported
  is now declared and bounded here rather than left to someone else's resolver.

- **User-Agent no longer reports a stale version.** Three numbers had drifted
  apart: `pyproject.toml` said `1.0.3`, `__init__.__version__` said `0.1.0`, and
  the hard-coded `USER_AGENT` in `_http.py` said `1.0.0`. Every request to the
  SRG SSR APIs carried the stale value. `__version__` now comes from the
  installed distribution metadata (`importlib.metadata`, generated from
  `pyproject.toml`) and the User-Agent is derived from it. Guarded by
  `tests/test_version.py`.

## [1.0.0] – 2026-05-06

Erste stabile Release. Sämtliche Findings des `mcp-audit-skill v0.5.0`-Audits
(`audits/2026-05-05T041445-Z-srgssr-mcp/`) sind adressiert; der Server gilt
als production-ready. Diese Release enthält einen **Breaking Change** beim
Wire-Format der Tool-Returns (SDK-002 Option A — siehe unten); Konsumenten
früherer 0.x-Versionen müssen ihre Parsing-Logik anpassen.

### Changed (BREAKING)
- **Tool Returns (SDK-002, Option A):** **BREAKING CHANGE** — alle 15 Tools und beide Resources liefern jetzt typisierte Pydantic-`BaseModel`-Returns statt Markdown- oder JSON-Strings. Konkret:
  - Neues Modul `src/srgssr_mcp/_models.py` mit `ProvenanceFields`-Mixin (source/license/provenance_url/fetched_at) und 16 Response-Models (`WeatherCurrentResponse`, `EpgProgramsResponse`, `VotationsResponse`, `DailyBriefingResponse`, `ToolErrorResponse`, …)
  - Tool-Signaturen: `-> str` → `-> XYZResponse | ToolErrorResponse`. FastMCP exponiert dadurch automatisch ein `outputSchema` pro Tool im `tools/list`-Manifest, das MCP-Clients für präzise Folge-Calls nutzen können.
  - `response_format`-Field wurde aus allen Input-Models entfernt — JSON ist jetzt das einzige Wire-Format. Markdown-Rendering ist die Aufgabe des Konsumenten (LLM-Clients rendern strukturierte JSON-Daten gut).
  - Resources (`epg://{bu}/{channel_id}/{date}`, `votation://{votation_id}`): mime_type wechselt von `text/markdown` zu `application/json`; Inhalt ist die JSON-Serialisierung des entsprechenden Response-Models.
  - Aggregation (`srgssr_daily_briefing`) returnt `DailyBriefingResponse` mit `weather` und `epg` als typisierte Sub-Responses (jede entweder Erfolgs-Response oder `ToolErrorResponse`); die Graceful-Degradation-Garantie bleibt erhalten.
  - **Migration:** Konsumenten, die Markdown-Output erwarteten, müssen entweder (a) auf JSON umstellen (z.B. `result.model_dump()` in Python, JSON-Parser im LLM-Prompt), oder (b) den alten Markdown-Modus aus früheren Versionen pinnen.
  - Adressiert Audit-Findings SDK-002 (medium, FAIL→PASS) und CH-004 (medium, partial→PASS): Provenance ist jetzt strukturell garantiert auf jedem Return-Pfad inkl. Empty-Result und Error-Cases. `_provenance.py` (alter Footer/Envelope-Helper aus PR #31) wurde entfernt; die provenance lebt jetzt in `_models.py`.

### Security
- **Secret Hygiene (ARCH-005):** `Settings.consumer_key` und `Settings.consumer_secret` sind jetzt als `pydantic.SecretStr` typisiert (vorher `str`) und werden in `repr()` / `str()` / Pydantic-Serialisierung als `**********` maskiert — verhindert akzidentelles Klartext-Leak via Logging. `require_credentials()` unwrappt erst am Boundary via `get_secret_value()`. `.gitignore` erweitert um `.env`, `.env.local`, `.env.*.local`, `secrets/`, `credentials/`, `*.pem`, `*.key`. Neu: `.env.example` als kanonisches Template, `.github/workflows/secret-scan.yml` mit gitleaks. Adressiert Audit-Finding ARCH-005 (critical).
- **DNS-Rebinding-Mitigation (SEC-005):** Process-weiter TTL-Cache (5 min) für DNS-Resolutions in `_validate_url_safe`. Auf dem Hot-Path werden subsequente Aufrufe für denselben Hostnamen ohne erneutes `socket.getaddrinfo` bedient; die cached IP hat bereits die SSRF-Blocklist-Prüfung passiert. Single-source-of-truth-Cache zwischen Validation und (potentiell) Connection-Pooling. Reduziert das duplicate-Resolution-TOCTOU-Fenster, das im Audit-Finding SEC-005 (high) als Hauptanliegen geflaggt war. Volle TOCTOU-Eliminierung erfolgt per Layer-2 (Egress-Proxy via Stripe Smokescreen — siehe neue Sektion in `docs/network-egress.md`).
- **Secret Storage Documentation (SEC-013):** Neue Datei `docs/secret-management.md` dokumentiert den aktuellen Stage-1-Reife (Plain Env-Var) inkl. Akzeptanz-Begründung (Public Open Data, single-tenant, read-only) und Eskalations-Triggern auf Stage 3 (managed Secret Manager) bei Cloud-Deployment, Multi-Tenancy, Write-Pfaden oder PII. `lru_cache(maxsize=1)` auf `get_settings()` durch bounded **5-Minuten-TTL-Cache** ersetzt — rotierte Upstream-Credentials werden jetzt innerhalb von 300 s aktiv statt erst beim Process-Restart. Adressiert Audit-Finding SEC-013 (high).
- **Egress-Allowlist-Dokumentation (SEC-021):** Die Code-Layer-Egress-Allowlist (`ALLOWED_HOSTS = {"api.srgssr.ch"}` in `_http.py`, gemeinsam mit SEC-004 SSRF-Defense bereits implementiert) ist jetzt explizit in `README.md` und `README.de.md` als eigener «Security: Egress Allowlist» / «Sicherheit: Egress-Allowlist»-Abschnitt dokumentiert (Allowed Hosts, Erweiterungsprozedur, Pointer auf Tests). Neue Datei `docs/network-egress.md` beschreibt den Network-Layer-Defense-in-Depth-Plan (Kubernetes NetworkPolicy mit FQDN-Egress via Cilium, AWS Security Group, Cloudflare WARP Zero Trust) für zukünftige `sse`/`streamable-http`-Deployments — für den aktuellen `stdio`-Transport nicht anwendbar (Prozess läuft im User-Kontext des MCP-Clients). Neues Audit-Finding `audits/2026-04-30-srgssr-mcp/findings/SEC-021-egress-allowlist.md` dokumentiert den `resolved`-Status mit Test-Matrix.
- **Input Validation Hardening (SEC-018):** Alle 10 Pydantic-Tool-Input-Models (`EpgProgramsInput`, `AudioEpisodesInput`, `PolisListInput`, `PolisResultInput`, `VideoShowsInput`, `VideoEpisodesInput`, `VideoLivestreamsInput`, `WeatherSearchInput`, `WeatherForecastInput`, `DailyBriefingInput`) laufen jetzt im Pydantic-`strict`-Mode (keine implizite Type-Coercion `"5"` → `5`); `extra="forbid"` war bereits vorhanden. Zusätzlich wurden Pattern-Constraints für alle freien String-Felder ergänzt: `channel_id`, `show_id`, `votation_id`, `geolocation_id` akzeptieren nur `^[A-Za-z0-9_-]+$` (blockiert Path-Traversal, URL-Injection, SQL-Metacharacter, Whitespace), `canton` nur `^[A-Za-z]{2,4}$`, `query` (Wettersuche) nur `^[\w\s.\-']+$` (Unicode-aware, blockiert HTML/Script-Payloads). Verteidigt gegen Tool-Boundary-Injection-Angriffe via MCP-Inputs. 23 neue Unit-Tests in `tests/test_unit.py` decken Strict-Mode-Enforcement, Extra-Field-Rejection und alle Pattern-Constraints ab.
- **SSRF Defense (SEC-004 + SEC-021):** Jeder ausgehende HTTP-Request in `_http.py` durchläuft jetzt `_validate_url_safe()` und wird blockiert, wenn (a) das Schema nicht `https` ist, (b) der Hostname nicht in `ALLOWED_HOSTS = {"api.srgssr.ch"}` (Egress-Allowlist) liegt, oder (c) eine der vom Hostname aufgelösten IPs in einer der gesperrten Ranges fällt (RFC1918 privat, Loopback, Link-Local inkl. `169.254.169.254` Cloud-Metadata, CGNAT, Multicast, Reserved sowie die IPv6-Pendants ULA/Link-Local/Loopback/Mapped). Defense-in-Depth gegen DNS-Rebinding und gegen zukünftige Code-Pfade, die URLs aus weniger vertrauenswürdiger Eingabe konstruieren. Aufrufstellen sind `_get_access_token` (OAuth-Token-Endpoint) und `_api_get` (alle Tool-Calls). Verstöße werden als `ValueError` propagiert und durch `_handle_error` zu `Konfigurationsfehler: …` lokalisiert, sodass keine internen Netz-Details an den MCP-Client gelangen. 20 neue Unit-Tests in `tests/test_unit.py` decken HTTPS-Enforcement, Allowlist, alle blockierten IP-Kategorien (inkl. IPv6 und gemischter A/AAAA-Antworten), DNS-Resolver-Fehler und die Integration in `_api_get` / `_safe_api_get` ab.

### Added
- **Lifespan + Connection Pooling (SDK-001):** Neuer `@asynccontextmanager`-Lifespan in `_app.py` ownt einen Process-weit geteilten `httpx.AsyncClient`. `_api_get` und `_get_access_token` nutzen den shared Client (vorher: pro Tool-Call ein neuer `async with httpx.AsyncClient(…)`). Das schaltet HTTP-Connection-Pooling an — kein TCP-Handshake plus TLS-Setup pro Request mehr — und schliesst den Resource-Lifecycle sauber ab beim Server-Shutdown. `asyncio.Lock` schützt erste Client-Erzeugung gegen Race bei `asyncio.gather`-Fan-out, ebenso die initiale OAuth-Token-Refresh-Race. Adressiert Audit-Finding SDK-001 (high, FAIL→PASS) — war der Production-Blocker.
- **Context Injection (SDK-003):** Alle 15 Tools haben jetzt einen optionalen `ctx: Context | None = None`-Parameter. Tools emittieren `await ctx.info(...)` bei Invocation und `srgssr_daily_briefing` zusätzlich `await ctx.report_progress(0/2)` bzw. `(2/2)` um den `asyncio.gather`-Fan-out — MCP-Clients sehen während der Cross-Domain-Aggregation Lebenszeichen. Default ist `None`, daher non-breaking für direkte Funktionsaufrufe (z.B. Tests). Adressiert Audit-Finding SDK-003 (medium, FAIL→PASS).
- **Error Hardening (OBS-001 / OBS-002):** Default-Fallback in `_handle_error()` gibt nicht mehr `str(e)` durch — interne Hostnames, IP-Adressen oder Socket-Details (`gaierror`) bleiben jetzt im strukturierten Server-Log via `logger.error(..., exc_info=e)` und erreichen den LLM-Client nicht mehr. Verhindert Information-Disclosure bei unerwarteten Exceptions. Adressiert Audit-Findings OBS-001 (high) und OBS-002 (high).
- **Docs (OPS-003):** Neue README-Sektion «Development Phase» / «Entwicklungsphase» (EN/DE) deklariert den Server explizit als **Phase 1: Read-only Wrapper** und listet die Phase-1-Abschlusskriterien als Checkliste (14 Tools, OAuth2, bilinguale Doku, Test-Suite via OPS-001, Structured Logging via OBS-003; ausstehend: Production-ready Error-Handling). Phase 2 (Write) ist als *nicht geplant* markiert — die SRG SSR APIs sind per Vertrag read-only. Phase 3 (Multi-Agent) wird auf User-Feedback-getriebene Re-Evaluation aufgeschoben.
- **Observability (OBS-003):** Structured logging via `structlog` mit JSON-Output auf stderr und RFC-5424-Severity-Stufen (debug/info/notice/warning/error/critical/alert/emergency). Jeder Tool-/Resource-Aufruf bindet Kontext (`tool`, `business_unit`, `channel_id`, `query`, …) und emittiert `tool_invoked`/`tool_succeeded`/`tool_failed`-Events; OAuth-Token-Refresh und Server-Lifecycle werden ebenfalls geloggt. Stdio-Transport bleibt sauber (stdout für JSON-RPC, Logs auf stderr). Konfiguration via `SRGSSR_LOG_LEVEL` (Default `info`). Neue `tests/test_logging.py` mit 9 Tests; neue Dependency `structlog>=24.1.0`.

### Changed
- **Architecture (ARCH-012):** **MCP `protocolVersion` pinned to `2025-06-18`** (vorher SDK-Default). Die Spec-Version ist als `PROTOCOL_VERSION`-Konstante in `src/srgssr_mcp/_app.py` explizit verankert und wird beim Import gegen die `SUPPORTED_PROTOCOL_VERSIONS` des installierten MCP-SDK validiert — ein SDK-Upgrade, das die gepinnte Spec-Revision nicht mehr unterstützt, schlägt sofort beim Start fehl statt still die Wire-Semantik zu ändern. README erhält eine «MCP Protocol Version»-Sektion mit Update-Policy; Dependabot wartet die `mcp`/`fastmcp`-Dependencies monatlich.
- **Architecture (ARCH-011):** `server.py` (~1900 Zeilen) wurde in fokussierte Module aufgeteilt: `config.py` (Settings), `_http.py` (OAuth/HTTP-Plumbing), `_app.py` (FastMCP-Instanz + Enums) sowie `tools/{weather,video,audio,epg,polis,aggregation,resources,prompts}.py` mit jeweils einem Tool-Cluster. `server.py` ist jetzt ein dünner Entry-Point, der die Tool-Module zur Registrierung importiert und alle bestehenden Symbole für Rückwärtskompatibilität re-exportiert. Public API (`from srgssr_mcp.server import …`) bleibt unverändert; alle 78 Unit-Tests passieren weiter.

### Added
- **Architecture (ARCH-008):** Server nutzt jetzt alle drei MCP-Primitive. Neue **Resources** mit URI-Templates für stabile, cache-freundliche Daten: `epg://{bu}/{channel_id}/{date}` für EPG-Tagesprogramme (SRF/RTS/RSI) und `votation://{votation_id}` für abgeschlossene Schweizer Volksabstimmungen. Neue **Prompts** für wiederkehrende Workflows: `analyse_abstimmungsverhalten` (Stadt-Land/Sprachregionen/Kantone-Fokus) und `tagesbriefing_kanton` (Wetter + EPG für eine Stadt). Tools bleiben für parametrisierte Suchen erhalten.

### Changed
- **Architecture (ARCH-004):** Konfiguration wurde auf Pydantic `BaseSettings` umgestellt (`srgssr_mcp.server.Settings`). Credentials und Transport (`stdio` / `sse` / `streamable-http`) werden zentral aus Environment-Variablen gelesen (`SRGSSR_CONSUMER_KEY`, `SRGSSR_CONSUMER_SECRET`, `SRGSSR_MCP_TRANSPORT`, `SRGSSR_MCP_HOST`, `SRGSSR_MCP_PORT`, `SRGSSR_MCP_MOUNT_PATH`). `main()` wählt den Transport zur Laufzeit; Tools bleiben transport-agnostisch.
- **UX (ARCH-003):** `srgssr_weather_search_location` führt bei leerem Resultat automatische Retries mit normalisierten Query-Varianten (ASCII-gefaltet, lowercase) aus — «Zurich» trifft jetzt «Zürich». Bei finaler Leere werden versuchte Varianten und Suggestions (PLZ, Diakritika) zurückgegeben.
- **UX (ARCH-003):** 404-Antworten in ID-Lookup-Tools (`srgssr_video_get_episodes`, `srgssr_audio_get_episodes`, `srgssr_polis_get_votation_results`, `srgssr_epg_get_programs`) verweisen jetzt auf das passende Listing-Tool zur ID-Auflösung.
- **UX (ARCH-003):** Listen-Tools (`srgssr_video_get_shows`, `srgssr_audio_get_shows`, beide Livestream-Tools, `srgssr_polis_get_votations`, `srgssr_polis_get_elections`) liefern bei leerem Resultat strukturierte Vorschläge (alternative Business Units, Filter lockern).
- **Docs (OPS-002):** Architecture-Diagramm in README.md/README.de.md auf Tool-Cluster-Layout (Weather/EPG/Polis/Video/Audio) umgestellt
- **Docs (OPS-002):** «Known Limits» / «Bekannte Limits» Sektion ergänzt um Rate Limits, Data Freshness (EPG ≤ 6h Verzögerung), Historical Data (Polis ab 1900) und Geo-Restriction

## [0.1.0] - 2026-03-29

### Added
- Initial release
- 12 Tools für SRG SSR APIs: SRF Wetter (4), Video (3), Audio (3), EPG (1), Polis/Demokratie (3)
- Unterstützung für SRF, RTS, RSI, RTR, SWI
- Historische Abstimmungs- und Wahldaten seit 1900 via Polis-API
- OAuth2-Authentifizierung für SRG SSR Developer APIs
- Dual-Transport: stdio (lokal) + Streamable HTTP (Cloud)

## [0.1.0] – 2026-03-29

### Neu
- **14 Tools** in 5 thematischen Clustern
- **Wetter (4):** `srgssr_weather_search_location`, `srgssr_weather_current`, `srgssr_weather_forecast_24h`, `srgssr_weather_forecast_7day`
- **Video (3):** `srgssr_video_get_shows`, `srgssr_video_get_episodes`, `srgssr_video_get_livestreams`
- **Audio (3):** `srgssr_audio_get_shows`, `srgssr_audio_get_episodes`, `srgssr_audio_get_livestreams`
- **EPG (1):** `srgssr_epg_get_programs`
- **Polis (3):** `srgssr_polis_get_votations`, `srgssr_polis_get_votation_results`, `srgssr_polis_get_elections`
- Unterstützung für alle SRG SSR Unternehmenseinheiten: SRF, RTS, RSI, RTR, SWI
- Historische Abstimmungs- und Wahldaten seit 1900 via Polis-API
- OAuth2 Client Credentials mit automatischem Token-Caching
- Duale Transport-Unterstützung: stdio (lokal) und Streamable HTTP (Cloud)
- Paginierungsunterstützung für alle Listen-Tools
- GitHub Actions CI für Python 3.11–3.13
- Bilinguales README (DE/EN) und CONTRIBUTING (DE/EN)

### Quellen
- SRG SSR PUBLIC API V2 via [developer.srgssr.ch](https://developer.srgssr.ch)
