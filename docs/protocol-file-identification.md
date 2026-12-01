# Protokoll-Datei-Identifikation und Ergebnisextraktion

_Version: 2026-12-01 · Implementierung: `src/update/pgProtocolClassify.py`
(Change: `protocol-detection-handling`)_

Dieses Dokument beschreibt, **wie eine Datei anhand ihrer Identifikation als
Protokoll erkannt wird** (drei neue `File`-Spalten) und **wo die Regelwerte
instance-spezifisch angepasst werden müssen**, wenn die Anwendung auf einer
anderen Instanz (andere Kommune, anderes OParL-Schema, andere Sprache)
deployt wird. Alle Zahlen in Abschnitt 9 sind Karlsruher
Kalibrierungsreferenzen (2026-12-01) und keine universellen Werte.

## 1. Ergebnis-Spalten

| Spalte | Typ | Bedeutung |
| --- | --- | --- |
| `File.isProtocoll` | `boolean NULL` | Tri-State: `true` = Protokoll, `false` = bekannt *kein* Protokoll (Name-Familien-Regel traf zu), `NULL` = unbekannt (Fail-open) |
| `File.protocolResult` | `text NULL` | Wörtliches Abstimmungs-/Beschlussergebnis (nur bei `SingleResult`) |
| `File.protocolResultScope` | `text NULL` | `SingleResult` \| `MultiResult` \| `Unklar` |

Kein Schreibpfad berührt Roh-Textspalten (`teaser`, `text`) — nur diese drei
Spalten. Gesichert über die SHA-256-Basisdatei
`tmp/pii_redact/dump_raw_baseline/manifest.json` (Vergleich nach jedem Lauf).

## 2. Wo die Klassifikation läuft

1. **Geplante Update-Phase** `protocols` (BEST_EFFORT) in
   `src/riskiUpdate.py`, registriert *nach* `pii_masks`. Voller Backfill +
   Ergebnis-Extraktion **ohne Budget** (unbudgetiert seit Abschluss von
   task 4.3); idempotent — bereits gescopete Dateien werden übersprungen,
   NULL-Scope-Dateien werden vervollständigt.
2. **CLI/Manuell**:
   `/home/agent/bin/python src/update/pgProtocolClassify.py
   [--apply] [--extract] [--extract-limit N (optional)] [--sid S] [--limit N]`
3. **Write-time pro Datei** (Ingest-Parität zum PII-Maskierungs-Hook):
   `pgChunks.store_chunks` ruft `classify_sid(dbapi_conn, sid)` auf, nachdem
   die Chunks der Datei geschrieben wurden — gleiche Transaktion,
   SAVEPOINT-gesichert, **ohne LLM** (deterministische Regeln + Kettenauswertung
   nur). Einzelergebnisse ohne strukturierte Kette bleiben NULL und werden
   vom nächsten geplanten Lauf vervollständigt (seit task 4.3 unbudgetiert).
   Fehler im Hook rollen nur zum SAVEPOINT zurück — Ingest bricht nie.

## 3. Regelkette (Präzedenz) für `isProtocoll`

Ausgeführt in `Classifier.classify(sid, name, content_sids)`. Erster Treffer
gewinnt; danach keine weitere Regel mehr.

1. **Meeting-Link-Tabellen → `true`** (`link_meeting`)
   Datei ist in `Meeting__resultsProtocol__File` **oder**
   `Meeting__verbatimProtocol__File` verlinkt (`SQL_LINK_MEETING`).
   Das ist die verbindliche, vom Datenmodell erzeugte Quelle.
2. **Starke Namensmarker → `true`** (`name_marker`)
   `NAME_STRONG_RE = (?i)(protokoll\|niederschrift\|wortprotokoll)` trifft auf
   `File.name` zu.
3. **Namensfamilien → `false`** (`name_family`), marker-wachsbewacht:
   `NAME_FAMILY_RE = (?i)(antrag\b\|anfrage\b\|stellungnahme\b\|einladung\b\|
   tagesordnung\b\|beschlussvorlage\|ohne beschluss)` — aber nur wenn der Name
   *keinen* schwachen Protokollmarker enthält:
   `NAME_WEAK_RE = (?i)(protokoll\|niederschrift\|sitzung\|ausschu\|gremium\|
   wortprotokoll)`.
   Hintergrund: Per-TOP-Auszüge wie „Protokoll TOP 38: Anfrage …“ sind
   Protokollauszüge, keine Anträge — die naive Familienregel verfehlte auf der
   9.821-Orphan-Menge 2.008×, die bewachte Regel traf 138× und alle echt.
