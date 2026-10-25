"""Excel export (leads.xlsx): one row per business with a clickable WhatsApp link and two
colour-coded dropdowns (Contacted, Interested) to fill in while working through the list."""
import re
from io import BytesIO

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

from .phone import whatsapp_link

TYPE_LABELS = {
    "none": "No website", "social": "Social page only", "broken": "Broken site",
    "weak": "Weak site", "ok": "Site is fine",
}

COLUMNS = [  # (header, width)
    ("Business name", 34), ("Phone number", 18), ("Outreach message", 60), ("WhatsApp link", 15),
    ("Website status", 17), ("Contacted", 16), ("Interested", 13),
]
CONTACTED = ("Call picked", "Not picked", "Not contacted")
INTERESTED = ("Yes", "No")

HEADER_FILL = "2E6B4F"  # dark green, as in the shared sheet
BAND_FILL = "F3F7F5"
LINK_COLOR = "1155CC"
CHOICE_COLORS = {  # value -> (fill, text)
    "Call picked": ("D4EDDA", "1E6B34"),
    "Not picked": ("FDE2CF", "9A4A12"),
    "Not contacted": ("E6E6E6", "4D4D4D"),
    "Yes": ("D4EDDA", "1E6B34"),
    "No": ("F8D7DA", "8E1F2B"),
}


def _sheet_title(title):
    title = re.sub(r"[\[\]:*?/\\]", " ", title or "").strip()[:31]
    return title or "Leads"


def _interested(lead):
    status = lead.get("status")
    return "Yes" if status == "won" else "No" if status == "no" else ""


def export(leads, link_style="web", title="Leads"):
    """Return the workbook as bytes."""
    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_title(title)
    ws.append([c for c, _ in COLUMNS])
    line = Side(style="thin", color="D9D9D9")
    for i, (_, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF", size=11)
        cell.fill = PatternFill("solid", fgColor=HEADER_FILL)
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[cell.column_letter].width = width
    ws.row_dimensions[1].height = 24

    for n, lead in enumerate(leads):
        link = whatsapp_link(lead.get("phone_digits", ""), lead.get("message", ""), link_style) if lead.get("phone_digits") else ""
        ws.append([
            lead.get("name"), lead.get("phone"), lead.get("message"), "Open chat" if link else "",
            TYPE_LABELS.get(lead.get("site_type"), ""), "", _interested(lead),
        ])
        row = ws.max_row
        band = PatternFill("solid", fgColor=BAND_FILL) if n % 2 else None
        for c in ws[row]:
            if c.data_type == "f":  # text from Google listings is untrusted: never let it run as a formula
                c.data_type = "s"
            c.alignment = Alignment(vertical="top", wrap_text=c.column == 3)
            c.border = Border(bottom=line)
            if band:
                c.fill = band
        if link:
            c = ws.cell(row=row, column=4)
            c.hyperlink = link
            c.font = Font(color=LINK_COLOR, underline="single")

    last = max(ws.max_row, 2)
    for col, choices in (("F", CONTACTED), ("G", INTERESTED)):
        dv = DataValidation(type="list", formula1='"' + ",".join(choices) + '"', allow_blank=True,
                            showErrorMessage=True, errorTitle="Pick from the list",
                            error="Choose one of: " + ", ".join(choices))
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{last}")
        for value in choices:
            fill, text = CHOICE_COLORS[value]
            ws.conditional_formatting.add(f"{col}2:{col}{last}", FormulaRule(
                formula=[f'{col}2="{value}"'], stopIfTrue=True,
                fill=PatternFill("solid", fgColor=fill, bgColor=fill), font=Font(color=text, bold=True)))

    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:G{ws.max_row}"

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
