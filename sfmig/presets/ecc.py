"""Build a mapping workbook from the client's SF templates + SAP ECC extracts.

What it knows (learned from real ECC → SF projects):
- SAP extracts are recognised by their columns: actions (IT0000), org assignment (IT0001), personal data
  (IT0002), basic pay (IT0008), communication (IT0105), family (IT0021), cost-center list, position master.
- SF templates are recognised by their field IDs: Basic Info, Biographical, Employment, Job Info (HIRE /
  LATEST), Personal, National ID, Email, Phone, Address, Documents, Emergency, Dependents, Job Relationship,
  Payment, and foundation objects (Legal Entity, Business Unit, Division, Department, Section, Job Code,
  Position).
- Employee entities start from the action table (population), take the right record (current / hire),
  and join the other infotypes by Personnel number and date.
- Typical derivations (event reason = action + reason, rank -> time profile, org unit -> directorate /
  division / department / section, manager from the position hierarchy) are pre-filled.
Everything it writes is an editable suggestion: review FieldMap.notes and the Decisions sheet.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

import pandas as pd

from ..mapping import DEFAULT_SETTINGS, _beautify
from ..models import LINEAGE_COLS, SourceTable
from ..sap import find_column
from ..templates import SFTemplate, find_templates, load_template, suggest_picklist

PID = "Personnel number"


# ----------------------------------------------------------------------------- recognise SAP source tables
def _has(t: SourceTable, *cols) -> bool:
    return all(find_column(t.df, c) is not None for c in cols)


def classify_sources(tables: List[SourceTable]) -> Dict[str, List[SourceTable]]:
    kinds: Dict[str, List[SourceTable]] = {}

    def add(k, t):
        kinds.setdefault(k, []).append(t)

    for t in tables:
        if t.kind != "tabular":
            continue
        n = t.name.lower()
        if _has(t, PID, "Action Type", "Start Date"):
            add("act_terminated" if re.search(r"non[_ ]?active|inactive|terminat", n) else "act_active", t)
        elif _has(t, PID, "Company Code"):
            add("org", t)
        elif _has(t, PID, "Full Name", "Date of birth") and not _has(t, "Family Member"):
            add("per", t)
        elif _has(t, PID, "Pay Scale Group"):
            add("pay", t)
        elif _has(t, PID, "Communication type") or _has(t, PID, "Long ID/Number"):
            add("com", t)
        elif _has(t, PID, "Family Member") or _has(t, "related-person-id-external"):
            add("fam", t)
        elif _has(t, "NIK", "Cost Cente") or _has(t, "Cost Center", "Cost Ctr Text"):
            add("cc", t)
        elif _has(t, "Position ID", "Object name"):
            add("sap_positions", t)
        elif t.meta.get("sf_template"):
            add("sf_data", t)
    # population: prefer an 'Active Period' sheet (one row per active employee)
    act = kinds.get("act_active", [])
    period = [t for t in act if "period" in t.name.lower()]
    kinds["population"] = period or act
    return kinds


def _pat(tables: List[SourceTable]) -> str:
    """Exact table names as fnmatch patterns (escape [ ])."""
    return ";".join(re.sub(r"([\[\]*?])", r"[\1]", t.name) for t in tables)


# ----------------------------------------------------------------------------- recognise SF templates
def classify_template(t: SFTemplate) -> str:
    ids = {c.field_id for c in t.columns}
    name = t.name.lower()
    if "[OPERATOR]" in ids or ("externalCode" in ids and "user-id" not in ids) or ("code" in ids and "positionTitle" in ids):
        if "positionTitle" in ids:
            return "fo_position"
        if "cust_toBusinessUnit.externalCode" in ids:
            return "fo_division_link"
        if "cust_toDivision.externalCode" in ids:
            return "fo_department_link"
        if "cust_toDepartment.externalCode" in ids:
            return "fo_section"
        if "countryOfRegistration.code" in ids or "legal" in name or "company" in name:
            return "fo_company"
        if "cust_parentBusinessUnit.externalCode" in ids or "directorate" in name:
            return "fo_directorate"
        if "parentDivision.externalCode" in ids:
            return "fo_division"
        if "parentDepartment.externalCode" in ids:
            return "fo_department"
        if "parentJobClassification.externalCode" in ids or "job" in name:
            return "fo_jobcode"
        if "worker" in ids and "jobCountry.code" in ids:
            return "payment"
        if "worker" in ids:
            return "payment_detail"
        return "fo_other"
    if "worker" in ids:
        return "payment_detail" if any(i.startswith("toPaymentInformationDetail") for i in ids) else "payment"
    if "USERID" in ids:
        return "basic"
    if "event-reason" in ids:
        return "jobinfo_hire" if "hire" in name else "jobinfo_latest"
    if "originalStartDate" in ids:
        return "employment"
    if "related-person-id-external" in ids:
        return "dependents"
    if "national-id" in ids:
        return "nationalid"
    if "email-address" in ids:
        return "email"
    if "phone-number" in ids:
        return "phone"
    if "address-type" in ids:
        return "address"
    if "document-number" in ids:
        return "documents"
    if "rel-user-id" in ids:
        return "jobrelationship"
    if "relationship" in ids and "name" in ids:
        return "emergency"
    if "first-name" in ids:
        return "personal"
    if "date-of-birth" in ids:
        return "biographical"
    return "other"


EMPLOYEE_ORDER = ["basic", "biographical", "employment", "jobinfo_hire", "jobinfo_latest", "personal",
                  "nationalid", "email", "phone", "address", "documents", "emergency", "dependents",
                  "jobrelationship", "payment", "payment_detail", "compensation"]
FO_ORDER = ["fo_company", "fo_directorate", "fo_division", "fo_division_link", "fo_department",
            "fo_department_link", "fo_section", "fo_jobcode", "fo_position", "fo_other"]
WAITING = {  # entity kind -> what is missing (entity is created but disabled)
    "nationalid": "IT0185 personal IDs (NIK / NPWP / passport)",
    "phone": "phone numbers (IT0105 has almost none)",
    "address": "IT0006 addresses",
    "documents": "IT0185 work permits / KITAS / passport for expatriates",
    "emergency": "emergency contacts (IT0021 subtype 7 or a separate list)",
    "dependents": "a blank Dependents template per sheet (relationship / biographical / personal)",
    "jobrelationship": "HR manager / matrix manager assignments",
    "payment": "IT0009 bank details",
    "payment_detail": "IT0009 bank details",
    "compensation": "IT0008 wage types and amounts + template 06",
}

NAME = "per.Full Name"


def _emp_field_preset(kind: str, fid: str, pos_pattern: str, org_pattern: str) -> Tuple[str, str, str, str]:
    """(source, rules, default, notes) for an employee template field."""
    ids = {"USERID", "PERSON_ID_EXTERNAL", "ASSIGNMENT_ID_EXTERNAL", "user-id", "person-id-external",
           "personInfo.person-id-external", "assignmentIdExternal", "worker"}
    base = fid.split("#")[0]
    if base in ids:
        return PID, "clean_text", "", ""
    mgr = (f"position_manager(positions=\"{pos_pattern}\", incumbents=\"{org_pattern}\")", "NO_MANAGER",
           "Manager = holder of the nearest filled parent position. Needs the full position hierarchy")
    name_rules = "clean_text | strip_titles | title"
    P = {
        # Basic Info
        "STATUS": ("_status", "map(status)", "active", "From the population: active / terminated"),
        "USERNAME": (NAME, "clean_text | strip_titles | username", "", "Proposal: firstname.lastname. Confirm, or use the AD list"),
        "FIRSTNAME": (NAME, name_rules + " | name_part(first)", "", ""),
        "LASTNAME": (NAME, name_rules + " | name_part(last, mononym=duplicate)", "", "Decision: single-word names repeat the name as last name"),
        "DISPLAYNAME": (NAME, name_rules, "", ""),
        "MANAGER": ("org.Position", mgr[0], mgr[1], mgr[2]),
        "HR": ("", "", "NO_HR", ""),
        "TIMEZONE": ("", "", "Asia/Jakarta", ""),
        "DEFAULT_LOCALE": ("", "", "EN_GB", ""),
        "EMAIL": ("", "", "", "Business e-mail: needs the company e-mail list (not in ECC)"),
        "EMAIL#2": ("com.Long ID/Number", "email", "", "IT0105 subtype 0010 (mostly private addresses)"),
        # Biographical
        "custom-string1": ("", "", "", "Blood type: no source in ECC yet"),
        "country-of-birth": ("per.Country of Birth", "country_iso3", "", ""),
        "date-of-birth": ("per.Date of birth", "date", "", ""),
        "custom-date1": ("", "", "", "Pension date: needs IT0041"),
        "place-of-birth": ("per.Birthplace", "clean_text | title", "", ""),
        # Employment
        "originalStartDate": ("hire.Start Date", "date", "", "For 'Hiring Migrate' (action 10) the real original hire date may be in IT0041"),
        "seniorityDate": ("hire.Start Date", "date", "", "Confirm (IT0041)"),
        "serviceDate": ("hire.Start Date", "date", "", "Confirm (IT0041)"),
        "benefits-eligibility-start-date": ("hire.Start Date", "date", "", ""),
        "custom-date2": ("", "", "", "Date of LASIK: from the glasses reimbursement file"),
        "custom-date3": ("", "", "", "Last lens reimbursement: from the glasses reimbursement file"),
        "custom-date4": ("", "", "", "Last frame reimbursement: from the glasses reimbursement file"),
        "custom-double5": ("@start-date", "years_since(decimals=1)", "", "Years of service as of the cut-off date"),
        # Job Info
        "event-reason": ("{Action Type}{Reason for Action}", "digits_only", "", "SF event reason = SAP action type + reason (e.g. 05+03 = 0503)"),
        "manager-id": ("org.Position", mgr[0], mgr[1], mgr[2]),
        "seq-number": ("", "", "1", ""),
        "fte": ("", "", "1", ""),
        "standard-hours": ("", "", "40", ""),
        "workingDaysPerWeek": ("", "", "5", ""),
        "timezone": ("", "", "Asia/Jakarta", ""),
        "employee-class": ("org.Employee group", "clean_text", "", "SAP employee group"),
        "employment-type": ("org.Employee subgroup", "clean_text", "", "SAP employee subgroup"),
        "company": ("org.Company Code", "map(company)", "", "SAP company code -> SF legal entity"),
        "business-unit": ("org.Organizational unit", "org_level(directorate)", "", "From the org hierarchy (OrgLevels)"),
        "division": ("org.Organizational unit", "org_level(division)", "", "From the org hierarchy (OrgLevels)"),
        "department": ("org.Organizational unit", "org_level(department)", "", "From the org hierarchy (OrgLevels)"),
        "custom-string2": ("org.Organizational unit", "org_level(section)", "", "Section: needs the Section OU file"),
        "cost-center": ("org.Cost Center", "strip_leading_zeros", "", ""),
        "position": ("org.Position", "clean_text", "", ""),
        "job-code": ("org.Job key", "blank_if('^0$')", "", "Job key 0 = missing in SAP"),
        "custom-string11": ("pay.Pay scale level", "clean_text", "", "Rank = SAP pay scale level"),
        "pay-grade": ("pay.Pay scale level", "clean_text", "", "Personal grade = rank"),
        "location": ("org.Personnel area", "clean_text", "", "SAP personnel area = SF location code"),
        "payScaleType": ("IDN/{pay.Pay scale type}", "", "", ""),
        "payScaleArea": ("IDN/{pay.Pay Scale Area}", "", "", ""),
        "payScaleGroup": ("IDN/{pay.Pay scale type}/{pay.Pay Scale Area}/{pay.Pay Scale Group}", "", "", "Check SAP group names vs SF codes"),
        "payScaleLevel": ("IDN/{pay.Pay scale type}/{pay.Pay Scale Area}/{pay.Pay Scale Group}/{pay.Pay scale level}", "", "", ""),
        "time-type-profile-code": ("@custom-string11", "map(time_profile)", "", "Derived from rank"),
        "time-recording-profile-code": ("@custom-string11", "map(time_recording_profile)", "", "Derived from rank"),
        "time-event-type-group-id": ("@custom-string11", "map(time_group)", "", "Derived from rank"),
        "time-recording-admissibility-code": ("", "", "ASC_4_WK", ""),
        "holiday-calendar-code": ("", "", "", "Needs shift group (IT0007): DL = day calendar, A-D = shift"),
        "workschedule-code": ("", "", "", "Needs shift group (IT0007)"),
        "custom-string15": ("", "", "No", ""),
        "custom-string12": ("", "", "No", ""),
        # Personal
        "first-name": (NAME, name_rules + " | name_part(first)", "", ""),
        "last-name": (NAME, name_rules + " | name_part(last, mononym=duplicate)", "", "Decision: single-word names"),
        "display-name": (NAME, name_rules, "", ""),
        "formal-name": (NAME, name_rules, "", ""),
        "title": ("per.Form-of-address key", "map(sap_title)", "", ""),
        "salutation": ("per.Form-of-address key", "map(sap_title)", "", ""),
        "native-preferred-lang": ("per.Communication Lang.", "map(sap_language)", "", ""),
        "gender": ("per.Gender", "map(sap_gender)", "", ""),
        "marital-status": ("per.Marital Status", "map(sap_marital)", "", ""),
        "since": ("per.Marital status since", "date", "", ""),
        "nationality": ("per.Nationality", "country_iso3", "", ""),
        "religion": ("per.Religion", "map(sap_religion)", "", "Letters I/K/P/B/H/A to be confirmed by the client"),
        # Email
        "email-address": ("com.Long ID/Number", "email", "", ""),
        "email-type": ("@email-address", "email_type", "", "Set Settings.company_email_domains"),
        "isPrimary": ("", "", "Yes", ""),
    }
    if kind == "personal" and base == "start-date":
        return "per.Start Date", "date", "", "Start of the current personal-data record"
    if kind in ("jobinfo_hire", "jobinfo_latest") and base == "start-date":
        return "Start Date", "date", "", "Action date"
    if kind == "employment" and base == "start-date":
        return "hire.Start Date", "date", "", "Hire date = first action"
    if kind in ("jobinfo_hire", "jobinfo_latest") and base == "custom-string13":
        return "", "", "", "Overtime eligibility: rule not known yet"
    if kind == "jobinfo_latest" and base == "terminationDate":
        return "", "", "", "Fill for terminated employees (action 08 date) once included"
    if fid in P:
        return P[fid]
    if base in P and kind != "basic":
        return P[base]
    return "", "", "", ""


STARTER_MAPS = [
    ("status", "active", "active", ""), ("status", "terminated", "inactive", ""),
    ("sap_gender", "1", "Male", ""), ("sap_gender", "2", "Female", ""),
    ("sap_title", "1", "Mr", ""), ("sap_title", "2", "Mrs", ""), ("sap_title", "3", "Miss", ""), ("sap_title", "4", "Ms", ""),
    ("sap_marital", "0", "Single", ""), ("sap_marital", "1", "Married", ""), ("sap_marital", "2", "Widowed", ""),
    ("sap_marital", "3", "Divorced", ""), ("sap_marital", "4", "Single", "NM = not married"),
    ("sap_marital", "5", "Separated", "check SF picklist"), ("sap_marital", "6", "", "Unknown -> blank"),
    ("sap_language", "ID", "Indonesian", ""), ("sap_language", "EN", "English", ""),
    ("sap_religion", "29", "90", "Islamic"), ("sap_religion", "31", "90", "Muslim -> Islamic"),
    ("sap_religion", "10", "90", "Mohammedan -> Islamic"), ("sap_religion", "02", "91", "Roman Catholic"),
    ("sap_religion", "36", "92", "Protestant"), ("sap_religion", "01", "92", "Evangelical -> Protestant"),
    ("sap_religion", "20", "92", "Protestant-Lutheran"), ("sap_religion", "25", "92", "Christian Reformed"),
    ("sap_religion", "28", "92", "Evang. Lutheran"), ("sap_religion", "24", "93", "Buddhist"),
    ("sap_religion", "22", "94", "Hindu"),
    ("sap_religion", "I", "90", "TO CONFIRM: I = Islam?"), ("sap_religion", "K", "91", "TO CONFIRM: K = Katolik or Kristen?"),
    ("sap_religion", "P", "92", "TO CONFIRM: P = Protestan?"), ("sap_religion", "B", "93", "TO CONFIRM: B = Buddha?"),
    ("sap_religion", "H", "94", "TO CONFIRM: H = Hindu?"), ("sap_religion", "A", "95", "TO CONFIRM: A = ?"),
]

DECISIONS = [
    ("D01", "Terminated employees", "Migrate the 654 terminated employees? (Settings.include_terminated)", "PENDING"),
    ("D02", "Religion codes", "Meaning of the letter codes I/K/P/B/H/A in IT0002 (ValueMaps sap_religion)", "PENDING"),
    ("D03", "Multiple incumbents", "216 positions have more than one current holder: allow multiple incumbents or split?", "PENDING"),
    ("D04", "Single-word names", "Last name for one-word names: repeat the name (current setting) or other rule?", "PENDING"),
    ("D05", "Compensation", "In scope - waiting for IT0008 wage types/amounts and template 06", "AGREED 17 Dec 2026"),
    ("D06", "Job Info records", "Only HIRE + LATEST records (no full history)", "AGREED 17 Dec 2026"),
    ("D07", "Output format", "CSV in the client template layout", "AGREED 17 Dec 2026"),
    ("D08", "Business e-mail", "Company e-mail domain(s) and source list for business e-mail / username", "PENDING"),
    ("D09", "Date format", "Date format expected by the tenant import (Settings.date_format)", "PENDING"),
]


def _sheet_maps_from_templates(templates: List[SFTemplate]) -> List[Tuple[str, str, str, str]]:
    """Lookup sheets inside the Job Info template (rank -> time profile ...) become value maps."""
    want = {"time profile": "time_profile", "time recording profile": "time_recording_profile",
            "time group": "time_group", "holiday calendar": "holiday_calendar"}
    rows, seen = [], set()
    for t in templates:
        for ref, p in t.picklists.items():
            name = want.get(p.sheet.strip().lower())
            if not name or name in seen:
                continue
            # lookup rows are short keys (rank 2/3A/10, shift group DL/A) pointing at a code
            found = [(name, code, label, f"from template sheet '{p.sheet}' ({os.path.basename(t.path)})")
                     for code, label in p.codes.items() if code != label and label and len(code) <= 3]
            if found:
                rows += found
                seen.add(name)
    return rows


def build_from_templates(tables: List[SourceTable], template_dir: str, out_path: str,
                         template_dir_setting: Optional[str] = None) -> str:
    all_paths = find_templates(template_dir)
    blank = [p for p in all_paths if not os.path.basename(p).lower().startswith("done")]
    templates = [load_template(p) for p in blank]
    have = {classify_template(t) for t in templates}
    for p in all_paths:  # a 'Done' file is used as the template only when no blank template of that kind exists
        if p not in blank:
            t = load_template(p)
            k = classify_template(t)
            if k not in have and k != "other":
                templates.append(t)
                have.add(k)
    kinds = classify_sources(tables)
    act = kinds.get("act_active", []) + kinds.get("act_terminated", [])
    org_p, per_p, pay_p, com_p, cc_p = (_pat(kinds.get(k, [])) for k in ("org", "per", "pay", "com", "cc"))
    act_p = _pat(act)
    sf_data = kinds.get("sf_data", [])

    # foundation data tables (filled FO templates) by kind
    fo_tables: Dict[str, List[SourceTable]] = {}
    for t in sf_data:
        try:
            k = classify_template(load_template(t.path))
        except Exception:
            continue
        if k.startswith("fo_"):
            fo_tables.setdefault(k, []).append(t)
    pos_p = _pat(fo_tables.get("fo_position", [])) or "*Position*"

    ent_rows, field_rows, join_rows, check_rows = [], [], [], []
    company_code = ""
    for t in fo_tables.get("fo_company", []):
        c = find_column(t.df, "externalCode")
        if c is not None and len(t.df):
            company_code = str(t.df[c].iloc[0])

    def add_join(entity, alias, pattern, match="current", as_of="", row_filter="", keys=PID):
        if pattern:
            join_rows.append({"entity": entity, "enabled": "Y", "alias": alias, "sources": pattern,
                              "key_columns": keys, "match": match, "as_of": as_of, "start_column": "",
                              "end_column": "", "row_filter": row_filter})

    order = {k: i for i, k in enumerate(FO_ORDER + EMPLOYEE_ORDER)}
    classified = sorted(((classify_template(t), t) for t in templates), key=lambda x: (order.get(x[0], 99), x[1].name))
    for kind, t in classified:
        ename = re.sub(r"[^A-Za-z0-9]+", "_", re.sub(r"(?i)^done[-_ .]*", "", t.name)).strip("_")
        is_fo = kind.startswith("fo_")
        ids = [c.field_id for c in t.columns]
        key_field = next((k for k in ("USERID", "user-id", "personInfo.person-id-external", "worker", "code", "externalCode")
                          if k in ids), t.columns[0].key if t.columns else "")
        enabled, note = "Y", ""
        if is_fo:
            src = _pat([x for x in fo_tables.get(kind, []) if x.path and os.path.basename(x.path).startswith(os.path.basename(t.path)[:6])]) \
                or _pat(fo_tables.get(kind, []))
            rec, keys, pop, row_filter = "all", "", "", ""
            if not src:
                enabled, note = "N", "No filled foundation file for this template yet"
        else:
            src, rec, keys, pop = act_p, "current", PID, "Y"
            if kind == "jobinfo_hire":
                rec = "first"
            row_filter = "`com.Long ID/Number` != ''" if kind == "email" and com_p else ""
            if kind in WAITING:
                enabled, note = "N", f"Waiting for source data: {WAITING[kind]}"
            if not act_p:
                enabled, note = "N", "No SAP action table (IT0000) found among the sources"
        ent_rows.append({
            "entity": ename, "enabled": enabled, "kind": kind, "template": os.path.basename(t.path),
            "sources": src, "record_mode": rec, "key_columns": keys, "population": pop,
            "start_column": "", "end_column": "", "row_filter": row_filter, "key_field": key_field,
            "output_file": f"{ename}.csv", "split_by": "", "dedupe": "Y", "sort_by": "",
            "seq_field": "", "seq_by": "", "load_order": f"{'1-F' if is_fo else '2-E'}{order.get(kind, 99):02d}",
            "notes": note})
        if not is_fo and act_p:
            m = "asof" if kind == "jobinfo_hire" else "current"
            add_join(ename, "org", org_p, m)
            add_join(ename, "per", per_p, "current")
            add_join(ename, "pay", pay_p, m)
            if kind in ("basic", "email"):
                add_join(ename, "com", com_p, "current", row_filter="`Communication type` == '0010'")
            if kind == "employment":
                add_join(ename, "hire", act_p, "first")
        for c in t.columns:
            if is_fo:
                src_col, rules, default, fnote = c.field_id if c.key == c.field_id else c.key.replace("#", "_"), "", "", ""
                if c.field_id == "[OPERATOR]":
                    src_col = ""
            else:
                src_col, rules, default, fnote = _emp_field_preset(kind, c.key, pos_p, org_p)
            field_rows.append({
                "entity": ename, "sf_field": c.key, "label": c.label, "source": src_col, "rules": rules,
                "default": default, "required": "Y" if c.key == key_field else "", "unique": "",
                "max_length": "60" if c.field_id in ("address1", "homeAddress.address1") else "",
                # values produced by a lookup map are valid by construction (the map comes from the template)
                "picklist": "" if "map(time_" in (rules or "") else suggest_picklist(c, t.picklists), "notes": fnote})

    # compensation placeholder (agreed in scope, waiting for template 06 + IT0008 amounts)
    if act_p and "compensation" not in have:
        from ..sf_catalog import EC_ENTITIES
        ename = "06_Compensation_PLACEHOLDER"
        ent_rows.append({"entity": ename, "enabled": "N", "kind": "compensation", "template": "", "sources": act_p,
                         "record_mode": "current", "key_columns": PID, "population": "Y", "start_column": "",
                         "end_column": "", "row_filter": "", "key_field": "user-id", "output_file": f"{ename}.csv",
                         "split_by": "", "dedupe": "Y", "sort_by": "", "seq_field": "", "seq_by": "",
                         "load_order": f"2-E{order['compensation']:02d}",
                         "notes": "Placeholder: replace with template 06 when received; needs IT0008 wage types + amounts"})
        add_join(ename, "pay", pay_p, "current")
        for sf_field, label, req, rules, _ in EC_ENTITIES["PayComponentRecurring"]:
            src = {"user-id": PID, "start-date": "pay.Start Date"}.get(sf_field, "")
            field_rows.append({"entity": ename, "sf_field": sf_field, "label": label, "source": src,
                               "rules": "date" if sf_field == "start-date" else ("" if sf_field != "user-id" else "clean_text"),
                               "default": {"currency-code": "IDR", "frequency": "MON"}.get(sf_field, ""),
                               "required": "Y" if req else "", "unique": "", "max_length": "", "picklist": "",
                               "notes": "" if src else "Needs IT0008 wage type / amount columns"})

    # checks between objects
    def ent(kind):
        return next((e["entity"] for e in ent_rows if e["kind"] == kind), "")
    jl, jh, bu, dv, dp, jc, ps, sec = (ent(k) for k in ("jobinfo_latest", "jobinfo_hire", "fo_directorate", "fo_division",
                                                         "fo_department", "fo_jobcode", "fo_position", "fo_section"))
    for a, f, b, g, desc in [
        (ent("fo_division_link"), "cust_toBusinessUnit.externalCode", bu, "externalCode", "Division points to an existing directorate"),
        (ent("fo_department_link"), "cust_toDivision.externalCode", dv, "externalCode", "Department points to an existing division"),
        (sec, "cust_toDepartment.externalCode", dp, "externalCode", "Section points to an existing department"),
        (ps, "parentPosition.code", ps, "code", "Parent position exists"),
        (ps, "businessUnit.externalCode", bu, "externalCode", "Position directorate exists"),
        (ps, "division.externalCode", dv, "externalCode", "Position division exists"),
        (ps, "department.externalCode", dp, "externalCode", "Position department exists"),
        (ps, "jobCode.externalCode", jc, "externalCode", "Position job code exists"),
        (jl, "business-unit", bu, "externalCode", "Job Info directorate exists"),
        (jl, "division", dv, "externalCode", "Job Info division exists"),
        (jl, "department", dp, "externalCode", "Job Info department exists"),
        (jl, "job-code", jc, "externalCode", "Job Info job code exists"),
        (jl, "position", ps, "code", "Job Info position exists in the Position file (WARNING until the full position list is delivered)"),
        (jl, "manager-id", jl, "user-id", "Manager is a migrated employee"),
    ]:
        if a and b:
            check_rows.append({"check": "exists_in", "enabled": "Y", "entity": a, "field": f, "ref_entity": b,
                               "ref_field": g, "params": "allow=NO_MANAGER" if f == "manager-id" else "",
                               "severity": "WARNING" if "WARNING until" in desc else "ERROR", "description": desc})
    if ps:
        check_rows.append({"check": "no_cycle", "enabled": "Y", "entity": ps, "field": "code", "ref_entity": "",
                           "ref_field": "parentPosition.code", "params": "", "severity": "ERROR",
                           "description": "No loops in the position hierarchy"})
    for k in ("basic", "jobinfo_latest"):
        e = ent(k)
        kf = next((r["key_field"] for r in ent_rows if r["entity"] == e), "")
        if e and kf:
            check_rows.append({"check": "unique_combo", "enabled": "Y", "entity": e, "field": kf, "ref_entity": "",
                               "ref_field": "", "params": "", "severity": "ERROR", "description": "One record per employee"})

    # org levels from foundation data
    org_rows = []
    for lvl, kind, code, parent, name in [
        ("directorate", "fo_directorate", "externalCode", "", "name.en_US"),
        ("division", "fo_division", "externalCode", "", "name.en_US"),
        ("division", "fo_division_link", "externalCode", "cust_toBusinessUnit.externalCode", ""),
        ("department", "fo_department", "externalCode", "", "name.en_US"),
        ("department", "fo_department_link", "externalCode", "cust_toDivision.externalCode", ""),
        ("section", "fo_section", "externalCode", "cust_toDepartment.externalCode", "externalName"),
    ]:
        if fo_tables.get(kind):
            org_rows.append({"level": lvl, "sources": _pat(fo_tables[kind]), "code_column": code,
                             "parent_column": parent, "name_column": name})

    # settings
    settings = {k: v[0] for k, v in DEFAULT_SETTINGS.items()}
    settings.update({
        "population_table": _pat(kinds.get("population", [])),
        "terminated_table": _pat(kinds.get("act_terminated", [])),
        "population_key": PID, "include_terminated": "FALSE",
        "template_dir": template_dir_setting or template_dir, "output_dir": "../output",
        "validate_picklists": "TRUE", "date_format": "%m/%d/%Y", "header_rows": "2",
    })
    # lookup sheets can be more complete in the 'Done' copies (rank -> time profile rows), so read them all
    vmaps = list(STARTER_MAPS) + _sheet_maps_from_templates(templates + [load_template(p) for p in all_paths if p not in blank])
    if company_code:
        vmaps.append(("company", "8000", company_code, "SAP company code -> SF legal entity (from 01 Company)"))
    code_lists = []
    for t in tables:
        if t.kind == "tabular" and re.search(r"keterangan|sheet2|action type|reason for action", t.sheet, re.I):
            cols = [c for c in t.df.columns if c not in LINEAGE_COLS]
            for r in t.df[cols].head(400).to_dict("records"):
                code_lists.append({"source": t.name, **{f"col{i + 1}": v for i, v in enumerate(r.values())}})

    with pd.ExcelWriter(out_path, engine="openpyxl") as xw:
        pd.DataFrame({"How this mapping was built": [
            "Generated from the client's SF templates and the SAP ECC extracts. Every row is a suggestion.",
            "Entities: one per template. Disabled rows are waiting for source data (see notes).",
            "record_mode: current = record valid on Settings.as_of_date; first = hire record.",
            "Joins: other SAP infotypes joined by Personnel number (alias.Column in FieldMap.source).",
            "FieldMap.picklist: the code list in the template that the value must come from.",
            "OrgLevels: hierarchy used by org_level(); Decisions: open questions for the client.",
        ]}).to_excel(xw, sheet_name="README", index=False)
        pd.DataFrame([{"key": k, "value": v, "description": DEFAULT_SETTINGS.get(k, ("", ""))[1]}
                      for k, v in settings.items()]).to_excel(xw, sheet_name="Settings", index=False)
        pd.DataFrame(ent_rows).to_excel(xw, sheet_name="Entities", index=False)
        pd.DataFrame(field_rows).to_excel(xw, sheet_name="FieldMap", index=False)
        pd.DataFrame(join_rows, columns=["entity", "enabled", "alias", "sources", "key_columns", "match", "as_of",
                                         "start_column", "end_column", "row_filter"]).to_excel(xw, sheet_name="Joins", index=False)
        pd.DataFrame(vmaps, columns=["map_name", "source_value", "target_value", "notes"]).to_excel(xw, sheet_name="ValueMaps", index=False)
        pd.DataFrame(check_rows, columns=["check", "enabled", "entity", "field", "ref_entity", "ref_field", "params",
                                          "severity", "description"]).to_excel(xw, sheet_name="Checks", index=False)
        pd.DataFrame(org_rows, columns=["level", "sources", "code_column", "parent_column", "name_column"]).to_excel(
            xw, sheet_name="OrgLevels", index=False)
        pd.DataFrame(DECISIONS, columns=["id", "topic", "question / decision", "status"]).assign(
            owner="", date="", affects="").to_excel(xw, sheet_name="Decisions", index=False)
        pd.DataFrame(columns=["file_name", "header_row", "sheets", "delimiter", "encoding", "xpath", "notes"]).to_excel(
            xw, sheet_name="ReaderOverrides", index=False)
        pd.DataFrame(code_lists).to_excel(xw, sheet_name="CodeLists", index=False)
        from ..rules import list_rules
        pd.DataFrame(list_rules()).to_excel(xw, sheet_name="Rules", index=False)
    _beautify(out_path)
    return out_path