4. **Inhalts-Keywords → `true`** (`content`)
   `SQL_CONTENTCRIT`: `File_chunks.text` enthält `niederschrift` oder
   `protokoll` (case-insensitive, `ILIKE`) **in den ersten oder letzten zwei
   Chunks** (`chunk_index <= lo+1 OR >= hi-1`, `lo/hi` = min/max
   `chunk_index` der Datei).
5. **Sonst `NULL`** (`unknown`) — bewusster Fail-open: der Summarizer behält
   sein generisches, ausfallsicheres Verhalten.

**Stabilität:** ein bestehendes `true` wird nie gelöscht; `false` wird nur
geschrieben, wenn der Live-Wert nicht bereits `true` ist.

**Skalen-Referenz (Karlsruhe, 2026-12-01):** 53.590 Dateien gescannt →
12.699 `true` (755 `link_meeting` / 11.425 `name_marker` / 519 `content`)
/ 16.338 `false` / 24.553 `NULL`.

## 4. Ergebnis-Extraktion (`protocolResult`, `protocolResultScope`)

Läuft nur für als-true klassifizierte Dateien (`--extract` bzw. über die
Phase). Reihenfolge je Datei (`Classifier._extract_one`):

1. **Paper-Kette → strukturiertes Ergebnis** (`SQL_CHAIN_RESULTS`):
   `File__paper__Paper` **UNION** `Paper__auxiliaryFile__File` →
   `Paper__consultation__Consultation` → `Consultation` →
   `AgendaItem.result`. Beide Join-Richtungen sind nötig (Datei 12815 löst
   nur über `Paper__auxiliaryFile__File` auf).
   - genau 1 erreichbares Ergebnis → `protocolResult` = wörtlicher Wert,
     `SingleResult`
   - ≥ 2 → `protocolResult` bleibt NULL, `MultiResult`
2. **Beschluss-Blöcke im Volltext** (`DECISION_BLOCK_RE`, Zeilenanfang:
   `abstimmungsergebnis` / `beschlussergebnis` / `abstimmung(s)fassung` /
   `beschlussfassung(en)` …, case-insensitive, Multiline, über maskierte
   `text_pii`, Fallback `text`):
   - ≥ 2 unterschiedliche Blockköpfe → `MultiResult`
   - 0 → `Unklar`
3. **LLM-Extraktion** für genau 1 Block ohne strukturiertes Ergebnis:
   Prompt-Katalog-ID **`protocol-result-extract`**
   (`config/instruction_prompts.json`, Lesezugriff via
   `src.remote.get_prompt`, fail-closed: fehlender Katalogeintrag = Fehler,
   kein stiller Fallback). Modell/Endpunkt: `private.SUMMARY_*`.
   Validierung: die Antwort muss **wörtlich** im normalisierten Dokumenttext
   vorkommen (`_norm`), sonst `Unklar`. Budget: **keins** — `--extract-limit`
   wurde als Regler gestrichen (task 4.3 abgeschlossen; Weglassen des Flags
   = unbudgetiert, der Lauf extrahiert jede NULL-Scope-Datei bis fertig).
   Der Lauf überspringt Dateien mit bereits bestimmtem Scope (Resume).

Feste Fallback-Formulierung im Summarizer (Prompt-ID
`protocol-result-summary`): bei `Unklar`/leerem Ergebnis lautet die
Aussage „Kein Abstimmungsergebnis im Auszug — bitte im referenzierten
Dokument nachlesen.“ Der Summarizer liest ausschließlich maskierte Spiegel
(`teaser_pii`/`text_pii` gemäß `pii.use_pii_text`).

## 5. Write-time-Hook im Detail (`classify_sid`)

- Übergabe: `conn.connection` (DBAPI-Verbindung der SQLAlchemy-Transaktion
  aus `pgChunks.store_chunks`) + `file_sid`.
