import datetime as dt
import os
import subprocess
import sys

import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sfmig.media import encode_file, restore_media, write_media_workbook  # noqa: E402
from sfmig.readers import read_paths  # noqa: E402
from sfmig.readers.common import cell_to_text, detect_header_row  # noqa: E402
from sfmig.rules import RuleContext, apply_chain, parse_chain  # noqa: E402


def run(spec, value, **ctx_kw):
    ctx = RuleContext(settings={"date_format": "%Y-%m-%d", "country_code": "62"}, **ctx_kw)
    out = apply_chain(value, parse_chain(spec), ctx)
    return out, ctx.issues


# ---------------------------------------------------------------- readers
def test_cell_to_text_keeps_information():
    assert cell_to_text(123.0) == "123"
    assert cell_to_text(123, "00000") == "00123"
    assert cell_to_text(dt.datetime(2020, 1, 2)) == "2020-01-02"
    assert cell_to_text(0.1) == "0.1"
    assert cell_to_text(None) == ""


def test_header_detection_skips_title_rows():
    rows = [["PT ABC DATA"], [""], ["NIP", "Nama", "Tgl Lahir"], ["1", "Budi", "2020-01-01"]]
    assert detect_header_row(rows) == 2


def test_csv_legacy_encoding_and_semicolon(tmp_path):
    p = tmp_path / "x.csv"
    p.write_bytes("ID;Nama\n001;José\n".encode("cp1252"))
    tables, _, errors = read_paths([str(p)])
    assert not errors
    df = tables[0].df
    assert df.loc[0, "ID"] == "001" and df.loc[0, "Nama"] == "José"


def test_bad_file_does_not_stop_batch(tmp_path):
    bad = tmp_path / "broken.xlsx"
    bad.write_bytes(b"not really excel")
    good = tmp_path / "ok.csv"
    good.write_text("a,b\n1,2\n")
    tables, _, errors = read_paths([str(bad), str(good)])
    assert len(errors) == 1 and len(tables) == 1


# ---------------------------------------------------------------- rules
@pytest.mark.parametrize("raw,expected", [
    ("15/02/2015", "2015-02-15"), ("2015-02-15", "2015-02-15"), ("1 Januari 1980", "1980-01-01"),
    ("01-Mar-2020", "2020-03-01"), ("40179", "2010-01-01"), ("7 Agustus 1993", "1993-08-07"),
    ("20190817", "2019-08-17"), ("05/04/92", "1992-04-05"),
])
def test_date_formats(raw, expected):
    out, issues = run("date(dayfirst=true)", raw)
    assert out == expected, issues


def test_date_invalid_is_error():
    out, issues = run("date", "1995-13-01")
    assert issues and issues[0][0] == "ERROR"


def test_date_auto_dayfirst_from_column():
    ctx_vals = ["03/25/1987", "01/06/2021"]  # 25 cannot be a month -> month first
    out, _ = run("date(dayfirst=auto)", "01/06/2021", column_values=ctx_vals, entity="E", field="F")
    assert out == "2021-01-06"


@pytest.mark.parametrize("raw,fmt,expected", [
    ("0812-3456-7890", "e164", "+6281234567890"), ("+62 813 1111 2222", "local", "081311112222"),
    ("8111234567", "e164", "+628111234567"), ("(021) 555-1234 ext 12", "local", "0215551234"),
])
def test_phone(raw, fmt, expected):
    assert run(f"phone(format={fmt})", raw)[0] == expected


@pytest.mark.parametrize("raw,expected", [
    ("Rp 25.000.000", "25000000"), ("18,000,000", "18000000"), ("Rp20.000.000,00", "20000000"),
    ("1.234,5", "1234.5"), ("1,5", "1.5"), ("(500)", "-500"),
])
def test_number(raw, expected):
    assert run("number", raw)[0] == expected


def test_name_handling():
    assert run("clean_text | strip_titles | title | name_part(first)", "  DR. IR. H. AHMAD  FAUZI, S.E.")[0] == "Ahmad"
    assert run("strip_titles | title | name_part(last)", "BUDI SANTOSO, S.E., M.M.")[0] == "Santoso"
    out, issues = run("name_part(last, mononym=duplicate)", "Sukarno")
    assert out == "Sukarno" and issues[0][0] == "INFO"
    assert run("title", "muhammad bin abdullah")[0] == "Muhammad bin Abdullah"


def test_nik():
    assert run("nik", "3171011503850001")[0] == "3171011503850001"
    assert run("nik", "3.17101E+15")[1][0][0] == "ERROR"
    assert run("nik", "12710155950005")[1][0][0] == "ERROR"


