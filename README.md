# SF Migration Toolkit (`sfmig`)

Reads client source files in many formats, profiles them, groups and maps them to SAP SuccessFactors
import entities, cleans and validates the data, and writes **SF-ready CSV load files**. It also writes a
**Data Issue Log** that you can send back to the client.

```
Select files ─► Read (any format) ─► Profile ─► Group & Map ─► Clean (rules) ─► Validate ─► Export SF CSV
                                                                                    └────► Reports / Issue log
```

## 0. Ways to start
| | How | What opens |
|---|---|---|
| **Claude app** | Open the "SF Migration Toolkit" artifact in the Claude desktop app → *Install as app* → **Install and open** | Copies the toolkit to `~/SF Migration Toolkit`, sets up Python libraries, opens the desktop app |
| **Windows** | Double-click `Start SF Migration.bat` | Desktop app (PySide6) |
| Browser UI | `Start browser version.bat` / `python -m sfmig.webapp` | Same features in your browser |
| Any OS | `python -m sfmig.desktop` | Desktop app (PySide6) |

### Windows details
1. Unzip the folder, for example to `Documents\SF Migration Toolkit`.
2. Double-click **`Start SF Migration.bat`**. The first start sets up a private Python environment
   (one time, needs internet). Then the desktop window opens.