- Reihenfolge: SAVEPOINT `proto_sid` → Meeting-EXISTS (beide Linktabellen)
  → `File.name` → inhaltsfenster-Query (pro Datei, mit `%%`-Escaping der
  `%`-Literale in parametrisiertem psycopg2-SQL) → `classify()` →
  Stabilitätscheck gegen Live-Wert → `UPDATE isProtocoll` → Kettenauswertung
  (`_chain_results`) → Blockzählung (kein LLM) → RELEASE SAVEPOINT.
- Kein Commit im Hook: die Transaktion gehört dem Chunk-Store; der Commit
  erfolgt im Aufrufer.

## 6. Indizes (Pflicht für die Kettenauswertung)

Ohne diese Indizes scannt jede pro-Datei-Kette beide Linktabellen (Stunden
statt Millisekunden):

```sql
CREATE INDEX IF NOT EXISTS idx_file_paper_tgt_sid
    ON "File__paper__Paper" ("tgtSid");
CREATE INDEX IF NOT EXISTS idx_paper_aux_file_tgt_sid
    ON "Paper__auxiliaryFile__File" ("tgtSid");
```

Als Konstante `SQL_ENSURE_CHAIN_INDEXES` im Modul vorhanden; die Klassifikator-
Klasse legt sie nicht automatisch an (DDL ist bewusst manuell/Deployment-
gesteuert).

## 7. Erstinstallation auf einer neuen Instanz (Checkliste)

1. DDL: `ALTER TABLE "File" ADD COLUMN IF NOT EXISTS "isProtocoll" boolean,
   "protocolResult" text, "protocolResultScope" text;`
2. Indizes aus Abschnitt 6 anlegen (`CREATE INDEX IF NOT EXISTS …`).
3. Regelwerte an die Instanz anpassen (Abschnitt 8).
4. Prompt-Katalogeinträge `protocol-result-extract` /
   `protocol-result-summary` prüfen/übersetzen
   (`config/instruction_prompts.json`).
5. `LLM-Endpunkte` in `src/private.py` (`SUMMARY_URL`, `SUMMARY_KEY`,
   `SUMMARY_MDL`) setzen.
6. Backfill: `pgProtocolClassify.py --apply` (Trockenlauf zuerst ohne
   `--apply`, Stats prüfen: `scanned/true_*/false_name_family/unknown`).
7. Extraktion: `pgProtocolClassify.py --apply --extract` (unbudgetiert;
   ggf. `--extract-limit N` für einen probehalber gedeckelten Probelauf),
   Wiederholungen bis `extract_capped` = 0 oder budgetiertes Steady-State.
8. Phase `protocols` in `src/riskiUpdate.py` registrieren (nach
   `pii_masks`), README-Phasenkette aktualisieren.

## 8. Instanz-spezifische Anpassungspunkte (alles in
`src/update/pgProtocolClassify.py` bzw. Katalog)

| Anpassungspunkt | Konstante / Stelle | Karlsruher Wert |
| --- | --- | --- |
| Protokoll-Linktabellen | `SQL_LINK_MEETING` + EXISTS in `classify_sid` | `Meeting__resultsProtocol__File`, `Meeting__verbatimProtocol__File` |
| Starke Namensmarker | `NAME_STRONG_RE` | `protokoll`, `niederschrift`, `wortprotokoll` |
| Schwache Marker (Wache) | `NAME_WEAK_RE` | + `sitzung`, `ausschu…` (Präfix, trifft Ausschuss/­Ausschuß), `gremium` |
| Namensfamilien (false-Regel) | `NAME_FAMILY_RE` | `Antrag`, `Anfrage`, `Stellungnahme`, `Einladung`, `Tagesordnung`, `Beschlussvorlage`, `ohne Beschluss` |
| Inhalts-Keywords | `SQL_CONTENTCRIT` | `niederschrift`, `protokoll` (`ILIKE`) |
| Chunk-Fenster | Fensterbreite in `SQL_CONTENTCRIT` + `classify_sid` | erste/letzte **2** Chunks (`lo+1` / `hi-1`) |
| Beschluss-Block-Regex | `DECISION_BLOCK_RE` | `Abstimmung(s)ergebnis`, `Beschlussfassung/en`, `Ergebnis`-Komposita |
| Kette (Tabellennamen) | `SQL_CHAIN_RESULTS` | `File__paper__Paper`, `Paper__auxiliaryFile__File`, `Paper__consultation__Consultation`, `Consultation.agendaItemSid`, `AgendaItem.result` |
| Ketten-Indizes | `SQL_ENSURE_CHAIN_INDEXES` | `idx_file_paper_tgt_sid`, `idx_paper_aux_file_tgt_sid` |
| LLM-Prompts | `config/instruction_prompts.json` | IDs `protocol-result-extract`, `protocol-result-summary` |
| LLM-Endpunkt | `src/private.py` `SUMMARY_*` | mistral-small @ api.mistral.ai |
| Extraktions-Budget | `--extract-limit` | **gestrichen** — ohne Flag unbudgetiert; Scope-Dateien werden übersprungen |
| Phase-Position | `src/riskiUpdate.py` `registry.add("protocols", …)` | nach `pii_masks`, BEST_EFFORT |
| Write-time-Hook | `src/update/pgChunks.py` (`store_chunks`) | Ruft `classify_sid` nach dem Chunk-INSERT auf |

