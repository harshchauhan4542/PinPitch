"""Run the whole pipeline from the terminal and get an Excel file.

    python main.py "dentists" 20 --areas "Bhiwani, Haryana; Rohtak, Haryana"
    python main.py "restaurants in Indore" 5

Leads also appear in the dashboard (python run.py).
"""
import argparse
import sys

from engine import db, export, pipeline
from engine import settings as cfg


def main():
    parser = argparse.ArgumentParser(description="Find businesses, audit their websites and draft messages.")
    parser.add_argument("query", help='kind of business, e.g. "dentists" or "restaurants in Indore"')
    parser.add_argument("count", type=int, nargs="?", default=20, help="how many new businesses (default 20)")
    parser.add_argument("--areas", default="", help='areas separated by ; e.g. "Bhiwani, Haryana; Rohtak, Haryana"')
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not cfg.get_key("GOOGLE_PLACES_KEY"):
        sys.exit("Add GOOGLE_PLACES_KEY to the .env file first (or paste it in the dashboard's Settings).")

    db.init()
    areas = [a.strip() for a in args.areas.split(";") if a.strip()]
    search_id = db.create_search(args.query, areas, max(1, args.count))
    job = pipeline.Job(search_id, printer=lambda m: print("  " + m))
    try:
        pipeline.run_search(job)
    except KeyboardInterrupt:
        job.cancel.set()
        print("\n  Stopped. Leads saved so far are kept.")

    search = db.get_search(search_id)
    leads = db.list_leads(search_id=search_id)
    if not leads:
        print(f"\n  No new leads. {search.get('error') or ''}")
        return
    path = export.export(leads, link_style=cfg.load().get("link_style", "web"))
    by_type = {}
    for lead in leads:
        by_type[lead["site_type"]] = by_type.get(lead["site_type"], 0) + 1
    templates = sum(1 for l in leads if l.get("message_source") == "template")
    print(f"\n  {len(leads)} leads saved. By website: {by_type}")
    print(f"  Google calls used: {search['places_calls']}. Template messages (Gemini unavailable): {templates}")
    print(f"  Excel file: {path}\n  Open the dashboard with: python run.py\n")


if __name__ == "__main__":
    main()
