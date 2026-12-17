"""Example custom rules - copy this file and add your own client-specific cleaning.

Every .py file in this folder is loaded automatically on `run`.
Use them in the FieldMap 'rules' column like built-in rules, e.g.:   clean_text | company_from_nip
"""
from sfmig.models import is_blank
from sfmig.rules import rule


@rule("company_from_nip", help="Example: NIP starting with 01 -> MJS, 02 -> MJL")
def company_from_nip(value, ctx, field="NIP"):
    nip = str(ctx.source.get(field, ""))
    return {"01": "MJS", "02": "MJL"}.get(nip[:2], value)


@rule("terminated_to_status", help="Example: 'Resign', 'PHK', 'Pensiun' -> inactive, otherwise active")
def terminated_to_status(value, ctx):
    if is_blank(value):
        return "active"
    if str(value).strip().lower() in {"resign", "phk", "pensiun", "meninggal", "terminated", "keluar"}:
        return "inactive"
    return "active"