Andere Instanz ⇒ zuerst prüfen: Linktabellennamen und -kardinalität
(Meeting-Protokolle ggf. als `Meeting__*-File`-Varianten mit anderen
Namen), Sprache der Marker/Familien/Begriffe, Chunk-Größenverteilung
(Fensterbreite ggf. ±1 Chunk statt 2), `AgendaItem.result`-Belegung.

## 9. Kalibrierungsreferenz (Karlsruhe, 2026-12-01)

- Backfill: 53.590 gescannt → 12.699 true / 16.338 false / 24.553 null.
- Orphan-Menge („wirklich nicht verlinkte“ Per-TOP-Auszüge u. ä.):
  9.821 Dateien; davon 9.689 (98,7 %) als Protokoll klassifiziert, 132
  bekannte false-Dateien.
- Extraktion (erster Voll-Lauf, Budget 500): 12.699 true-Dateien →
  **4.951 SingleResult** (davon 500 via LLM) / **1.912 MultiResult** /
  **3.064 Unklar** / **2.772 NULL** (Budgetende).
- Abschlusslauf (unbudgetiert, 2026-12-01): weitere 2.771 LLM-Extraktionen
  über alle NULL-Scope-Dateien, 0 Fehler, 0 Budgetabbrüche →
  Endstand **5.038 SingleResult / 1.912 MultiResult / 5.749 Unklar /
  0 NULL** — kein Protokoll bleibt ohne Scope.
- **Residual (bewusst belassen, Owner-Entscheidung 2026-12-01):** 2.685
  der 2.771 LLM-Aufrufe endeten `Unklar`, weil die Antwort des Modells
  die Verbatim-Validierung nicht erfüllt (Stichprobe: ~12 % der
  betreffenden Dateien tragen den Beschlusskopf jenseits des
  12k-Promptfensters; im Übrigen scheitert die wörtliche Kopie an der
  Antwortform). **Später revisiten:** Kandidaten sind (a) Rohe-LLM-
  Antwort Logging zur Diagnose der Antwortform, (b) Validierung
  lockern (Beschluss-/Markdown-Header vor dem Substring-Vergleich
  ablegen, Fuzzy-Toleranz), (c) Promptfenster zum Dateiende schieben.
  Erwartung des Owners: eine Revision verwandelt diese Unklar-Ergebnisse
  allenfalls in **MultiResult** (die Einzelscope-Dateien entstammen
  überwiegend Sitzungsprotokoll-Kontext mit mehreren Beschlussstellen),
  nicht in belastbare SingleResult-Werte — der Unklar-Zweig des
  Summarizers (Dokumentverweis) ist daher der korrekte Endzustand für
  diese Population.
- Beispiele: sid 12815 → „Zugestimmt zu geändertem Beschlusstext“
  (SingleResult, über `Paper__auxiliaryFile__File`-Kette); sid 10889
  „Protokoll GR TOP 19“ → MultiResult; sid 40372 → „Kenntnisnahme“.
