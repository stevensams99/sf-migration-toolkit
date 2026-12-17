"""Tests for v0.3: client templates, SAP record selection, joins, picklists, org tree, coverage, compare, load pack.
Uses only synthetic data (samples/make_sap_samples.py)."""
import csv
import os
import subprocess
import sys
import zipfile

import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sfmig import sap  # noqa: E402
from sfmig.cleaner import check_picklist  # noqa: E402
from sfmig.orgtree import OrgTree  # noqa: E402
from sfmig.rules import RuleContext, apply_chain, parse_chain  # noqa: E402
from sfmig.templates import Picklist, load_template, read_template_data, suggest_picklist  # noqa: E402

SAP = os.path.join(ROOT, "samples", "sap")


@pytest.fixture(scope="module")
def samples():
    subprocess.run([sys.executable, os.path.join(ROOT, "samples", "make_sap_samples.py")], check=True,
                   capture_output=True)
    return SAP


@pytest.fixture(scope="module")
def run_result(samples, tmp_path_factory):
    from sfmig.pipeline import init_from_templates, run
    d = tmp_path_factory.mktemp("sap")
    mp = str(d / "mapping.xlsx")
    init_from_templates([os.path.join(samples, "source")], os.path.join(samples, "templates"), mp)
    out = run([os.path.join(samples, "source"), os.path.join(samples, "templates")], mp, str(d / "out"))
    return mp, out


def read_csv(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.reader(f))


def rows_by_key(path, key):
    rows = read_csv(path)
    hdr = rows[0]
    return {r[hdr.index(key)]: dict(zip(hdr, r)) for r in rows[2:]}


# ---------------------------------------------------------------- templates
def test_template_keys_repeats_and_examples(samples):
    t = load_template(os.path.join(samples, "templates", "01._Basic_Info.xlsx"))
    assert t.keys[:3] == ["STATUS", "USERID", "USERID#2"] and "EMAIL#2" in t.keys
    assert t.example_rows == 1 and t.data_rows == 0


def test_template_picklists_and_links(samples):
    t = load_template(os.path.join(samples, "templates", "04b._Job_Information_LATEST.xlsx"))
    assert t.picklist("Location").codes["2000"] == "ACME Anyer"
    links = {c.key: suggest_picklist(c, t.picklists) for c in t.columns}
    assert links["event-reason"] == "Event Reason Code"
    assert links["custom-string11"] == "Personal Grade (same as Rank)"
    assert links["start-date"] == ""  # dates never get a picklist


def test_read_filled_template(samples):
    t, df = read_template_data(os.path.join(samples, "templates", "17._Position.xlsx"))
    assert len(df) == 4 and "parentPosition.code" in df.columns


def test_picklist_autofix_and_errors():
    pl = Picklist("Rank", "", {"02": "02", "05": "05", "3A": "3A"})
    assert check_picklist("5", pl)[:2] == ("05", "INFO")
    assert check_picklist("3a", pl)[0] == "3A"
    assert check_picklist("99", pl)[1] == "ERROR"
    loc = Picklist("Location", "", {"1000": "ACME Jakarta", "2000": "ACME Anyer"})
    assert check_picklist("ACME Anyer", loc)[0] == "2000"
    assert check_picklist("ANYER", loc)[1] == "ERROR"


# ---------------------------------------------------------------- SAP record selection
def test_select_records_modes():
    df = pd.DataFrame({"P": ["1", "1", "2"], "Start Date": ["2015-01-01", "2023-01-01", "2020-01-01"],
                       "End Date": ["2022-12-31", "9999-12-31", "2021-12-31"], "v": ["old", "new", "left"]})
    cur = sap.select_records(df, ["P"], "Start Date", "End Date", "current", "2024-06-01")
    assert dict(zip(cur.P, cur.v)) == {"1": "new", "2": "left"}  # person 2 left: latest record kept
    first = sap.select_records(df, ["P"], "Start Date", "End Date", "first", "2024-06-01")
    assert dict(zip(first.P, first.v))["1"] == "old"


def test_join_index_asof():
    j = pd.DataFrame({"P": ["1", "1"], "Start Date": ["2015-01-01", "2023-01-01"],
                      "End Date": ["2022-12-31", "9999-12-31"], "x": ["a", "b"]})
    idx = sap.JoinIndex(j, ["P"], "Start Date", "End Date")
    assert idx.get(("1",), "asof", "2016-05-05")["x"] == "a"
    assert idx.get(("1",), "current", "2024-01-01")["x"] == "b"


# ---------------------------------------------------------------- rules
def run_rule(spec, value, **kw):
    ctx = RuleContext(settings={"date_format": "%Y-%m-%d", "as_of_date": "2025-01-01"}, **kw)
    return apply_chain(value, parse_chain(spec), ctx), ctx.issues


