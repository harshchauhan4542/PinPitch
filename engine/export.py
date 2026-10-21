"""Excel export (leads.xlsx) with clickable WhatsApp links and a Status dropdown."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from . import scoring
from .phone import whatsapp_link

TYPE_LABELS = {
    "none": "No website", "social": "Social page only", "broken": "Broken site",
    "weak": "Weak site", "ok": "Site is fine",
}

COLUMNS = [
    ("Business name", 30), ("Phone number", 17), ("Outreach message", 70), ("Website", 30),
    ("Issues found", 45), ("WhatsApp link", 18), ("Status", 12), ("Website status", 16),
    ("Priority", 10), ("Rating", 8), ("Reviews", 9), ("Category", 18), ("Address", 40), ("Google Maps", 16),
    ("Their reply", 40), ("Sent on", 16), ("Distance (km)", 12),
]


def export(leads, link_style="web"):
    """Return the workbook as bytes."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    ws.append([c for c, _ in COLUMNS])
    header_fill = PatternFill("solid", fgColor="1F2A5C")
    for i, (_, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        ws.column_dimensions[cell.column_letter].width = width

    for lead in leads:
        link = whatsapp_link(lead.get("phone_digits", ""), lead.get("message", ""), link_style) if lead.get("phone_digits") else ""
        ws.append([
            lead.get("name"), lead.get("phone"), lead.get("message"), lead.get("website"),
            "; ".join(lead.get("issues") or []), "Open chat" if link else "", lead.get("status", "new"),
            TYPE_LABELS.get(lead.get("site_type"), ""), scoring.label(lead.get("priority") or 0),
            lead.get("rating"), lead.get("reviews"), lead.get("category"), lead.get("address"),
            "Open map" if lead.get("maps_url") else "",
            lead.get("reply_text") or "", (lead.get("sent_at") or "").replace("T", " ")[:16], lead.get("distance_km"),
        ])
        row = ws.max_row
        for c in ws[row]:  # text from Google listings is untrusted: never let it run as a formula
            if c.data_type == "f":
                c.data_type = "s"
        if link:
            c = ws.cell(row=row, column=6)
            c.hyperlink = link
            c.font = Font(color="128C4A", underline="single")
        if lead.get("maps_url"):
            c = ws.cell(row=row, column=14)
            c.hyperlink = lead["maps_url"]
            c.font = Font(color="1F2A5C", underline="single")
        for col in (3, 5, 13, 15):
            ws.cell(row=row, column=col).alignment = Alignment(wrap_text=True, vertical="top")
        for col in (1, 2, 4, 6, 7, 8, 9, 10, 11, 12, 14):
            ws.cell(row=row, column=col).alignment = Alignment(vertical="top")

    dv = DataValidation(type="list", formula1='"new,sent,followed_up,replied,won,no,skipped"', allow_blank=True)
    ws.add_data_validation(dv)
    if ws.max_row > 1:
        dv.add(f"G2:G{ws.max_row}")
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