3. Work through the steps: **Source files → Analyse data → Mapping → Clean & export**, plus **Media ↔ Base64**.
   The app runs only on your own computer, and projects are saved in the `workspace\` folder.
4. Optional: **`Build EXE.bat`** builds `dist\SF Migration Toolkit\SF Migration Toolkit.exe` for colleagues who don't have Python.

macOS/Linux: `python3 -m sfmig.webapp`

## 0b. Recommended workflow (v0.3): client SF templates + SAP ECC extracts
1. **Source files**: add the SAP ECC extracts (IT0000 actions, IT0001 org assignment, IT0002 personal data,
   IT0008 pay, IT0105 communication, IT0021 family, cost centers, positions…). Active and terminated files can be mixed.
2. **SF templates**: add the client's SF import templates (.xlsx), plus filled foundation files (Company,
   Directorate, Division, Department, Section, Job Code, Position) and any hand-filled "Done" files.
3. **Mapping → Create mapping from templates**: one entity per template, built automatically:
   - SAP tables recognised by their columns; employees joined by *Personnel number* and *date*.
   - `record_mode`: **current** (valid on `Settings.as_of_date`) or **first** (hire record, for Job Info HIRE).
   - Population = the active list (`Settings.population_table`); terminated employees are excluded until
     `include_terminated` = TRUE.
   - Derivations pre-filled, e.g. event reason = action + reason, rank → time profile / recording profile / time group
     (from the template's own lookup sheets), org unit → section / department / division / directorate
     (`OrgLevels` sheet), manager = holder of the nearest filled parent position, SAP codes → SF codes (`ValueMaps`).
   - `FieldMap.picklist` links each column to a code list in the template; values are checked and safe fixes are
     applied automatically (5 → 05, a label → its code), everything else becomes an ERROR with a "did you mean".
   - `Checks`: foundation integrity (parents exist, no position loops) and Job Info → foundation references.
   - `Decisions`: open questions for the client, printed in the run report and the load-pack checklist.
   - Entities waiting for data (addresses, IDs, bank…) are created but switched off, with a note.
4. **Clean & export**: CSV files in the **exact column layout of each template** (repeated IDs such as EMAIL/EMAIL
   kept, helper columns dropped), `run_report.xlsx` with **Coverage** (who is missing from which file), and
   `load_pack.zip`: files numbered in load order (foundation first) + `00_CHECKLIST.txt`.
5. **Reconcile**: compare a "Done" file with the tool's output, cell by cell (`python -m sfmig compare`).

Personal data (NIK, birth dates, account numbers…) is masked on screen by default; files keep full values.

Command line equivalents:
```
python -m sfmig init-from-templates <source folder> --templates <templates folder> --out mapping.xlsx
python -m sfmig run --mapping mapping.xlsx <source folder> <templates folder>
python -m sfmig compare Done-04b.xlsx output/run_.../sf_load_files/04b_....csv --out compare.xlsx
```
Try it with made-up data: `python samples/make_sap_samples.py`, or **Load demo data** in the app.

New mapping sheets in v0.3: **Joins** (entity, alias, sources, key_columns, match current|first|latest|asof,
as_of, row_filter), **OrgLevels** (level, sources, code_column, parent_column, name_column), **Decisions**,
**CodeLists** (SAP code descriptions found in the extracts). New Entities columns: `template`, `record_mode`,
`key_columns`, `start_column`, `end_column`, `population`, `load_order`, `notes`. New FieldMap column: `picklist`.
New rules: `country_iso3`, `email_type`, `dependent_id`, `years_since`, `org_level`, `position_manager`, `username`.

## 1. Install (once, for command-line use)

```bash
pip install -r requirements.txt
```
Python 3.10 or newer is needed. OCR is optional: install the Tesseract program, add the `ind` language pack, then run `pip install pytesseract`.

## 2. Daily use

| Step | Command | Output |
|---|---|---|
| Interface | `Start SF Migration.bat` / `python -m sfmig.webapp` | Browser interface (recommended) |
| Text menu | `python -m sfmig` / `./run.sh` | Menu in the console with file-picker dialogs |
| 1. Look at the data | `python -m sfmig profile --pick --dump` | `profile_report.xlsx` (columns, patterns, red flags), `combined_source.xlsx` (every table in one workbook), `media_base64.xlsx` |
| 2. Create mapping | `python -m sfmig init-mapping <files/folders> --out mapping.xlsx` | Starter mapping workbook with source columns auto-suggested |
| 3. Edit `mapping.xlsx` | in Excel | Entities, FieldMap, ValueMaps, Checks |
| 4. Run | `python -m sfmig run --mapping mapping.xlsx <files/folders>` | `output/run_<timestamp>/` (see below) |
| Images/video → text | `python -m sfmig media --pick --out media.xlsx` | Base64 workbook |
| Text → files again | `python -m sfmig restore-media media.xlsx restored/` | Original files, SHA-256 verified |
| Help | `python -m sfmig list-rules` / `list-formats` | |

If you leave out file paths, a **multi-select file dialog** opens. Add `--folder` to pick a whole folder instead.

### What a run produces
```
output/run_20261203_171602/
├── sf_load_files/
│   ├── BasicImport.csv            ← load these into SF (template header rows)
│   ├── JobInfo_MJS.csv            ← split by company (Entities.split_by)
│   └── JobInfo_REJECTED.csv       ← rows held back, with the reason in the ERRORS column
├── run_report.xlsx                ← Summary | IssueCounts | DataIssueLog | AllIssues | ChangeLog | SourceTables | ReadErrors | Manifest
├── media_base64.xlsx              ← images/videos as Base64 text (if any)
└── sfmig.log
```
* **Summary** shows, per entity: source rows, duplicates removed, rows written, rows rejected, errors, warnings, and **ready_to_load YES/NO**.
* **DataIssueLog** is for the client. It has `client_decision`, `corrected_value` and `status` columns.
* **ChangeLog** records every value the tool changed (before → after, the rules used, and the source file, sheet and row) for audit and sign-off.
* **Manifest** lists the SHA-256 of every input file, as proof of which version of the client data you used.

## 3. Supported inputs

| Type | Formats | How it is read |
|---|---|---|
| Spreadsheets | xlsx, xlsm, xls, xlsb*, ods* | Every visible sheet. Finds the header row when title rows sit above it. Fills merged cells. Restores leading zeros from `00000` number formats. Warns about numbers longer than 15 digits that Excel has damaged (NIK) |
| Delimited text | csv, tsv, txt, dat, psv | Detects the encoding (UTF-8, UTF-16, cp1252…) and the delimiter (`, ; tab \|`). Warns about ragged rows |
| Structured | json, jsonl, xml, parquet* | Flattened into tables |
| Documents | pdf, docx | Each table becomes a source table, and the text becomes a text table. Scanned PDFs can be OCR'd |
| Archives | zip | Extracted safely and read recursively |
| **Media / anything else** | jpg, png, mp4, mov, mp3, … | **Base64 text**, plus metadata (size, SHA-256, width/height, duration, codec), an optional OCR text and an employee key taken from the file name |

\* needs the optional library listed in `requirements.txt`.

Office lock files (`~$x.xlsx`) and OS junk files are skipped. A file that can't be read is logged in
**ReadErrors**, and the rest of the batch carries on.

### Media as Base64 in Excel: why it uses chunks
An Excel cell holds at most **32,767 characters**, and a 100 KB photo is about 137,000 Base64 characters. So the
`MediaChunks` sheet splits each file into 32,000-character rows (`media_id`, `chunk_no`). The `Media` sheet
keeps one row per file with its SHA-256, so the file can be rebuilt byte for byte (`restore-media`).
Files bigger than `max_media_mb` (default 25 MB) are not embedded; they are listed with status `TOO_LARGE`.
If there are more chunks than Excel's row limit, they go to a CSV file automatically. You can use `image_max_px`
to shrink employee photos before encoding.

## 4. The mapping workbook

| Sheet | What you set |
|---|---|
| **Settings** | Date output format, phone country code, CSV encoding, 1 or 2 header rows, whether to reject error rows, `cascade_parent`, media options |
| **Entities** | One row per SF import file. `sources` = table-name patterns (`data_karyawan.xlsx::*;cabang*.csv`), `row_filter` (e.g. ``NIP != ''`` or ``Status == 'Aktif'``), `key_field`, `template`, `split_by`, `dedupe`, `sort_by`, `seq_field` + `seq_by` (automatic sequence numbers for effective-dated records) |
| **FieldMap** | One row per SF field. **source** can be a column name, `{Nama Depan} {Nama Belakang}`, `@USERID` (another output field) or `=CONSTANT`. **rules** is a chain such as `clean_text \| strip_titles \| title \| name_part(first)`. You can also set `default`, `required`, `unique` and `max_length` |
| **ValueMaps** | `map_name`, `source_value`, `target_value`. Matching ignores upper/lower case and extra spaces. Supports wildcards (`staff*`) and `*` as a catch-all. Unmapped values are flagged with a "did you mean" hint |
| **Checks** | `exists_in` (manager exists, foreign keys), `no_cycle` (circular reporting lines), `unique_combo`, `date_order` (also across entities, e.g. at least 15 years between birth and hire), `row_count_match` (every user has personal info), `regex` |
| **ReaderOverrides** | Per file: `header_row`, `sheets`, `delimiter`, `encoding`, `xpath` |
| **SourceColumns** | Generated list of all source columns with sample values. It also feeds the dropdown in FieldMap.source |
| **Rules** | Generated reference of every rule and its parameters |

Use the field IDs from the **templates downloaded from your tenant**; put them in `templates/` and name them in
`Entities.template`. The template's column order is used for the output. The starter field list is typical
Employee Central and must be checked against the tenant's configuration.

## 5. Cleaning rules (built in)

| Area | Rules |
|---|---|
| Text | `clean_text`, `trim`, `strip_hidden` (NBSP, tabs, line breaks), `collapse_spaces`, `fix_encoding` (mojibake), `ascii`, `upper`, `lower`, `title` (keeps bin/binti/van lower case), `replace`, `remove`, `extract`, `prefix`, `suffix`, `truncate`, `max_length`, `upper_code` |
| Blanks / validation | `default`, `blank_if` (`-`, `N/A`, `null`, `tidak ada`…), `required`, `regex`, `one_of`, `boolean` (Y/Ya/True/1/X → Yes) |
| Numbers / IDs | `number` (`Rp 10.000.000`, `1,234.50`, `1.234,50`, `(500)`), `digits_only`, `pad`, `strip_leading_zeros`, `sci_check` (3.17E+15) |
| Dates | `date`: ISO, DD/MM/YYYY, MM/DD/YYYY, Excel serial numbers, `1 Januari 2023`, `01-Mar-20`, YYYYMMDD and 2-digit years. **`dayfirst=auto`** looks at the whole column to decide between DD/MM and MM/DD, and checks the date range |
| Contact | `phone` (+62 E.164, local or digits; strips extensions; adds a missing leading 0), `email` |
| Indonesia | `nik` (16 digits, catches scientific notation, can cross-check the birth date and gender encoded in the NIK), `npwp` (15/16 digits) |
| Names | `strip_titles` (Dr., Ir., H., Hj., S.E., M.M.…), `name_part(first/middle/last, mononym=duplicate\|blank\|<text>)` for single-word names |
| Mapping | `map(name)`, `lookup(table, match_col, return_col)` (pulls values from another file, e.g. salary from a payroll file) |

Built-in safeguards:
* Every source value is read **as text**, so leading zeros and long IDs are never silently changed.
* Exact duplicate rows are removed and logged.
* Each row keeps its lineage (`_source_file`, `_source_sheet`, `_source_row`).
* **cascade_parent**: a user rejected in BasicImport is held back from every other entity, so the SF imports stay consistent.

### Adding your own rule (when client data needs something new)
Put a `.py` file in `custom_rules/`; it is loaded automatically:
```python
from sfmig.rules import rule

