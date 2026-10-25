import io

import openpyxl
import pytest

from engine import audit, export
from web.config import Config
from web.views.site import inr


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost:8080/", "http://169.254.169.254/latest/meta-data",
                                 "http://metadata.google.internal/computeMetadata/v1/", "http://10.0.0.5/",
                                 "http://[::1]/", "http://192.168.1.1/", "ftp://example.com/"])
def test_website_check_refuses_private_addresses(url):
    with pytest.raises(audit.UnsafeURL):
        audit._check_host(url)


def test_audit_reports_private_link_as_not_loading():
    r = audit.audit("http://169.254.169.254/")
    assert r["site_type"] == "broken" and "private address" in " ".join(r["tech_notes"])


def test_excel_export_neutralises_formulas():
    data = export.export([{"name": '=HYPERLINK("http://evil","x")', "phone": "+91 98765 43210", "phone_digits": "919876543210",
                           "message": "Hi", "issues": [], "status": "new", "priority": 60}])
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    assert ws["A2"].data_type == "s" and ws["B2"].value == "+91 98765 43210"


def test_internal_job_endpoint_needs_secret(client):
    assert client.c.post("/internal/searches/1/run").status_code == 404
    Config.TASKS_SECRET = "s3cret"
    try:
        assert client.c.post("/internal/searches/1/run", headers={"X-Task-Secret": "wrong"}).status_code == 404
        r = client.c.post("/internal/searches/999/run", headers={"X-Task-Secret": "s3cret"})
        assert r.status_code == 200 and r.json["outcome"] == "skipped"
    finally:
        Config.TASKS_SECRET = ""


def test_security_headers_and_cookie_flags(client):
    r = client.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    r = client.form("/signup", {"name": "A", "email": "a@example.com", "password": "correct-horse-9", "terms": "1"})
    cookie = r.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_admin_is_hidden_from_customers(client, make_client):
    client.signup("someone@example.com")
    r = client.get("/admin/")
    assert r.status_code == 403 and b"Admins only" in r.data and b"Monthly recurring" not in r.data
    admin = make_client()
    admin.signup("admin@example.com")
    admin.verify()
    r = admin.get("/admin/")
    assert r.status_code == 200 and b"Monthly recurring revenue" in r.data


@pytest.mark.parametrize("path", ["/", "/pricing", "/terms", "/privacy", "/refunds", "/acceptable-use", "/contact",
                                  "/login", "/signup", "/forgot", "/robots.txt", "/sitemap.xml", "/health"])
def test_public_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200, path


def test_app_requires_login_and_unknown_pages_404(client):
    r = client.get("/app")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert client.get("/api/leads").status_code == 401
    assert client.get("/no-such-page").status_code == 404


def test_pricing_page_shows_real_plan_numbers(client):
    html = client.get("/pricing").data.decode()
    for text in ("₹149", "₹1,490", "₹0", "120 new leads"):
        assert text in html


def test_inr_formatting():
    assert inr(699) == "₹699" and inr(44990) == "₹44,990" and inr(125000) == "₹1,25,000" and inr(0) == "₹0"


def test_account_deletion_removes_workspace_data(client, mock_google):
    from web import jobs
    from web.database import db
    from web.models import Lead, User, Workspace
    client.signup("a@example.com")
    client.verify()
    jobs.run(client.json("POST", "/api/searches", {"category": "gyms", "areas": "Bhiwani", "wanted": 3}).json["id"])
    assert db.query(Lead).count() == 3
    assert client.json("POST", "/api/account/delete", {"password": "wrong"}).status_code == 403
    assert client.json("POST", "/api/account/delete", {"password": "correct-horse-9"}).status_code == 200
    db.remove()
    assert db.query(User).count() == 0 and db.query(Workspace).count() == 0 and db.query(Lead).count() == 0


def test_excel_export_has_only_the_working_columns_and_dropdowns():
    leads = [
        {"name": "Vistara Interior", "phone": "+91 90015 72377", "phone_digits": "919001572377", "message": "Hi Vistara",
         "site_type": "none", "status": "new"},
        {"name": "Aryan Interior Design", "phone": "+91 92584 04677", "phone_digits": "919258404677", "message": "Hello",
         "site_type": "social", "status": "won"},
    ]
    ws = openpyxl.load_workbook(io.BytesIO(export.export(leads, title="Interior Designer Jaipur"))).active
    assert ws.title == "Interior Designer Jaipur"
    assert [c.value for c in ws[1]] == ["Business name", "Phone number", "Outreach message", "WhatsApp link",
                                        "Website status", "Contacted", "Interested"]
    assert ws["D2"].value == "Open chat" and ws["D2"].hyperlink.target.startswith("https://wa.me/919001572377")
    assert ws["E2"].value == "No website" and ws["E3"].value == "Social page only"
    assert ws["G3"].value == "Yes"  # a won lead is already marked interested
    lists = {str(dv.sqref): dv.formula1 for dv in ws.data_validations.dataValidation}
    assert lists == {"F2:F3": '"Call picked,Not picked,Not contacted"', "G2:G3": '"Yes,No"'}
    assert len(ws.conditional_formatting) == 2
