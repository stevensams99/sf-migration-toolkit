"""Mapping workbook: the single Excel file a consultant edits to control the whole run.

Sheets
------
Settings         key / value pairs (date format, country code, output options...)
Entities         one row per SF import file: which source tables feed it, filters, template, splitting
FieldMap         one row per SF field: source column / expression, cleaning rules, default, required...
ValueMaps        source value -> SF code translations (gender, marital, company, location...)
Checks           cross-row / cross-entity validations (exists_in, date_order, unique_combo, no_cycle...)
ReaderOverrides  per-file reading options (header_row, sheets, delimiter, encoding)
SourceColumns    (generated) every table/column found in the source data - for reference & dropdowns
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd

from .models import LINEAGE_COLS, SourceTable
from .rules import parse_chain
from .sf_catalog import EC_ENTITIES, STARTER_VALUE_MAPS

DEFAULT_SETTINGS = {
    "date_format": ("%m/%d/%Y", "Python strftime format for dates in output (check your tenant's import date format)"),
    "country_code": ("62", "Default phone country code"),
    "csv_encoding": ("utf-8", "Output CSV encoding. Use utf-8-sig if files will be opened in Excel first"),
    "csv_delimiter": (",", "Output CSV delimiter"),
    "header_rows": ("2", "1 = field IDs only; 2 = field IDs + labels (EC import template style)"),
    "exclude_error_rows": ("TRUE", "Rows with ERROR issues go to *_REJECTED.csv instead of the load file"),
    "output_dir": ("output", "Folder for results (relative to the mapping workbook)"),
    "template_dir": ("templates", "Folder with SF import templates downloaded from the tenant"),
    "custom_rules_dir": ("custom_rules", "Folder with your own rule .py files"),
    "max_media_mb": ("25", "Images/videos bigger than this are not embedded as Base64"),
    "media_key_regex": (r"^(\d+)", "Regex to pull an employee key from media file names, e.g. 12345_photo.jpg"),
    "image_max_px": ("", "Optional: downscale images to this many pixels on the longest side before Base64"),
    "ocr": ("FALSE", "TRUE = extract text from images / scanned PDFs (needs Tesseract)"),
    "population_table": ("", "Table pattern(s) listing the ACTIVE population, e.g. Active_Employee.XLSX::Active Period"),
    "terminated_table": ("", "Table pattern(s) listing TERMINATED employees, e.g. Non_Active_Employee.XLSX::Sheet1"),
    "population_key": ("Personnel number", "Column holding the person key in the population tables"),
    "include_terminated": ("FALSE", "TRUE = migrate terminated employees too (decision pending)"),
    "as_of_date": ("", "Cut-off date for 'current' records (YYYY-MM-DD). Blank = today"),
    "validate_picklists": ("TRUE", "Check values against the picklist sheets of the client's templates"),
    "company_email_domains": ("", "Comma list of company e-mail domains (Business); others are Personal"),
    "mask_pii": ("TRUE", "Mask NIK, bank account, birth date... on screen (reports keep full values)"),
    "cascade_parent": ("BasicImport", "If a user is rejected in this entity, reject that user's rows in all other "
                                      "entities too (blank = off)"),
    "max_change_rows_in_excel": ("100000", "Change log rows above this go to CSV instead of the report workbook"),
}


@dataclass
class EntitySpec:
    name: str
    sources: List[str]
    row_filter: str = ""
    key_field: str = ""
    template: str = ""
    output_file: str = ""
    split_by: str = ""
    dedupe: bool = True
    sort_by: List[str] = field(default_factory=list)
    seq_field: str = ""
    seq_by: List[str] = field(default_factory=list)
    enabled: bool = True
    # --- SAP / effective-dated sources (v0.3)
    record_mode: str = "all"            # all | current | first | latest | asof
    key_columns: List[str] = field(default_factory=list)   # source key(s), e.g. Personnel number
    start_column: str = ""              # default: auto-detect "Start Date"/BEGDA
    end_column: str = ""                # default: auto-detect "End Date"/ENDDA
    population: bool = False            # keep only people in the population (Settings)
    load_order: str = ""
    notes: str = ""


@dataclass
class JoinSpec:
    """Bring columns from another table onto each base row, by key and date (time-slice join)."""
    entity: str
    alias: str                          # columns arrive as "<alias>.<column>"
    sources: List[str]
    key_columns: List[str]              # key columns in the joined table (same order as entity.key_columns)
    match: str = "current"              # current | first | latest | asof
    as_of: str = ""                     # for asof: base column holding the date (default: base start date)
    start_column: str = ""
    end_column: str = ""
    row_filter: str = ""


@dataclass
class OrgLevel:
    level: str                          # directorate | division | department | section | orgunit ...
    sources: List[str]
    code_column: str
    parent_column: str = ""
    name_column: str = ""


@dataclass
class FieldSpec:
    entity: str
    sf_field: str
    label: str
    source: str
    rules: str
    default: str
    required: bool
    unique: bool
    max_length: Optional[int]
    chain: list = field(default_factory=list)
    picklist: str = ""                  # "<sheet>" or "<sheet>!<code column>" in the entity's template; "-" = none


@dataclass
class MappingConfig:
    path: str
    settings: Dict[str, str]
    entities: List[EntitySpec]
    fields: Dict[str, List[FieldSpec]]
    value_maps: Dict[str, Dict[str, str]]
    checks: List[dict]
    reader_overrides: Dict[str, dict]
    joins: Dict[str, List[JoinSpec]] = field(default_factory=dict)
    org_levels: List[OrgLevel] = field(default_factory=list)
    decisions: List[dict] = field(default_factory=list)

    @property
    def base_dir(self) -> str:
        return os.path.dirname(os.path.abspath(self.path))

    def resolve(self, p: str) -> str:
        return p if not p or os.path.isabs(p) else os.path.normpath(os.path.join(self.base_dir, p))


def _yes(v) -> bool:
    return str(v).strip().lower() in ("y", "yes", "true", "1", "x", "ya")


def _split(v) -> List[str]:
    return [x.strip() for x in re.split(r"[;,\n]", str(v or "")) if x.strip()]


def _sheet(xls: pd.ExcelFile, name: str) -> pd.DataFrame:
    if name not in xls.sheet_names:
        return pd.DataFrame()
    return pd.read_excel(xls, sheet_name=name, dtype=str, keep_default_na=False).fillna("")


def load_settings(path: str) -> Dict[str, str]:
    settings = {k: v[0] for k, v in DEFAULT_SETTINGS.items()}
    with pd.ExcelFile(path) as xls:
        for _, r in _sheet(xls, "Settings").iterrows():
            if str(r.get("key", "")).strip():
                settings[str(r["key"]).strip()] = str(r.get("value", "")).strip()
    return settings


def load_mapping(path: str) -> MappingConfig:
    # custom rules must be registered before rule chains are parsed
    from .rules import load_custom_rules
    settings = load_settings(path)
    crd = settings.get("custom_rules_dir", "")
    if crd:
        load_custom_rules(crd if os.path.isabs(crd) else os.path.join(os.path.dirname(os.path.abspath(path)), crd))
    xls = pd.ExcelFile(path)

    entities = []
    for _, r in _sheet(xls, "Entities").iterrows():
        if not str(r.get("entity", "")).strip():
            continue
        entities.append(EntitySpec(
            name=r["entity"].strip(), sources=_split(r.get("sources", "")), row_filter=r.get("row_filter", ""),
            key_field=r.get("key_field", ""), template=r.get("template", ""), output_file=r.get("output_file", ""),
            split_by=r.get("split_by", ""), dedupe=_yes(r.get("dedupe", "Y") or "Y"),
            sort_by=_split(r.get("sort_by", "")), seq_field=r.get("seq_field", ""),
            seq_by=_split(r.get("seq_by", "")), enabled=_yes(r.get("enabled", "Y") or "Y"),
            record_mode=(r.get("record_mode", "") or "all").strip().lower(),
            key_columns=_split(r.get("key_columns", "")), start_column=r.get("start_column", "").strip(),
            end_column=r.get("end_column", "").strip(), population=_yes(r.get("population", "")),
            load_order=str(r.get("load_order", "")).strip(), notes=r.get("notes", "")))

    fields: Dict[str, List[FieldSpec]] = {}
    errors = []
    for i, r in _sheet(xls, "FieldMap").iterrows():
        if not str(r.get("entity", "")).strip() or not str(r.get("sf_field", "")).strip():
            continue
        ml = str(r.get("max_length", "")).strip()
        fs = FieldSpec(entity=r["entity"].strip(), sf_field=r["sf_field"].strip(), label=r.get("label", ""),
                       source=r.get("source", ""), rules=r.get("rules", ""), default=r.get("default", ""),
                       required=_yes(r.get("required", "")), unique=_yes(r.get("unique", "")),
                       max_length=int(float(ml)) if ml else None, picklist=str(r.get("picklist", "")).strip())
        try:
            fs.chain = parse_chain(fs.rules)
        except (KeyError, ValueError) as e:
            errors.append(f"FieldMap row {i + 2} ({fs.entity}.{fs.sf_field}): {e}")
        fields.setdefault(fs.entity, []).append(fs)
    if errors:
        raise ValueError("Mapping workbook has invalid rules:\n  " + "\n  ".join(errors))

    vmaps: Dict[str, Dict[str, str]] = {}
    for _, r in _sheet(xls, "ValueMaps").iterrows():
        name = str(r.get("map_name", "")).strip().lower()
        if name:
            key = re.sub(r"\s+", " ", str(r.get("source_value", ""))).strip().lower()
            vmaps.setdefault(name, {})[key] = str(r.get("target_value", "")).strip()

    checks = [dict(r) for _, r in _sheet(xls, "Checks").iterrows() if str(r.get("check", "")).strip()
              and _yes(r.get("enabled", "Y") or "Y")]

    overrides: Dict[str, dict] = {}
    for _, r in _sheet(xls, "ReaderOverrides").iterrows():
        f = str(r.get("file_name", "")).strip()
        if not f:
            continue
        o = {}
        if str(r.get("header_row", "")).strip():
            o["header_row"] = int(float(r["header_row"]))
        if str(r.get("sheets", "")).strip():
            o["sheets"] = _split(r["sheets"])
        for k in ("delimiter", "encoding", "xpath"):
            if str(r.get(k, "")).strip():
                o[k] = r[k] if k != "delimiter" else r[k].replace("\\t", "\t")
        overrides[f] = o
    joins: Dict[str, List[JoinSpec]] = {}
    for _, r in _sheet(xls, "Joins").iterrows():
        if not str(r.get("entity", "")).strip() or not str(r.get("alias", "")).strip():
            continue
        if not _yes(r.get("enabled", "Y") or "Y"):
            continue
        j = JoinSpec(entity=r["entity"].strip(), alias=r["alias"].strip(), sources=_split(r.get("sources", "")),
                     key_columns=_split(r.get("key_columns", "")), match=(r.get("match", "") or "current").strip().lower(),
                     as_of=r.get("as_of", "").strip(), start_column=r.get("start_column", "").strip(),
                     end_column=r.get("end_column", "").strip(), row_filter=r.get("row_filter", "").strip())
        joins.setdefault(j.entity, []).append(j)
    org_levels = [OrgLevel(level=r["level"].strip().lower(), sources=_split(r.get("sources", "")),
                           code_column=r.get("code_column", "").strip(), parent_column=r.get("parent_column", "").strip(),
                           name_column=r.get("name_column", "").strip())
                  for _, r in _sheet(xls, "OrgLevels").iterrows() if str(r.get("level", "")).strip()]
    decisions = [dict(r) for _, r in _sheet(xls, "Decisions").iterrows() if any(str(v).strip() for v in r.values)]
    xls.close()
    return MappingConfig(path, settings, entities, fields, vmaps, checks, overrides, joins, org_levels, decisions)


# ----------------------------------------------------------------------------- skeleton generation
def _suggest(synonyms: List[str], columns: List[str]) -> tuple[str, int]:
    """Best source column for a field from its synonyms. Returns (column, score 0-100)."""
    if not columns:
        return "", 0
    norm = {c: re.sub(r"[^a-z0-9 ]", " ", c.lower()).strip() for c in columns}
    for syn in synonyms:  # exact match first
        for c, n in norm.items():
            if n == syn or re.sub(r"\s+", " ", n) == syn:
                return c, 100
    try:
        from rapidfuzz import fuzz, process
        best = ("", 0)
        for syn in synonyms:
            hit = process.extractOne(syn, norm, scorer=fuzz.token_sort_ratio)
            if hit and hit[1] > best[1]:
                best = (hit[2], int(hit[1]))
        return best if best[1] >= 80 else ("", best[1])
    except ImportError:
        return "", 0


def build_skeleton(tables: List[SourceTable], out_path: str, entities: Optional[List[str]] = None) -> str:
    """Create a starter mapping workbook pre-filled from the source data."""
    tabular = [t for t in tables if t.kind == "tabular"]
    all_cols = []
    for t in tabular:
        for c in t.df.columns:
            if c not in LINEAGE_COLS:
                sample = " | ".join(t.df[c].astype(str).str.strip().replace("", pd.NA).dropna().drop_duplicates().head(3))
                all_cols.append({"table": t.name, "column": c, "sample_values": sample})
    src_cols_df = pd.DataFrame(all_cols, columns=["table", "column", "sample_values"])

    # choose the "main" table = the one with most columns (usually the employee master)
    main = max(tabular, key=lambda t: len(t.df.columns), default=None)
    main_cols = [c for c in main.df.columns if c not in LINEAGE_COLS] if main else []
    # escape fnmatch special chars in table name
    main_pattern = re.sub(r"([\[\]])", r"[\1]", main.name) if main else ""

    ent_rows, field_rows = [], []
    for ent, flds in EC_ENTITIES.items():
        if entities and ent not in entities:
            continue
        ids = [f[0] for f in flds]
        key = next((k for k in ("USERID", "user-id", "person-id-external") if k in ids), ids[0])
        ent_rows.append({
            "entity": ent, "enabled": "Y", "sources": main_pattern, "row_filter": "", "key_field": key,
            "template": "", "output_file": f"{ent}.csv", "split_by": "", "dedupe": "Y",
            "sort_by": "start-date" if any(f[0] == "start-date" for f in flds) else "",
            "seq_field": "seq-number" if ent == "JobInfo" else "",
            "seq_by": "user-id,start-date" if ent == "JobInfo" else "",
        })
        for sf_field, label, req, rules, syns in flds:
            col, score = _suggest(syns, main_cols)
            field_rows.append({
                "entity": ent, "sf_field": sf_field, "label": label,
                "source": col, "match_score": score if col else "",
                "rules": rules, "default": "", "required": "Y" if req else "",
                "unique": "Y" if sf_field.upper() in ("USERID", "USERNAME") or
                                 (sf_field == "person-id-external" and ent in ("Biographical",)) else "",
                "max_length": "", "notes": "",
            })

    settings = pd.DataFrame([{"key": k, "value": v[0], "description": v[1]} for k, v in DEFAULT_SETTINGS.items()])
    vmaps = pd.DataFrame(STARTER_VALUE_MAPS, columns=["map_name", "source_value", "target_value"])
    vmaps["notes"] = "STARTER - replace target with your tenant's external code"
    checks = pd.DataFrame([
        {"check": "exists_in", "enabled": "Y", "entity": "JobInfo", "field": "manager-id", "ref_entity": "BasicImport",
         "ref_field": "USERID", "params": "allow=NO_MANAGER", "severity": "ERROR",
         "description": "Every manager must exist as an employee"},
        {"check": "no_cycle", "enabled": "Y", "entity": "BasicImport", "field": "USERID", "ref_entity": "",
         "ref_field": "MANAGER", "params": "", "severity": "ERROR", "description": "No circular reporting lines"},
        {"check": "exists_in", "enabled": "Y", "entity": "JobInfo", "field": "user-id", "ref_entity": "BasicImport",
         "ref_field": "USERID", "params": "", "severity": "ERROR", "description": "Job Info rows must have a user"},
        {"check": "unique_combo", "enabled": "Y", "entity": "JobInfo", "field": "user-id,start-date,seq-number",
         "ref_entity": "", "ref_field": "", "params": "", "severity": "ERROR",
         "description": "One job record per user/date/sequence"},
        {"check": "date_order", "enabled": "N", "entity": "Biographical", "field": "date-of-birth",
         "ref_entity": "EmploymentInfo", "ref_field": "start-date", "params": "join=user-id;min_years=15",
         "severity": "WARNING", "description": "Hire date at least 15 years after birth (cross entity)"},
        {"check": "row_count_match", "enabled": "Y", "entity": "PersonalInfo", "field": "person-id-external",
         "ref_entity": "BasicImport", "ref_field": "USERID", "params": "", "severity": "WARNING",
         "description": "Every user has personal info and vice versa"},
    ])
    overrides = pd.DataFrame(columns=["file_name", "header_row", "sheets", "delimiter", "encoding", "xpath", "notes"])
    rules_doc = pd.DataFrame(__import__("sfmig.rules", fromlist=["list_rules"]).list_rules())
    howto = pd.DataFrame({"How to use this workbook": [
        "1. Entities: one row per SF import file. 'sources' = table name patterns (see SourceColumns.table; * wildcards ok; ; separates several).",
        "2. FieldMap: 'source' = a source column name, OR a template like '{Nama Depan} {Nama Belakang}', OR '@other-sf-field', OR '=CONSTANT'.",
        "3. FieldMap: 'rules' = cleaning chain, e.g.  clean_text | title | name_part(first). See the Rules sheet for all rules.",
        "4. ValueMaps: translations used by map(name). Matching ignores case/extra spaces. source_value '*' = catch-all.",
        "5. Checks: validations across rows/entities (exists_in, no_cycle, unique_combo, date_order, row_count_match, regex).",
        "6. Put the tenant's import templates (CSV) in the templates folder and name them in Entities.template - their column order wins.",
        "7. match_score shows how confident the auto-suggested source column is (100 = exact synonym). Always review!",
        "8. Field IDs in this starter are typical EC fields - confirm against your tenant's Data Model / templates.",
    ]})

    with pd.ExcelWriter(out_path, engine="openpyxl") as xw:
        howto.to_excel(xw, sheet_name="README", index=False)
        settings.to_excel(xw, sheet_name="Settings", index=False)
        pd.DataFrame(ent_rows).to_excel(xw, sheet_name="Entities", index=False)
        pd.DataFrame(field_rows).to_excel(xw, sheet_name="FieldMap", index=False)
        vmaps.to_excel(xw, sheet_name="ValueMaps", index=False)
        checks.to_excel(xw, sheet_name="Checks", index=False)
        overrides.to_excel(xw, sheet_name="ReaderOverrides", index=False)
        src_cols_df.to_excel(xw, sheet_name="SourceColumns", index=False)
        rules_doc.to_excel(xw, sheet_name="Rules", index=False)
    _beautify(out_path, n_src_cols=len(src_cols_df))
    return out_path


def _beautify(path: str, n_src_cols: int = 0) -> None:
    """Header styling, column widths, freeze panes, dropdown for FieldMap.source."""
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = load_workbook(path)
    fill = PatternFill("solid", fgColor="1F4E78")
    for ws in wb.worksheets:
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.freeze_panes = "A2"
        for col in ws.columns:
            width = max((len(str(c.value)) for c in col[:200] if c.value is not None), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 70)
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions
    if n_src_cols and "FieldMap" in wb.sheetnames:
        dv = DataValidation(type="list", formula1=f"=SourceColumns!$B$2:$B${n_src_cols + 1}",
                            allow_blank=True, showErrorMessage=False)
        ws = wb["FieldMap"]
        ws.add_data_validation(dv)
        dv.add(f"D2:D{max(ws.max_row, 2) + 200}")
    wb.save(path)