def test_country_email_dependent_years():
    assert run_rule("country_iso3", "ID")[0] == "IDN"
    assert run_rule("country_iso3", "Indonesia")[0] == "IDN"
    assert run_rule("email_type(domains=acme.co.id)", "a@acme.co.id")[0] == "Business"
    assert run_rule("email_type(domains=acme.co.id)", "a@gmail.com")[0] == "Personal"
    ctx = RuleContext()
    ch = parse_chain("dependent_id")
    assert [apply_chain("123", ch, ctx), apply_chain("123", ch, ctx), apply_chain("9", ch, ctx)] == ["123A", "123B", "9A"]
    assert run_rule("years_since", "2015-01-01")[0] == "10"
    assert run_rule("username", "Heri Suwartono")[0] == "heri.suwartono"


def test_org_level():
    t = OrgTree()
    t.add("D1", "directorate")
    t.add("V1", "division", "D1")
    t.add("P1", "department", "V1")
    t.add("S1", "section", "P1")
    ctx_kw = {"extras": {"org_tree": t}}
    assert run_rule("org_level(division)", "S1", **ctx_kw)[0] == "V1"
    assert run_rule("org_level(directorate)", "P1", **ctx_kw)[0] == "D1"
    out, issues = run_rule("org_level(department)", "XX", **ctx_kw)
    assert out == "" and issues[0][0] == "WARNING"
    t.add("V2", "division", "D9")
    assert any("D9" in p for p in t.problems())


def test_map_is_zero_insensitive():
    out, _ = run_rule("map(rank)", "05", value_maps={"rank": {"5": "Permanent_0407"}})
    assert out == "Permanent_0407"


# ---------------------------------------------------------------- end to end (synthetic ECC)
def test_e2e_job_info_latest(run_result):
    _, out = run_result
    jl = rows_by_key(os.path.join(out["load_dir"], "04b_Job_Information_LATEST.csv"), "user-id")
    assert set(jl) == {"90000001", "90000002", "90000003"}   # 90000004 held back, 90000009 terminated (excluded)
    r = jl["90000001"]
    assert r["event-reason"] == "0503"                       # action 05 + reason 03
    assert r["custom-string11"] == "05"                      # '5' fixed to picklist code
    assert r["time-type-profile-code"] == "Permanent_0407"   # derived from rank
    assert r["manager-id"] == "90000002"                     # holder of the parent position
    assert r["department"] == "70000020" and r["company"] == "70000001"
    assert jl["90000002"]["division"] == "70000005"          # walked up the org tree
    assert jl["90000003"]["manager-id"] == "90000001"


def test_e2e_hire_record_and_template_layout(run_result):
    _, out = run_result
    rows = read_csv(os.path.join(out["load_dir"], "04a_Job_Information_HIRE.csv"))
    hire = {r[0]: r for r in rows[2:]}
    assert hire["90000001"][2] == "1001" and hire["90000001"][4] == "70000101"   # first action + org as of that date
    basic = read_csv(os.path.join(out["load_dir"], "01_Basic_Info.csv"))
    assert basic[0][:3] == ["STATUS", "USERID", "USERID"]                        # repeated IDs kept
    assert basic[1][2] == "User ID"


def test_e2e_personal_and_email(run_result):
    _, out = run_result
    pi = rows_by_key(os.path.join(out["load_dir"], "05_Personal_Information.csv"), "personInfo.person-id-external")
    assert pi["90000001"]["first-name"] == "Budi" and pi["90000001"]["nationality"] == "IDN"
    assert pi["90000003"]["last-name"] == "Sukarno"                              # mononym rule
    assert pi["90000002"]["religion"] == "90"
    em = read_csv(os.path.join(out["load_dir"], "08_Email_Information.csv"))
    assert all(r[0] for r in em[2:])                                             # people without e-mail skipped


def test_e2e_reports_coverage_pack(run_result):
    _, out = run_result
    x = pd.read_excel(out["report"], sheet_name=None, dtype=str, keep_default_na=False)
    cov = x["Coverage"].set_index("entity")
    assert cov.loc["04b_Job_Information_LATEST", "population"] == "4"
    msgs = " ".join(x["AllIssues"]["message"])
    assert "parent 70000099 does not exist" in msgs
    assert "'X' has no mapping in value map 'sap_religion'" in msgs
    assert "Decisions" in x
    with zipfile.ZipFile(out["load_pack"]) as z:
        names = z.namelist()
    assert "00_CHECKLIST.txt" in names
    first_employee = next(i for i, n in enumerate(names) if "Basic_Info" in n)
    assert any("Company" in n for n in names[:first_employee])                  # foundation before employees


def test_compare_with_done(run_result, tmp_path):
    from sfmig.compare import compare
    _, out = run_result
    import openpyxl
    done = tmp_path / "Done-04b.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["user-id", "start-date", "event-reason", "custom-string11", "location"])
    ws.append(["User ID", "Event Date", "Event Reason", "Rank", "Location"])
    import datetime as dt
    ws.append(["90000001", dt.datetime(2023, 1, 1), "0503", "5", "ANYER"])
    wb.save(done)
    summary, diffs, totals = compare(str(done), os.path.join(out["load_dir"], "04b_Job_Information_LATEST.csv"))
    s = summary.set_index("field")
    assert totals["matched_rows"] == 1
    assert s.loc["start-date", "same"] == 1 and s.loc["event-reason", "same"] == 1
    assert s.loc["location", "different"] == 1 and s.loc["custom-string11", "different"] == 1
