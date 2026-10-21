"""A signed-in user always gets their workspace, and database upgrades never delete data."""
import os
import subprocess
import sqlite3
import sys
from pathlib import Path

from web.database import db
from web.models import Membership, Workspace

ROOT = Path(__file__).resolve().parent.parent


def test_lost_membership_is_relinked_to_own_workspace(client):
    client.signup("a@example.com")
    ws = db.query(Workspace).one()
    db.query(Membership).delete()
    db.commit()
    me = client.json("GET", "/api/me")
    assert me.status_code == 200 and me.json["workspace"]["id"] == ws.id


def test_user_with_no_workspace_gets_a_new_one_not_someone_elses(client, make_client):
    client.signup("a@example.com")
    other = make_client()
    other.signup("b@example.com")
    b_ws = db.query(Workspace).filter(Workspace.name.like("Test%")).order_by(Workspace.id.desc()).first()
    # a@example.com loses everything
    a_ws = db.query(Workspace).order_by(Workspace.id).first()
    db.query(Membership).filter_by(workspace_id=a_ws.id).delete()
    db.delete(a_ws)
    db.commit()
    me = client.json("GET", "/api/me")
    assert me.status_code == 200 and me.json["workspace"]["id"] not in (a_ws.id, b_ws.id)


def test_sqlite_upgrade_keeps_memberships(tmp_path):
    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    env = dict(os.environ, DATABASE_URL=url, APP_ENV="development")
    run = lambda *args: subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env,
                                       capture_output=True, text=True, check=True)
    run("upgrade", "b7c2d1e4f901")  # the version before the users table changed
    con = sqlite3.connect(tmp_path / "m.db")
    con.execute("insert into users (id, email, name, password_hash, session_version, failed_logins, signup_ip) "
                "values (1, 'a@example.com', 'A', 'x', 1, 0, '')")
    con.execute("insert into workspaces (id, name, owner_id, plan, plan_interval, comped, settings, onboarded) "
                "values (1, 'W', 1, 'free', 'monthly', 0, '{}', 0)")
    con.execute("insert into memberships (id, workspace_id, user_id, role) values (1, 1, 1, 'owner')")
    con.commit()
    con.close()
    run("upgrade", "head")
    con = sqlite3.connect(tmp_path / "m.db")
    assert con.execute("select count(*) from memberships").fetchone()[0] == 1
    assert con.execute("select owner_id from workspaces").fetchone()[0] == 1