def test_map_and_fuzzy_hint():
    maps = {"gender": {"l": "M", "laki-laki": "M", "p": "F"}}
    assert run("map(gender)", " Laki-Laki ", value_maps=maps)[0] == "M"
    out, issues = run("map(gender)", "Laki2", value_maps=maps)
    assert issues and "no mapping" in issues[0][1]


def test_parse_chain_quotes_and_text_args():
    chain = parse_chain('replace("[,|]", ";") | default(00123) | regex("^\\d{3}$", severity=WARNING)')
    assert chain[0][1] == ["[,|]", ";"]
    assert chain[1][1] == ["00123"]  # leading zeros kept
    assert run("default(00123)", "")[0] == "00123"


def test_unknown_rule_raises():
    with pytest.raises(KeyError):
        parse_chain("trim | does_not_exist")


def test_email():
    assert run("email", " Budi.S@Maju.CO.ID ")[0] == "budi.s@maju.co.id"
    assert run("email", "budi@maju")[1][0][0] == "ERROR"


# ---------------------------------------------------------------- media
def test_media_roundtrip_large_file(tmp_path):
    data = os.urandom(150_000)  # needs several 32k chunks
    src = tmp_path / "777_video.bin"
    src.write_bytes(data)
    rec = encode_file(str(src), {"media_key_regex": r"^(\d+)"})
    assert rec["chunks"] > 1 and rec["key"] == "777"
    wb = write_media_workbook([rec], str(tmp_path / "m.xlsx"))
    res = restore_media(wb, str(tmp_path / "restored"))
    assert res[0]["status"] == "OK"
    assert (tmp_path / "restored" / "777_video.bin").read_bytes() == data


def test_media_too_large_not_embedded(tmp_path):
    src = tmp_path / "big.bin"
    src.write_bytes(b"0" * 2_000_000)
    rec = encode_file(str(src), {"max_media_mb": 1})
    assert rec["status"] == "TOO_LARGE" and rec["base64"] == ""


# ---------------------------------------------------------------- end to end
def test_end_to_end_samples(tmp_path):
    subprocess.run([sys.executable, os.path.join(ROOT, "samples", "make_samples.py")], check=True,
                   capture_output=True)
    from sfmig.pipeline import run as run_pipeline
    out = run_pipeline([os.path.join(ROOT, "samples", "source")],
                       os.path.join(ROOT, "samples", "mapping_demo.xlsx"), str(tmp_path))
    summary = pd.read_excel(out["report"], sheet_name="Summary")
    basic = summary[summary.entity == "BasicImport"].iloc[0]
    assert basic.rows_written + basic.rows_rejected == 10  # 8 xlsx (1 dup, 1 footer removed) + 2 csv
    lines = open(os.path.join(out["load_dir"], "BasicImport.csv"), encoding="utf-8").read().splitlines()
    assert lines[0].startswith("STATUS,USERID") and lines[1].startswith("Status,User ID")
    issues = pd.read_excel(out["report"], sheet_name="AllIssues")
    msgs = " ".join(issues.message.astype(str))
    assert "Circular reporting line" in msgs and "not found in BasicImport.USERID" in msgs
    assert "User rejected in BasicImport" in msgs  # cascade


# ---------------------------------------------------------------- web UI API
def test_webapp_api_flow(tmp_path, monkeypatch):
    import json
    import threading
    import time
    import urllib.request
    from http.server import ThreadingHTTPServer
    from sfmig.webapp import server as web
    monkeypatch.setattr(web, "WORK_ROOT", str(tmp_path))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, method="GET", body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(base + path, data=data, method=method)
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    call("/api/upload?project=p&path=sub/emp.csv", "PUT", raw=b"NIP,Nama\n001,Budi\n")
    assert call("/api/state?project=p")["files"][0]["path"] == "sub/emp.csv"
    job = call("/api/task/profile", "POST", {"project": "p"})["job"]
    for _ in range(100):
        j = call(f"/api/job?id={job}")
        if j["status"] != "running":
            break
        time.sleep(0.1)
    assert j["status"] == "done", j["error"]
    assert j["result"]["tables"][0]["rows"] == "1"
    # path traversal is refused
    try:
        urllib.request.urlopen(base + "/api/download?project=p&path=../../etc/passwd")
        assert False, "should be refused"
    except urllib.error.HTTPError as e:
        assert e.code == 403
    srv.shutdown()
