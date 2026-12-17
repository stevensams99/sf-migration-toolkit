"""Synthetic SAP ECC extracts + SF templates (made-up people, no client data) to test the ECC workflow.

    python samples/make_sap_samples.py   -> samples/sap/source/*.xlsx and samples/sap/templates/*.xlsx
"""
from __future__ import annotations

import datetime as dt
import os

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "sap", "source")
TPL = os.path.join(HERE, "sap", "templates")
D = dt.datetime
OPEN = D(9999, 12, 31)


def book(path, sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(path)


def sources():
    os.makedirs(SRC, exist_ok=True)
    act_h = ["Personnel number", "End Date", "Start Date", "Changed on", "Changed by", "Action Type",
             "Reason for Action", "Employment status", "Spec.payment status"]
    book(os.path.join(SRC, "Active_Employee.XLSX"), [
        ("Active Period", [act_h,
                           ["90000001", OPEN, D(2023, 1, 1), D(2023, 1, 5), "HR", "05", "03", "3", "1"],
                           ["90000002", OPEN, D(2022, 6, 1), D(2022, 6, 2), "HR", "01", "02", "3", "1"],
                           ["90000003", OPEN, D(2024, 3, 1), D(2024, 3, 2), "HR", "03", "01", "3", "1"],
                           ["90000004", OPEN, D(2024, 7, 1), D(2024, 7, 2), "HR", "01", "01", "3", "1"]]),
        ("History Active Emp", [act_h,
                                ["90000001", D(2022, 12, 31), D(2015, 2, 1), D(2015, 2, 2), "HR", "10", "01", "3", "1"],
                                ["90000003", D(2024, 2, 29), D(2019, 4, 1), D(2019, 4, 2), "HR", "01", "03", "3", "1"]]),
        ("Action Type", [["Act.", "Name of Action type"], ["01", "Hiring"], ["03", "Org. Reassignment"],
                         ["05", "Rank - Up"], ["08", "Termination"], ["10", "Hiring Migrate"]]),
    ])
    book(os.path.join(SRC, "Non_Active_Employee.XLSX"), [("Sheet1", [act_h,
        ["90000009", D(2023, 12, 31), D(2018, 1, 1), D(2018, 1, 2), "HR", "01", "01", "3", "1"],
        ["90000009", OPEN, D(2024, 1, 1), D(2024, 1, 2), "HR", "08", "01", "0", "1"]])])
    org_h = ["Personnel number", "End Date", "Start Date", "Changed on", "Changed by", "Company Code", "Personnel area",
             "Employee group", "Employee subgroup", "Organizational key", "Personnel subarea", "Payroll area",
             "Cost Center", "Organizational unit", "Position", "Job key"]
    book(os.path.join(SRC, "PA0001_Org_Assignment.XLSX"), [("Sheet1", [org_h,
        ["90000001", D(2022, 12, 31), D(2015, 2, 1), D(2015, 2, 1), "HR", "8000", "2000", "1", "12", "", "2100", "24", "0008102022", "70000020", "70000101", "70000043"],
        ["90000001", OPEN, D(2023, 1, 1), D(2023, 1, 1), "HR", "8000", "2000", "1", "11", "", "2100", "24", "0008102022", "70000020", "70000102", "70000042"],
        ["90000002", OPEN, D(2022, 6, 1), D(2022, 6, 1), "HR", "8000", "1000", "1", "10", "", "1100", "13", "0008101000", "70000010", "70000100", "70000040"],
        ["90000003", OPEN, D(2024, 3, 1), D(2024, 3, 1), "HR", "8000", "2000", "1", "12", "", "2100", "24", "0008102022", "70000099", "70000103", "70000043"],
        ["90000004", OPEN, D(2024, 7, 1), D(2024, 7, 1), "HR", "8000", "2000", "2", "12", "", "2100", "24", "0008102022", "70000020", "70000104", "0"]])])
    per_h = ["Personnel number", "End Date", "Start Date", "Changed on", "Changed by", "Full Name", "Form-of-address key",
             "Gender", "Date of birth", "Country of Birth", "Birthplace", "Nationality", "Communication Lang.",
             "Religion", "Marital Status", "Marital status since"]
    book(os.path.join(SRC, "Basic_Info_Personal_Data.XLSX"), [("Personal Data", [per_h,
        ["90000001", OPEN, D(1985, 3, 15), D(2015, 2, 1), "HR", "BUDI SANTOSO, S.E.", "1", "1", D(1985, 3, 15), "ID", "jakarta", "ID", "ID", "29", "1", D(2012, 5, 1)],
        ["90000002", OPEN, D(1990, 7, 21), D(2022, 6, 1), "HR", "SITI NURHALIZA", "2", "2", D(1990, 7, 21), "ID", "Bandung", "ID", "ID", "I", "0", None],
        ["90000003", OPEN, D(1980, 1, 1), D(2019, 4, 1), "HR", "SUKARNO", "1", "1", D(1980, 1, 1), "ID", "Blitar", "ID", "EN", "K", "1", D(2005, 1, 1)],
        ["90000004", OPEN, D(1999, 9, 9), D(2024, 7, 1), "HR", "DEWI LESTARI", "4", "2", D(1999, 9, 9), "ID", "Medan", "ID", "ID", "X", "0", None]]),
        ("Keterangan", [["Title", "", "Gender", ""], ["1", "Mr", "1", "Male"], ["2", "Mrs", "2", "Female"]])])
    pay_h = ["Personnel number", "End Date", "Start Date", "Changed on", "Changed by", "Reason for Change",
             "Pay scale type", "Pay Scale Area", "Pay Scale Group", "Pay scale level", "Currency"]
    book(os.path.join(SRC, "IT8_Basic_Pay.XLSX"), [("Sheet1", [pay_h,
        ["90000001", D(2022, 12, 31), D(2015, 2, 1), D(2015, 2, 1), "HR", "01", "01", "02", "OPERATOR", "02", "IDR"],
        ["90000001", OPEN, D(2023, 1, 1), D(2023, 1, 1), "HR", "01", "01", "02", "STAFF", "5", "IDR"],
        ["90000002", OPEN, D(2022, 6, 1), D(2022, 6, 1), "HR", "01", "01", "01", "DEPMGR", "08", "IDR"],
        ["90000003", OPEN, D(2024, 3, 1), D(2024, 3, 1), "HR", "01", "01", "02", "OPERATOR", "3A", "IDR"],
        ["90000004", OPEN, D(2024, 7, 1), D(2024, 7, 1), "HR", "01", "01", "02", "OPERATOR", "01", "IDR"]])])
    com_h = ["Personnel number", "End Date", "Start Date", "Infotype record no.", "Changed on", "Changed by",
             "Communication type", "System ID", "Long ID/Number"]
    book(os.path.join(SRC, "IT105_Communication.XLSX"), [("Sheet1", [com_h,
        ["90000001", OPEN, D(2020, 1, 1), "000", D(2020, 1, 1), "HR", "0010", "", "budi.s@gmail.com"],
        ["90000002", OPEN, D(2022, 6, 1), "000", D(2022, 6, 1), "HR", "0010", "", "siti@acme-chem.co.id"],
        ["90000003", OPEN, D(2024, 3, 1), "000", D(2024, 3, 1), "HR", "0010", "", "sukarno@yahoo"]])])


def tpl(path, sheet, ids, labels, examples=(), picklists=()):
    sheets = [(sheet, [ids, labels] + list(examples))] + list(picklists)
    book(path, sheets)


def templates():
    os.makedirs(TPL, exist_ok=True)
    # foundation (filled)
    fo = ["[OPERATOR]", "effectiveStartDate", "externalCode", "name.en_US", "name.defaultValue", "effectiveStatus"]
    fol = ["Supported operators", "Start Date", "Code", "US English", "Default Value", "Status"]
    tpl(os.path.join(TPL, "01._Company.xlsx"), "Legal Entity", fo + ["countryOfRegistration.code"], fol + ["Country"],
        [[None, D(1900, 1, 1), "70000001", "PT ACME CHEMICAL", "PT ACME CHEMICAL", "A", "IDN"]])
    tpl(os.path.join(TPL, "02._Directorate.xlsx"), "Business Unit", fo + ["cust_parentBusinessUnit.externalCode"],
        fol + ["Parent"], [[None, D(1900, 1, 1), "70000002", "DIR OF PLANT", "DIR OF PLANT", "A", None]])
    tpl(os.path.join(TPL, "03._Division.xlsx"), "Division", fo + ["parentDivision.externalCode"], fol + ["Parent"],
        [[None, D(1900, 1, 1), "70000005", "DIV OF PRODUCTION", "DIV OF PRODUCTION", "A", None]])
    tpl(os.path.join(TPL, "03a._Division_to_Directorate.xlsx"), "Div to Dir",
        ["[OPERATOR]", "externalCode", "effectiveStartDate", "cust_toBusinessUnit.externalCode"],
        ["Supported operators", "Code", "Start Date", "Division.Business Unit"],
        [[None, "70000005", D(1900, 1, 1), "70000002"]])
    tpl(os.path.join(TPL, "04._Department.xlsx"), "Department", fo + ["parentDepartment.externalCode"],
        fol + ["Parent"], [[None, D(1900, 1, 1), "70000010", "DEPT OF HR", "DEPT OF HR", "A", None],
                           [None, D(1900, 1, 1), "70000020", "DEPT OF VCM", "DEPT OF VCM", "A", None]])
    tpl(os.path.join(TPL, "04a._Department_to_Division.xlsx"), "Dept to Div",
        ["[OPERATOR]", "externalCode", "effectiveStartDate", "cust_toDivision.externalCode"],
        ["Supported operators", "Code", "Start Date", "Department.Division"],
        [[None, "70000010", D(1900, 1, 1), "70000005"], [None, "70000020", D(1900, 1, 1), "70000099"]])
    tpl(os.path.join(TPL, "17._Position.xlsx"), "Position",
        ["[OPERATOR]", "code", "parentPosition.code", "positionTitle", "effectiveStartDate", "jobCode.externalCode"],
        ["Supported operators", "Code", "Parent", "Title", "Start Date", "Job Code"],
        [[None, "70000100", None, "HR MANAGER", D(1900, 1, 1), "70000040"],
         [None, "70000101", "70000100", "OPERATOR", D(1900, 1, 1), "70000043"],
         [None, "70000102", "70000100", "STAFF", D(1900, 1, 1), "70000042"],
         [None, "70000103", "70000102", "OPERATOR", D(1900, 1, 1), "70000043"]])
    # employee templates (blank, with picklist sheets)
    tpl(os.path.join(TPL, "01._Basic_Info.xlsx"), "Basic Info",
        ["STATUS", "USERID", "USERID", "USERNAME", "FIRSTNAME", "LASTNAME", "MANAGER", "TIMEZONE", "EMAIL", "EMAIL"],
        ["STATUS", "USERID", "User ID", "Username", "First Name", "Last Name", "Manager", "Time Zone", "Business Email", "Personal Email"],
        [["active", "00000001", "00000001", "example.user", "EXAMPLE", "USER", "NO_MANAGER", "Asia/Jakarta", "", ""]])
    tpl(os.path.join(TPL, "04b._Job_Information_LATEST.xlsx"), "JobInfo",
        ["user-id", "start-date", "event-reason", "manager-id", "employee-class", "company", "division", "department",
         "position", "job-code", "custom-string11", "location", "time-type-profile-code"],
        ["User ID", "Event Date", "Event Reason", "Direct Manager", "Employee Group", "Company", "Division",
         "Department", "Position", "Job Code", "Rank", "Location", "Time Profile"],
        picklists=[("Event Reason Code", [["externalCode", "name", "event"], ["0102", "Org Need", "Hire"],
                                          ["0103", "Expansion", "Hire"], ["0301", "Org change", "Reassign"],
                                          ["0503", "Reward", "Rank Up"]]),
                   ("Employee Group", [["Code", "Name"], [1, "PWTT"], [2, "PWT"]]),
                   ("Personal Grade (same as Rank)", [["Code", "Name"], ["01", "01"], ["02", "02"], ["3A", "3A"],
                                                      ["05", "05"], ["08", "08"]]),
                   ("Location", [["CODE", "Name"], [1000, "ACME Jakarta"], [2000, "ACME Anyer"]]),
                   ("Time Profile", [["Code", "Name"], ["Permanent_0203", "Permanent_0203"], [2, "Permanent_0203"],
                                     ["3A", "Permanent_0204"], [5, "Permanent_0407"], [8, "Permanent_0713"]])])
    tpl(os.path.join(TPL, "04a._Job_Information_HIRE.xlsx"), "JobInfo",
        ["user-id", "start-date", "event-reason", "company", "position", "custom-string11"],
        ["User ID", "Event Date", "Event Reason", "Company", "Position", "Rank"],
        picklists=[("Event Reason Code", [["externalCode", "name"], ["0101", "Replacement"], ["0102", "Org Need"],
                                          ["0103", "Expansion"], ["1001", "Upload Migration"]])])
    tpl(os.path.join(TPL, "05._Personal_Information.xlsx"), "Personal",
        ["start-date", "first-name", "last-name", "personInfo.person-id-external", "title", "gender", "religion", "nationality"],
        ["Event Date", "First Name", "Last Name", "Person ID External", "Title", "Gender", "Religion", "Nationality"],
        [[D(1995, 5, 25), "Antony", "Example", "000001", "Mr", "Male", "Islamic", "IDN"]],
        picklists=[("Religion", [["Code", "Name"], [90, "Islamic"], [91, "Catholic"], [92, "Protestant"]]),
                   ("Title", [["Title"], ["Mr"], ["Mrs"], ["Ms"], ["Miss"]])])
    tpl(os.path.join(TPL, "08._Email_Information.xlsx"), "Email",
        ["email-address", "email-type", "isPrimary", "personInfo.person-id-external"],
        ["Email Address", "Email Type", "Is Primary", "Person ID External"],
        [["someone@example.com", "Business", "Yes", "000001"]],
        picklists=[("Email Type", [["Email Type"], ["Business"], ["Personal"]])])


def done_file():
    """A hand-filled 'Done' Job Info file with typical mistakes (location name instead of code, rank 5 not 05)."""
    tpl(os.path.join(TPL, "Done-04b._Job_Information_LATEST.xlsx"), "JobInfo",
        ["user-id", "start-date", "event-reason", "custom-string11", "location"],
        ["User ID", "Event Date", "Event Reason", "Rank", "Location"],
        [["90000001", D(2023, 1, 1), "0503", "5", "ANYER"], ["90000002", D(2022, 6, 1), "0102", "08", "1000"]])


if __name__ == "__main__":
    done_file()
    sources()
    templates()
    print("Synthetic SAP sources:", SRC)
    print("Synthetic SF templates:", TPL)
