# pdf-layout file-type evaluation (2026-12-06)

> LOCATIONS (final, since 2026-12-06): scripts in this repo at
> `improvements/layout/scripts/`; results artifacts under
> `results/layout/{r1,r2,v3}/`; page-image staging under
> `tmp/layout_eval/hf_pages/` (recreate on demand). Paths below refer to
> the original run tree (`tmp/layout_eval/...`) — map workdirs to
> `results/layout/...` when re-running against the archived results.

Question: can first-2-page VISION layout analysis improve RIS-KI file-type
identification, given that the DB categories (papertype / name markers)
may be bogus for individual files?

## Pipeline (all deterministic, resumable)

1. `pick.py --out-dir tmp/layout_eval` — 8 stratified pools (papertype:
   Antrag 18, Beschlussvorlage 18, Anfrage 8, Änderungs-/Ergänzungsantrag 8,
   Informationsvorlage 10; name-marker (papertype-NULL, non-Anlage):
   Niederschrift 15, Protokoll 15, Beschluss 12) → `manifest.csv`
   (104 files / 114 MB, md5(oparlKey) pick order, ko_pdf disk gate).
2. `render_pages.py` — `pdftoppm -f 1 -l 2 -r 150 -png` → `pages/`
   (183 PNGs; 25 single-page docs) + hardlink stage for upload.
3. Upload: `rsync -rltDRv -e ssh` (anchor `./riski/layout_eval/pdf/`)
   → HiDrive `/users/agent02/riski/layout_eval/pdf/<class>/`
   (104 files, checksum dry-run clean).
4. `run_ocr.py` — IONOS hub `lightonai/LightOnOCR-2-1B`, one call per page,
   base64 data-URL, → `results/ocr_transcriptions.jsonl`
   (183/183 ok, 0 fails, 11.5 min).
5. `classify_transcriptions.py` — `mistralai/Mistral-Small-24B-Instruct`
   per doc over merged transcription → `results/classification.jsonl`
   (104/104 ok; JSON verdict: type_guess/layout_form/confidence/evidence/
   mislabeled).
6. `extract_features.py` — LLM-free regex signal table
   → `results/layout_features.csv`.
7. `analyze.py` — aggregates → `analysis.json`, `layout_eval_report.md`,
   `mislabeled_suspects.csv`.

## Findings (first run, n=104)

- Minutes family: layout-separable almost perfectly — label agreement
  Niederschrift 14/15, Protokoll 15/15 (attendance lists, TOP anchors,
  Vorsitz/Aufstellung; layout_form 'minutes' 30/30).
- Vorlagen family: form-header signature (Vorlage-Nr. + Gremium/Termin + 
  finanzielle Auswirkungen + Untergangslisten) at 0.6-0.9 rates in
  Antrag/Anfrage/ÄA; Beschlussvorlage pool heterogeneous (0.28).
- DB labels are PAPER-typed: per-TOP protocol excerpts under Antrag papers
  (5/18 of Antrag sample layout = 'Niederschrift'), Anlagen/Anfrage-/
  Stellungnahme-files inside Beschlussvorlage packets, 'Beschluss'-named
  files mostly Vorlage packets (10/12) — file-level layout ≠ paper label
  in ~1/3 of the sample.
- Operator-confirmed semantics (2026-12-06): the Beschlussvorlage family —
  plural and every spelling variant included — are PROPOSALS, not
  decisions. The layout layer therefore classified correctly when it sent
  the 'Beschluss'-named sample to the proposal family. Empirical corpus
  note: names/papertypes spell the stem only in plain 'ss' ASCII (zero
  umlaut or old-orthography variants; 1,842 compounds + 497 word forms).
- New type surfaced by layout: 'Stellungnahme zum Antrag' (Vorlage-form
  response documents typed as Antrag).

## PII note

All artifacts (PDFs, PNGs, transcriptions) contain live person names:
internal only, never git / never public. HiDrive copy lives on the
operator's private drive.

## Regeneration

cd /home/agent/projects/riski/tmp/layout_eval
python3 pick.py --out-dir .            # then render/upload/run steps above