@rule("my_rule", help="what it does")
def my_rule(value, ctx, param="x"):
    if problem:
        ctx.warn("explain")          # or ctx.error(...) to reject the row
    return new_value
```
`ctx.source` is the whole source row and `ctx.row` holds the output fields built so far. See `custom_rules/example_rules.py`.

### Adding a new input format
```python
from sfmig.readers import register_reader
@register_reader(".abc")
def read_abc(path, options): ...  # return [SourceTable(...)]
```

## 6. Try it now (no client data needed)
```bash
python samples/make_samples.py                     # messy Indonesian HR dummy data + demo mapping
python -m sfmig run --mapping samples/mapping_demo.xlsx samples/source
python -m pytest -q tests                          # 48 tests
```
The dummy data deliberately includes: title rows above the header, a duplicate row, a TOTAL footer, NBSP characters,
names with titles, a single-word name, mixed date formats (including an Excel serial and Indonesian month names),
an invalid date, a 14-digit NIK, Rupiah amounts, phone numbers in five formats, a cp1252-encoded CSV with `;` delimiters,
an invalid email, a missing manager, a circular reporting line, an unmapped location, a DOCX table, a photo and a video.

## 7. Project layout
```
sfmig/
  readers/      tabular.py, documents.py, common.py (text conversion, header detection), registry
  rules/        engine (__init__.py) + builtin.py
  media.py      Base64 encode / chunk / restore
  profiler.py   column statistics and red flags
  mapping.py    mapping workbook load + starter generation
  sf_catalog.py starter EC entities / fields / synonyms (EN + ID) / starter value maps
  cleaner.py    group → map → clean → sort → sequence
  validator.py  required/unique/length + Checks sheet
  exporter.py   template-ordered CSV, split, rejected rows
  reports.py    profile and run reports
  pipeline.py   high-level operations;  cli.py  command line + menu
  templates.py  client SF templates: field IDs, repeated columns, picklist sheets, example rows
  sap.py        SAP helpers: current/first/latest records, population, time-slice joins
  orgtree.py    org hierarchy walking (section -> department -> division -> directorate)
  compare.py    'Done' file vs tool output, cell by cell
  presets/ecc.py  mapping generator from SF templates + SAP ECC extracts
  rules/sap_rules.py  country_iso3, email_type, dependent_id, years_since, org_level, position_manager
  desktop/      PySide6 desktop app (app.py)
  webapp/       local browser interface (server.py, static/index.html) - standard library only
custom_rules/   your rules     templates/  tenant import templates     samples/  dummy data
```

Performance: about 30,000 employees × 8 entities, including all reports, runs in about 45 seconds on a laptop-class CPU.

## 8. Ideas for later
* Also hold back rows whose manager was rejected (they will fail in SF because of load order).
* Read picklist and foundation-object exports from the tenant straight into ValueMaps.
* Compare a run with the previous run (what changed after the client sent corrections).
* Import the client's answers from the DataIssueLog back as overrides.
* A simple web interface (Streamlit) on top of `pipeline.py`.
