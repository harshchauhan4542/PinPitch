"""Admin commands.

    python manage.py migrate                         create or upgrade database tables
    python manage.py worker                          run background searches (JOB_MODE=worker)
    python manage.py recover                         restart searches interrupted by a restart
    python manage.py search you@example.com "dentists" 3 --areas "Bhiwani, Haryana"
                                                     run one search for a user's workspace and save an Excel file
    python manage.py set-plan you@example.com solo   give a workspace a plan without billing
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def migrate():
    from alembic import command
    from alembic.config import Config as AlembicConfig

    cfg = AlembicConfig(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(cfg, "head")
    print("Database is up to date.")


def _workspace_for(email):
    from sqlalchemy import func, select

    from web.database import db
    from web.models import User, Workspace

    user = db.scalar(select(User).where(func.lower(User.email) == email.lower()))
    if not user:
        sys.exit(f"No user with email {email}. Sign up in the app first.")
    ws = db.get(Workspace, user.current_workspace_id) if user.current_workspace_id else None
    if not ws:
        sys.exit("That user has no workspace.")
    return user, ws


def search(email, query, count, areas):
    from engine import export, pipeline
    from web import jobs
    from web import workspace as wsmod
    from web.config import Config
    from web.database import db
    from web.repo import WorkspaceRepo

    if not Config.GOOGLE_PLACES_KEY:
        sys.exit("Set GOOGLE_PLACES_KEY in .env first.")
    user, ws = _workspace_for(email)
    repo = WorkspaceRepo(db, ws)
    wanted = min(count, repo.plan.max_per_search, repo.leads_remaining())
    if wanted <= 0:
        sys.exit(f"{ws.name} has no new leads left this month on the {repo.plan.name} plan.")
    sid = repo.create_search(query, [a.strip() for a in areas.split(";") if a.strip()], wanted, user.id)
    print(f"  Search {sid}: {query} ({wanted} wanted)")
    Config.JOB_MODE = "thread"  # run to completion in this process, no time budget
    jobs.run(sid)
    db.expire_all()
    s = repo.get_search(sid)
    for line in s["log"][-12:]:
        print("  " + line["msg"])
    leads = repo.list_leads(search_id=sid)
    if leads:
        out = ROOT.parent / "exports" / f"search-{sid}.xlsx"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(export.export(leads, wsmod.load(ws).get("link_style", "web")))
        print(f"\n  {len(leads)} leads saved. Google calls used: {s['places_calls']}. Excel file: {out}")
    else:
        print(f"\n  No new leads. {s.get('error') or ''}")


def set_plan(email, plan):
    from web import plans
    from web.database import db

    if plan not in plans.PLANS:
        sys.exit(f"Plan must be one of: {', '.join(plans.ORDER)}")
    _, ws = _workspace_for(email)
    ws.plan, ws.comped = plan, plan != "free"
    db.commit()
    print(f"{ws.name} is now on {plans.get(plan).name}.")


def main():
    p = argparse.ArgumentParser(description="Pinpitch admin commands")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("worker")
    sub.add_parser("recover")
    s = sub.add_parser("search")
    s.add_argument("email")
    s.add_argument("query")
    s.add_argument("count", type=int, nargs="?", default=3)
    s.add_argument("--areas", default="")
    sp = sub.add_parser("set-plan")
    sp.add_argument("email")
    sp.add_argument("plan")
    args = p.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from web import setup_logging
    from web.config import Config
    Config.validate()
    setup_logging()

    if args.cmd == "migrate":
        migrate()
    elif args.cmd == "worker":
        from web import jobs
        jobs.worker_loop()
    elif args.cmd == "recover":
        from web import jobs
        print(f"Restarted {jobs.recover_stale()} searches.")
    elif args.cmd == "search":
        search(args.email, args.query, args.count, args.areas)
    elif args.cmd == "set-plan":
        set_plan(args.email, args.plan)


if __name__ == "__main__":
    main()
