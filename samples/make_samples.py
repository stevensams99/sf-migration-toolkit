"""Generate deliberately MESSY dummy client data (Indonesian HR style) to test the toolkit
before the real client files arrive.

    python samples/make_samples.py          -> samples/source/*  (+ samples/mapping_demo.xlsx)
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import sys

import openpyxl
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "source")
sys.path.insert(0, os.path.dirname(HERE))


def make_excel(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data Karyawan"
    ws["A1"] = "PT MAJU JAYA SEJAHTERA - DATA KARYAWAN AKTIF"
    ws["A2"] = "Per 30 November 2026"
    hdr = ["NIP", "Nama Lengkap", "Jenis Kelamin", "Tanggal Lahir", "Tempat Lahir", "NIK KTP", "Email",
           "No HP", "Tanggal Masuk", "Status Kepegawaian", "Perusahaan", "Departemen", "Lokasi", "Jabatan",
           "NIP Atasan", "Gaji Pokok", "Status Perkawinan", "Agama", "Kewarganegaraan"]
    ws.append([])
    ws.append(hdr)  # header on row 4
    rows = [
        [1001, "BUDI SANTOSO, S.E., M.M.", "L", dt.datetime(1985, 3, 15), "jakarta", "3171011503850001",
         "Budi.Santoso@MajuJaya.co.id ", "0812-3456-7890", dt.datetime(2010, 1, 4), "Tetap", "PT Maju Jaya",
         "Finance", "Jakarta HO", "Finance Manager", "", "Rp 25.000.000", "Kawin", "Islam", "WNI"],
        [1002, "  siti   nurhaliza ", "P", "21/07/1990", "Bandung", 3273016107900002.0,
         "siti.n@majujaya.co.id", "+62 813 1111 2222", "15/02/2015", "Tetap", "PT Maju Jaya",
         "Finance", "Jakarta HO", "Accountant", 1001, "12.500.000", "Belum Kawin", "Islam", "Indonesia"],
        [1003, "Dr. Ir. H. Ahmad Fauzi", "Laki-laki", "1 Januari 1980", "Surabaya", "3578010101800003",
         "ahmad.fauzi@majujaya", "081298765432", 40179, "Kontrak", "PT Maju Jaya", "IT", "Jakarta HO",
         "IT Lead", 1001, "18,000,000", "Menikah", "Islam", "WNI"],
        [1004, "Sukarno", "Pria", "06/06/1975", "Blitar", "3505010606750004", "sukarno@majujaya.co.id",
         "8111234567", "2012-07-01", "PKWT", "PT Maju Jaya", "Operations", "Surabaya Branch", "Ops Head",
         1003, "Rp20.000.000,00", "Kawin", "Katholik", "WNI"],
        [1005, "dewi lestari", "Wanita", "1995-13-01", "Medan", "12710155950005", "DEWI@MAJUJAYA.CO.ID",
         "(021) 555-1234 ext 12", "01-Mar-2020", "Magang", "PT Maju Jaya", "HRD", "Jakarta HO", "HR Intern",
         1006, "4.500.000", "Lajang", "Kristen", "WNI"],
        [1006, "Rina Wijaya", "P", "05/04/1992", "Jakarta", "3171014504920006", "rina.wijaya@majujaya.co.id",
         "0857-1234-5678", "10/10/2018", "Tetap", "PT Maju Jaya", "HRD", "Jakarta HO", "HR Manager", 1007,
         "15000000", "Kawin", "Buddha", "WNI"],
        [1007, "Hendra Gunawan", "L", "12/12/1988", "Semarang", "3374011212880007", "hendra.g@majujaya.co.id",
         "0812 7777 8888", "02/01/2016", "Tetap", "PT Maju Jaya", "HRD", "Jakarta HO", "HR Director", 1006,
         "35.000.000", "Kawin", "Konghucu", "WNI"],
        [1008, "Agus Salim", "L", "", "Padang", "", "agus.salim@majujaya.co.id", "", "", "Tetap",
         "PT Maju Jaya", "Logistics", "Bekasi Warehouse", "Driver", 9999, "6.000.000", "Kawin", "Islam", "WNI"],
    ]
    for r in rows:
        ws.append(r)
    ws.append(rows[1])  # exact duplicate row
    ws.append(["", "TOTAL", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""])
    for row in ws.iter_rows(min_row=5, max_col=1):
        row[0].number_format = "00000"  # NIP shown as 01001 in Excel
    wb.save(path)


def make_csv(path):
    text = ("NIP;Nama Lengkap;Jenis Kelamin;Tanggal Lahir;Tempat Lahir;NIK KTP;Email;No HP;Tanggal Masuk;"
            "Status Kepegawaian;Perusahaan;Departemen;Lokasi;Jabatan;NIP Atasan;Gaji Pokok;Status Perkawinan;"
            "Agama;Kewarganegaraan\n"
            "02001;José Ramírez;L;03/25/1987;Manila;;jose.r@majujaya.co.id;0813-2222-3333;01/06/2021;Kontrak;"
            "PT Maju Jaya Logistik;Logistics;Surabaya Branch;Supervisor;01004;9.750.000;Kawin;Katolik;Filipina\n"
            "02002;Putu Ayu;P;7 Agustus 1993;Denpasar;5171014708930009;putu.ayu@majujaya.co.id;6281234500011;"
            "2019-08-17;Tetap;PT Maju Jaya Logistik;Logistics;Surabaya Branch;Admin;02001;7.250.000;Belum Kawin;"
            "Hindu;WNI\n")
    with open(path, "w", encoding="cp1252") as f:  # legacy Windows encoding on purpose
        f.write(text)


def make_docx(path):
    import docx
    d = docx.Document()
    d.add_paragraph("Daftar Kontak Darurat Karyawan")
    t = d.add_table(rows=1, cols=4)
    for c, h in zip(t.rows[0].cells, ["NIP", "Nama Kontak Darurat", "Hubungan", "No HP Darurat"]):
        c.text = h
    for r in [("01001", "Ani Santoso", "Istri", "0812-9999-0000"), ("01002", "Bambang", "Ayah", "0813 1212 3434"),
              ("01004", "Megawati", "Anak", "08111999888"), ("01006", "Tono", "Sepupu", "021-777-888")]:
        cells = t.add_row().cells
        for c, v in zip(cells, r):
            c.text = v
    d.save(path)


def make_media(folder):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (400, 500), (200, 220, 240))
    ImageDraw.Draw(img).text((20, 20), "Employee 1001 photo", fill=(0, 0, 0))
    img.save(os.path.join(folder, "1001_photo.jpg"), quality=90)
    if shutil.which("ffmpeg"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=160x120:rate=10",
                        "-pix_fmt", "yuv420p", os.path.join(folder, "1002_intro.mp4")], check=False)


def make_demo_mapping(src_folder, out_path):
    """Starter mapping + the demo-specific edits a consultant would make."""
    from sfmig.mapping import build_skeleton
    from sfmig.readers import expand_paths, read_paths
    tables, _, _ = read_paths(expand_paths([src_folder]))
    build_skeleton(tables, out_path, ["BasicImport", "PersonalInfo", "JobInfo", "NationalID", "Phone",
                                      "Email", "EmergencyContact", "PayComponentRecurring"])
    x = pd.read_excel(out_path, sheet_name=None, dtype=str, keep_default_na=False)
    ent, fm, vm = x["Entities"], x["FieldMap"], x["ValueMaps"]
    st = x["Settings"]
    for k, v in {"custom_rules_dir": "../custom_rules", "template_dir": "../templates", "output_dir": "../output"}.items():
        st.loc[st.key == k, "value"] = v
    emp_sources = "data_karyawan.xlsx::*;karyawan_cabang.csv"
    ent.loc[:, "sources"] = emp_sources
    ent.loc[ent.entity == "EmergencyContact", "sources"] = "kontak_darurat.docx::table1"
    # the TOTAL footer row has no NIP -> filter it out
    ent.loc[ent.entity != "EmergencyContact", "row_filter"] = "NIP != ''"
    ent.loc[ent.entity == "BasicImport", "split_by"] = ""

    def setf(entity, field, **kw):
        m = (fm.entity == entity) & (fm.sf_field == field)
        for k, v in kw.items():
            fm.loc[m, k] = v

    for e in fm.entity.unique():
        for f in ("USERID", "user-id", "person-id-external"):
            setf(e, f, source="NIP", rules="clean_text | digits_only | pad(5)")
    setf("BasicImport", "USERNAME", source="@USERID", rules="")
    setf("BasicImport", "MANAGER", source="NIP Atasan", rules="clean_text | digits_only | pad(5) | default(NO_MANAGER)")
    setf("BasicImport", "STATUS", source="", rules="", default="active")
    setf("BasicImport", "DEPARTMENT", source="Departemen")
    setf("BasicImport", "HR", source="", rules="")
    setf("PersonalInfo", "start-date", source="Tanggal Masuk", rules="date(dayfirst=auto)")
    setf("PersonalInfo", "nationality", source="Kewarganegaraan")
    setf("JobInfo", "start-date", source="Tanggal Masuk", rules="date(dayfirst=auto)")
    setf("JobInfo", "event-reason", source="", rules="", default="HIREHIRE")
    setf("JobInfo", "manager-id", source="NIP Atasan", rules="clean_text | digits_only | pad(5) | default(NO_MANAGER)")
    setf("JobInfo", "business-unit", source="", rules="")
    setf("JobInfo", "division", source="", rules="")
    setf("JobInfo", "job-code", source="Jabatan", rules="clean_text | upper_code")
    setf("JobInfo", "pay-grade", source="", rules="")
    setf("JobInfo", "standard-hours", source="", rules="", default="40")
    setf("JobInfo", "cost-center", source="", rules="")
    setf("NationalID", "national-id", source="NIK KTP", rules="nik(severity=ERROR)")
    setf("Phone", "phone-number", source="No HP", rules="phone(format=local)")
    setf("Email", "email-address", source="Email", rules="email")
    setf("BasicImport", "STATUS", source="", rules="terminated_to_status")  # custom rule example
    setf("PayComponentRecurring", "start-date", source="Tanggal Masuk", rules="date(dayfirst=auto)")
    setf("PayComponentRecurring", "pay-component", source="", rules="", default="BASE_SALARY")
    setf("PayComponentRecurring", "paycompvalue", source="Gaji Pokok")
    setf("EmergencyContact", "person-id-external", source="NIP", rules="clean_text | digits_only | pad(5)")
    setf("EmergencyContact", "name", source="Nama Kontak Darurat")
    setf("EmergencyContact", "relationship", source="Hubungan")
    setf("EmergencyContact", "phone", source="No HP Darurat")

    extra = [("company", "PT Maju Jaya", "MJS"), ("company", "PT Maju Jaya Logistik", "MJL"),
             ("location", "Jakarta HO", "JKT01"), ("location", "Surabaya Branch", "SBY01"),
             ("department", "Finance", "FIN"), ("department", "IT", "IT"), ("department", "HRD", "HR"),
             ("department", "Operations", "OPS"), ("department", "Logistics", "LOG"),
             ("employee_class", "Tetap", "PERM")]
    vm = pd.concat([vm, pd.DataFrame(extra, columns=["map_name", "source_value", "target_value"])], ignore_index=True)
    with pd.ExcelWriter(out_path, engine="openpyxl") as xw:
        for name, df in x.items():
            {"Entities": ent, "FieldMap": fm, "ValueMaps": vm, "Settings": st}.get(name, df).to_excel(xw, sheet_name=name, index=False)
    from sfmig.mapping import _beautify
    _beautify(out_path, n_src_cols=len(x["SourceColumns"]))


if __name__ == "__main__":
    os.makedirs(SRC, exist_ok=True)
    make_excel(os.path.join(SRC, "data_karyawan.xlsx"))
    make_csv(os.path.join(SRC, "karyawan_cabang.csv"))
    make_docx(os.path.join(SRC, "kontak_darurat.docx"))
    media = os.path.join(SRC, "media")
    os.makedirs(media, exist_ok=True)
    make_media(media)
    make_demo_mapping(SRC, os.path.join(HERE, "mapping_demo.xlsx"))
    print("Sample data written to", SRC)
    print("Demo mapping written to", os.path.join(HERE, "mapping_demo.xlsx"))
