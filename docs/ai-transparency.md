# KI-Transparenz & Datenschutz: RIS-KI Agentic (Stand: November 2026)

Assessment der Anwendbarkeit der EU-Verordnung 2024/1689 („AI Act") auf das
RIS-KI-System (Ratsinformationssystem mit generativen Komponenten:
Zusammenfassungen, KG-Statements, RAG-Demo) und Dokumentation der
anonymisierenden Vorsichtsmaßnahme (Personennamen-Maskierung).

> Hinweis: Dies ist eine interne Erst-Einschätzung und keine Rechtsberatung.
> Verbindlich sind Gesetzestext, Leitlinien und die Bewertung der
> Datenschutzbehörden; Rechtsabteilung/Aufsichtsbehörde einbinden.

## 1. Klassifikation nach AI Act

> **Einordnung: „Begrenztes Risiko“ (limited risk) — bestätigt
> (Stand: 2026-12-01).** Die Bundesnetzagentur ordnet KI-Systeme zur
> Erstellung von Text-, Bild- oder Audiomaterial der Stufe
> „Begrenztes Risiko — Transparenzpflichten“ zu („Für bestimmte
> KI-Systeme gelten weniger strenge Vorschriften. Hierzu gehören die
> meisten kommerziellen Anwendungen von KI, wie etwa Chatbots,
> Empfehlungsalgorithmen oder KI-Systeme zur Erstellung von Text-,
> Bild- oder Audiomaterial.“). riski fällt darunter: KI-generierte
> Zusammenfassungen öffentlicher Ratsdokumente, kein
> Hochrisiko-Anwendfall (unten), keine verbotene Praxis. Operativ
> verbleiben die Transparenzpflichten nach Art. 50; der
> KI-Compliance-Kompass der BNetzA (Walk-through in
> `docs/ai-act/ai-act-compliance.txt`) bestätigt: Art. 50(1), 50(2) und
> 50(4) Satz 2 greifen; Art. 50(3) und Art. 50(4) Satz 1 nicht.
> Vorbehalt: Die Namen-Maskierung ist best-effort — bei
> unstrukturiertem Eingabematerial lässt sich das Auslassen einzelner
> PII nicht ausschließen (Restrisiken: §2); an der Klassifikation ändert
> das nichts (§6).
>
> - Risikostufen: <https://www.bundesnetzagentur.de/DE/Fachthemen/Digitales/KI/2_Risiko/start_risiko.html>
> - Transparenzpflichten: <https://www.bundesnetzagentur.de/DE/Fachthemen/Digitales/KI/4_Transparenzpflichten/start.html>

- **KI-System i. S. d. Art. 3 Abs. 1**: Ja. Die Pipeline (LLM-Zusammenfassungen,
  Embeddings/Reranking, KG-Statements aus LLM-Ausgaben, RAG-Antworten) trifft
  die Definition (maschinenbasiert, abgeleitete Ausgaben).
- **Rolle**: **Deployer/Betreiber** externer GPAI-Modelle (Mistral API,
  IONOS-hosted Mistral-Small, lokale Ollama-Modelle). Kein GPAI-Provider
  (Art. 53 ff. betreffen die Modell Anbieter, nicht den Nutzer) — mit einer
  Ausnahme: Wer ein KI-System „unter eigenem Namen" deutlich abändert oder
  wesentlich verändert, kann selbst Provider werden (Art. 25(1)); die
  Eigenentwicklung von Prompts/Pipelines begründet das für sich allein i. d.
  R. nicht, ist im jeweiligen Fall zu prüfen.
- **Hochrisiko (Anhang III)**: Nein — kein Anhang-III-Anwendfall. Das System
  wertet keine Leistungsberechtigung aus (III/5b), entscheidet nichts über
  Personen; es ist Information-Retrieval/-Zusammenfassung über
  Ratsdokumente. Risiko-Einstufung dokumentieren (Art. 6(3)-Logik als Nachweis,
  auch wenn die formale Nachweispflicht Providers betrifft).
- **Verbotene Praktiken (Art. 5)**: nicht einschlägig.
- **Art. 50 Transparenz: JA — bereits seit 02.08.2026 anwendbar.**
  - Art. 50(1): direkte Interaktion (RAG-Demo) → Nutzer:innen informieren,
    dass sie mit KI interagieren.
  - Art. 50(2): maschinenlesbare Kennzeichnung synthetischer Ausgaben.
  - Art. 50(4) Satz 2: **Wer KI-gestützt generierten Text veröffentlicht, um
    die Öffentlichkeit über Angelegenheiten von öffentlichem Interesse zu
    informieren (hier: Ratsberichte/Zusammenfassungen), muss die künstliche
    Erzeugung offenlegen** (sichtbar + maschinenlesbar) — **sofern der Text
    nicht redaktionell geprüft wurde und eine Person die redaktionelle
    Verantwortung trägt** (Ausnahmetatbestand; nach den
    Kommissionsleitlinien C(2026) 5054 final, Punkt 111–117: 50(4) kommt
    zusätzlich zu 50(2); der Deployer kann sich nicht auf das
    Provider-Marking verlassen).
- **Art. 4 (KI-Kompetenz)**: seit 02.02.2025 — Schulungs-/Handreichungs-
  nachweis für Mitarbeitende der Verwaltung führen.
- **Datenschutz (DSGVO)**: fortgeltend, unabhängig vom Public-Status der Namen.
  Rechtsgrundlage für die Verarbeitung der Ratsdaten: Art. 6(1)(e)
  (öffentliche Aufgabe). Datenminimierung (Art. 5(1)(c)) und Richtigkeit
  (Art. 5(1)(d)) sind DIE tragenden Pflichten für den generativen Teil.

## 2. Risiko „Namen im falschen Kontext" und Wirkung der Erasure

Risiko: LLMs generieren plausible Sätze und können Namen falsch zuordnen —
falsch zugeschriebene Aussagen/Handlungen einer namentlich genannten echten
Person (persönlichkeitsrechtlich wie datenschutzrechtlich heikel: Richtigkeit,
Fairness, ggf. ehrenrührig). Öffentliche Quelle ≠ freie Verwendung: Der
Zweckbindung der OParL-Veröffentlichung (amtliche Dokumentation) widerspricht
eine generative Umkontextuierung.

Maßnahme:

- Die *_pii-Spiegel (`File.teaser_pii`, `File_chunks.text_pii`) ersetzen
  Personennamen durch gleichlange X-Runs; LLM-Aufgaben (Summaries, KG,
  RAG-Kontext) speisen sich aus `pii.use_pii_text` → das Modell kann über
  identifizierbare Personen schlicht nichts aussagen.
- Attribution bleibt deterministisch und prüfbar: strukturierte Verknüpfung
  über OParL `Person`-Tabelle und KG statt Prosa.
- Längeninvarianz (len(_pii) == len(raw); Chunks: leere Sätze blank-fill statt
  Streichung) erhält `char_start/char_end` und damit Zitierbarkeit
  („X…X steht hier exakt für einen maskierten Namen") — als Risikokontrolle
  explizit dokumentiert.
- Low-Confidence-Löschung (Teaser: Satz entfernen; Chunks: Blank-Fill) für
  Sätze mit unaufgelösten namenähnlichen Kandidaten → Privacy-first bei
  Unsicherheit (Richtlinie: lieber einen Nicht-Namen maskieren als einen
  Personennamen stehen lassen).
- Wirksamkeits-Nachweis: `tmp/pii_redact/` (Self-Test, Detail-CSVs je Lauf),
  Läufe idempotent (Spiegel wird jedes Mal aus `teaser`/`text` rekonstruiert;
  Straßen-/Akronym-Schäden alter Vokabular-Läufe heilen automatisch;
  Originalspalten werden nie geschrieben).

Bekannte Restrisiken (dokumentieren, nicht vertuschen):

- Maschinenerkennung erfasst OCR-entstellte/klammer-zerfranst Namen nicht
  sicher; LLM-Recall-Stage reduziert, beseitigt aber keine Lücken (Stichprobe:
  Restfunde von 12 auf 0–2 je Stichwort nach v6).
- Straßen-/Institutionsnamen nach Personen bleiben absichtlich erhalten
  („Mozartstraße") — Kontextverwechslungen in Prosa bleiben theoretisch
  möglich.
- Die LLM-Verifikations-Fenster enthalten unmaskierte Namen; es werden keine
  Prompt-/Antwort-Logs dauerhaft gespeichert (Entscheidungen laufen In-Memory
  und werden verworfen). Die Detail-CSVs enthalten Kandidaten-Texte →
  **intern aufbewahren, nicht veröffentlichen, nach Prüfung löschen.**
- X-Runs verraten Anzahl/Position von Namensnennungen (metadatenähnlich) —
  bewusst hingenommen (Zitierbarkeit).
- Public-Website-Diffusion ohne Reveal-Key („mirrors-only" Mode,
  person-privacy): der namensbasierte Output-Matcher ist auf solchen
  Prozessen deaktiviert. Namen aus gespeicherten Originaltexten erreichen
  das Modell nie (Masked Mirrors) — aber das Modell kann ECHTE Namen aus
  Vorwissen halluzinieren; ein Prozess mit `PERSON_NAME_PRIVATE_KEY`
  erkennt und maskiert sie, ein schlüsselloser öffentlicher Prozess kann
  das nicht. Restrisiko bewusst akzeptiert für die öffentliche Diffusion;
  interne/bookkeeping-Deployments setzen den Key und erhalten den vollen
  Guard (docs/dataprotection.md — use-case distinction).

## 3. Dokumentation & Zitation (Nachweispaket)

1. **AI-Act-Einstufung dieses Dokuments** (System, Rolle Deployer,
   Nicht-Hochrisiko-Begründung, Art.-50-Pflichten je Ausgabekanal) — diese
   Datei, jährlich prüfen.
2. **Anonymisierung** (`scripts/pii_person_mask.py`, `src/update/pgPiiMask.py`):
   Verfahren, Guard-Kette, Restriktionen, Läufe inkl. Kennzahlen
   (v5/v6: 52.095 Teaser → 15.353+720 Zeilen geändert; 96.010 Chunks →
   45.177+~46k Zeilen; 13.106+ Straßen-/Akronym-Heilungen; Erasure-Statistik
   in `tmp/pii_redact/run_*_v6.log`, `pii_changes_*_v6.csv`).
3. **Inventar der genutzten KI-Komponenten**: Modell, Anbieter, Datenkategorien
   pro Zweck (Zusammenfassung/Embedding/Reranking/Umschreibung) + Verweis
   auf die genutzte `private.py`-Konfiguration (ohne Keys).
4. **Öffentliche Kennzeichnung** (siehe §4) am RAG-Demo/API-Ausgaben.
5. **DPIA**: Erwägung, ob Datenschutz-Folgenabschätzung (Art. 35) nötig ist —
   massive Verarbeitung personenbezogener Daten der Öffentlichkeit +
   generative Komponenten → konservativ: ja, kurze DPIA anlegen und die
   Erasure als technische Maßnahme eintragen.

**Citation-Liste (primär/zweitrangig):**

- Verordnung (EU) 2024/1689 (AI Act): https://eur-lex.europa.eu/eli/reg/2024/1689/oj
- Art. 50 Transparenz; Art. 4 KI-Kompetenz; Art. 3(1) Definition; Art. 25
  Provider/Deloyer-Regel; Art. 6/Anhang III Hochrisiko.
- Kommissionsleitlinien zu den Transparenzpflichten nach Art. 50, C(2026) 5054
  final (20.07.2026), v. a. Ziff. 111–117 (Markingpflichten des Deployers):
  https://digital-strategy.ec.europa.eu/en/policies/guidelines-ai-transparency-obligations
- Verhaltenskodex zur Kennzeichnung KI-generierter Inhalte (10.06.2026):
  https://digital-strategy.ec.europa.eu/en/library/code-practice-transparency-ai-generated-content
- DSGVO: Art. 5(1)(b)–(d), Art. 6(1)(e), Art. 12–14, Art. 25, Art. 35.
- EDPB, Opinion 28/2024 zu KI-Modellen und DSGVO:
  https://www.edpb.europa.eu/our-work-tools/our-documents/opinion-board-art-64/en/opinion-282024-certain-data-protection-aspects
- EDSA, Guidelines 1/2024 zu Art. 6(1)(f) DSGVO (rechtmäßiges Interesse).
- LfDI Baden-Württemberg, „Rechtsgrundlagen im Datenschutz beim Einsatz von
  KI" (v2.0, Okt. 2024) — die für Karlsruhe zuständige Aufsichtsbehörde:
  https://www.baden-wuerttemberg.datenschutz.de/rechtsgrundlagen-datenschutz-ki/
- OParL-Spezifikation (Ratsinformationssysteme):
  https://www.oparl.org/

## 4. Öffentliche Kennzeichnung — umgesetzt (Stand: 2026-12-01)

Die in der Erstfassung dieses Abschnitts vorgeschlagenen Maßnahmen sind
implementiert:

- **Sichtbarer Hinweis** an jeder Zusammenfassung (Kopfzeile der
  Ergebniskarte, roter Text):

  > **KI-generierte Inhalte! Keine Gewähr für Richtigkeit.**
  > (Instanz-Konfiguration `aiDisclaimer`)

- **Icon-Kennzeichnung nach dem EU-Kennzeichen-Set** (`app/public/icons/
  ai-act/`): „AI MODIFIED“ in der Kopfzeile der Zusammenfassungskarte,
  „AI GENERATED“ im Karten-Fuß — beides mit deutschem Tooltip/Alt-Text
  („KI-modifiziert“/„KI-generiert“). Trägt Art. 50(4) Satz 2 Rechnung:
  die Offenlegung erfolgt sichtbar am publizierten Text, unabhängig vom
  Provider-Marking (Kommissionsleitlinien C(2026) 5054, Ziff. 111–117).
- **Startseite, Abschnitt „KI & Risikoeinstufung“** (über der
  Datenschutz-Notiz): Leistungsbeschreibung, Einordnung „begrenztes
  Risiko“ (§1), die beiden BNetzA-Zitate mit Link, PII-Vorbehalt
  (best-effort-Maskierung) sowie der Hinweis, dass riski ein
  öffentliches Forschungsprojekt ist, Feedback willkommen ist und
  Beschwerden schnellstmöglich bearbeitet werden.
- **Feedback-Kanal** an der Zusammenfassungskarte („Gut“/„Schlecht“):
  verknüpft mit dem verschlossenen Sitzungsverlauf; das
  Privacy-Häkchen signalisiert mögliches Datenschutzrisiko oder
  fehlerhafte Zitierung. Feedback ist je Zusammenfassungsfassung möglich
  (Erstfassung und jede Verfeinerung). Ablage: `log/feedback.json`
  (max. 1000 Einträge, älteste fallen heraus; Dateimodus 0600,
  Prozess-umask 077 in der Deployment-Konfiguration
  `riski-api.supervisor.conf`). Jeder Eintrag enthält Zeitstempel,
  Bewertung, Privacy-Flag, den zuletzt an das Frontend ausgelieferten
  Zusammenfassungstext (unverändert), Session-Id und den entschlüsselten
  Sitzungsverlauf (q0, Turns); das Frontend behandelt das State-Paar als
  opak — Entsiegelung/Validierung ist Backend-Policy (kaputter oder
  abgelaufener Seal → `thread: null`, niemals ein Fehler).

Maschinenlesbar (Art. 50(2)/(4), Code of Practice):

- HTML: `<meta name="ai-generated" content="true">` + ggf. C2PA-Manifest, sobald
  für Text praxistauglich; zusätzlich maschinenlesbares Feld in API-Antworten
  (`"ai_generated": true, "pii_erased": true`) — **noch offen**.
- Alternativ/ergänzend: einheitliche Antwort-header (`X-AI-Generated: true`) —
  **noch offen**.

## 5. Verweise im Code

- `scripts/pii_person_mask.py` — Verfahren & Policy-Doku (Docstring).
- `src/update/pgPiiMask.py` — Vokabular-Basis-Maskierung plus
  Erasure-Stage im Update-Lauf (seit change
  `pii-person-erasure-mirrors`, task 4.1): die geänderten Zeilen
  (chunk-stale sids + sids über dem Wasserzeichen) werden durch die
  Erasure-Pipeline neu abgeleitet, Budget-Deckel und Puffer-Flags siehe
  README (`pii_masks`-Abschnitt).
- `src/instanceConfig.py` — `use_pii_text` (Verbraucher der Spiegel).
- `tmp/pii_redact/` — Lauf-Logs, Change-CSVs, Self-Test.
- `src/update/pgProtocolClassify.py` — Protokoll-Erkennung
  (`File.isProtocoll` Tri-State) + Ergebnis-Extraktion
  (`protocolResult`/`protocolResultScope`; LLM-Ergebnisextraktion
  mit Verbatim-Validierung, unbudgetiert (`--extract-limit` optional),
  Id `protocol-result-extract` im Prompt-Katalog). Liest
  ausschließlich maskierte Spiegel (`teaser_pii`/`text_pii`, wie unter
  `pii.use_pii_text`) — Rohspalten bleiben unangetastet; neue Ingests
  werden zeilenweise klassifiziert (per-sid Hook in `pgChunks`,
  Parität zum PII-Maskierungs-Hook). Regelkette, Extraktion und
  instanzspezifische Anpassungspunkte:
  `docs/protocol-file-identification.md`.
- `src/search/pgResultSummarizer.py` — Protokoll-Zweig der
  Ergebniszusammenfassung: nur Abstimmungs-/Beschlussergebnis
  (strukturiert → Extraktion → Dokumentverweis), Wortbeiträge werden
  nie zusammengefasst (Instruktion Id `protocol-result-summary`).

## 6. Wirkung der PII-Mitigation auf die AI-Act-Klassifikation

Kernaussage: **Die Maskierung ändert die Klassifikation nicht** — weder in
Richtung „kein KI-System" (Art. 3(1) hängt am Verfahren, nicht am Inhalt)
noch hinsichtlich Hochrisiko (Art. 6/Anhang III folgen dem **Verwendungszweck**,
nicht der Datenempfindlichkeit). Das System ist und bleibt: KI-System,
Deployer, kein Anhang-III-Fall. Die Art.-50-Pflichten ( Kennzeichnung,
Hinweis bei Interaktion) bleiben unabhängig von der Maskierung bestehen —
Anonymisierung ersetzt keine Transparenz.

**Neuartige Reklassifizierungs-Trigger** (Zweck-Änderung, nicht Technik):
- Werden Ausgaben jemals herangezogen, um **Entscheidungen über Individuen**
  zu begründen oder zu fällen (z. B. Leistungs-/Mitwirkungsprüfungen,
  Auswahl, Sanktionen), greift Anhang III(5)(b) → Hochrisiko mit der vollen
  Art.-8-ff.-Pflichtenkette. Die Maskierung wäre dann kein Freibrief
  (Entscheidungen über Personen sind mit geschwärzten Eingaben weiterhin
  möglich, wenn die Zweckbestimmung so lautet); sie **unterstützt** dann aber
  die Art.-10-Datengovernance (Relevanz, Datenminimierung, Bias-Prävention).
- Biometrie-/Emotions-/Bewertungskomponenten würden Anhang III-Punkte
  direkt auslösen — nicht geplant.

**Wert der Mitigation im Risikoregime:**
- DSGVO (die eigentlich einschlägige Regulierung hier): technische Maßnahme
  zu Art. 5(1)(c) Datenminimierung, Art. 5(1)(d) Richtigkeit (keine
  generative Falschzuweisung zu identifizierbaren Personen), Entlastung beim
  Art. 35-DPIA-Residualrisiko; Dokumentation als Art.-25-Maßnahme
  (Privacy by Design).
- AI Act: gute-Vergehenstechnik-Beleg der Sorgfalt im Deployer-Umfeld und
  Belastbarkeit der „Richtigkeit"-Erzählung gegenüber der Öffentlichkeit;
  KEIN Konstitutivum für Klassifikation oder Transparenzverzicht.
- Restrisiken sind systematisch erklärt und quantifiziert (§2 + Audit:
  `tmp/pii_redact/residual_audit*.json`), inkl. der Strukturursachen
  (OCR-Garbled-Text, Komposita, NER/LLM-Grenzen, Satzgrenzen-Konflikte).

**Weitere (nicht mit Maskierung adressierte) PII-Oberflächen mit Funden:**
- `File.name` / `File.filename` contain person names (verbatim data: e.g.
  „Gutachten_Dr_Jopen", sid 16833) — titles flow into search and RAG
  outputs unmasked. **Decision (owner, 2026-12-01):** filenames stay
  unmasked (__no masking__); `pii-filetitle-mirrors` (title mirrors) NOT
  applied. **Decision (owner, 2026-12-28): change DROPPED** (archived
  unimplemented at `openspec/changes/archive/2026-12-28-pii-filetitle-mirrors/`)
  after an exposure audit: every served title (`File`/`Paper`/`Meeting`/
  `AgendaItem.name`, `fileName`) is a verbatim OParl import the city
  publishes itself (incl. the download URLs carrying the filenames); no
  pipeline stage generates a name column; each title is rendered next to
  its own source reference (oparlKey + download URL). The item therefore
  reduces to re-serving public metadata. kg statement/grounding fields
  (`action_actor`/`actor`/`topic`/`impact`/`audience`) also carry person
  names — verbatim quotes of the publicly printed authorship lines
  ("Stadträtin Rita Fromm (FDP)"), LLM-extracted from raw document text,
  grounded/provenance-anchored via `source_refs` — audited live
  2026-12-28
  (re-run: `python scripts/audit_pii_surfaces.py`, local-only artifact
  `tmp/pii_redact/audit_kg_fields.json`; method + baseline numbers:
  `docs/dataprotection.md` § Exposure audit); treated under the
  same owner assessment (public source, referenced unit), review at the
  next data-protection review date.
- Tabellenzellen-Struktur und Genitive/Komposita in Chunks (Audit v6:
  Stichprobe von 99 LLM-geprüften Sätzen: 0 Restpersonen;
  Vokabular-Stichprobe 20k Chunks: Residualwerte in
  `tmp/pii_redact/residual_audit2.json`).
