"""Workspace-scoped data access. Every query filters by workspace_id: one customer can never
read or change another customer's rows through this class.

Also implements the Places `store` protocol (cache + call caps) used by engine/places.py.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from engine.drafter import relink
from engine.places import PlacesLimitError

from . import plans
from .config import Config
from .database import utcnow
from .models import DoNotContact, Lead, CachedQuery, LeadEvent, PlatformUsage, Search, Usage

TZ = ZoneInfo(Config.TIMEZONE)
STATUSES = ("new", "sent", "followed_up", "replied", "won", "no", "skipped")
LEAD_EDITABLE = {"message": 4000, "followup_message": 4000, "notes": 10000, "reply_text": 10000}
SORTS = {
    "priority": (Lead.priority.desc(), Lead.reviews.desc()),
    "newest": (Lead.id.desc(),),
    "name": (func.lower(Lead.name).asc(),),
    "reviews": (Lead.reviews.desc(),),
    "updated": (Lead.updated_at.desc(),),
}


def local_now():
    return datetime.now(TZ)


def month_key(dt=None):
    return (dt or local_now()).strftime("%Y-%m")


def day_key(dt=None):
    return (dt or local_now()).strftime("%Y-%m-%d")


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def _row(obj, json_dt=True):
    d = {c.key: getattr(obj, c.key) for c in obj.__table__.columns}
    if json_dt:
        for k, v in d.items():
            if isinstance(v, datetime):
                d[k] = iso(v)
    return d


def increment(session, model, keys, n=1):
    """Atomic counter upsert on Postgres and SQLite."""
    table = model.__table__
    ins = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = ins(table).values(**keys, count=n)
    stmt = stmt.on_conflict_do_update(index_elements=list(keys), set_={"count": table.c.count + n})
    session.execute(stmt)


def platform_usage(session, metric, period=None):
    row = session.get(PlatformUsage, (period or month_key(), metric))
    return row.count if row else 0


class WorkspaceRepo:
    def __init__(self, session, workspace):
        self.s = session
        self.ws = workspace
        self.wid = workspace.id
        self.plan = plans.for_workspace(workspace)

    def commit(self):
        self.s.commit()

    # ---------- usage and credits ----------

    def usage(self, metric, period=None):
        row = self.s.get(Usage, (self.wid, period or month_key(), metric))
        return row.count if row else 0

    def bump(self, metric, n=1, platform=False):
        for period in (month_key(), day_key()):
            increment(self.s, Usage, {"workspace_id": self.wid, "period": period, "metric": metric}, n)
            if platform:
                increment(self.s, PlatformUsage, {"period": period, "metric": metric}, n)
        self.s.commit()

    def leads_remaining(self):
        return max(0, self.plan.leads - self.usage("leads"))

    def rewrites_remaining(self):
        return max(0, self.plan.rewrites - self.usage("rewrites"))

    def usage_summary(self):
        return {
            "period": month_key(),
            "leads_used": self.usage("leads"), "leads_limit": self.plan.leads,
            "rewrites_used": self.usage("rewrites"), "rewrites_limit": self.plan.rewrites,
            "lookups_used": self.usage("places"), "lookups_limit": self.plan.places_calls_month,
            "searches_month": self.usage("searches"),
            "resets_on": _next_month_start().strftime("%-d %B" if _posix() else "%#d %B"),
        }

    # ---------- Places store protocol ----------

    def cache_get(self, key):
        row = self.s.get(CachedQuery, key)
        fresh = row and row.fetched_at >= utcnow() - timedelta(days=Config.PLACES_CACHE_DAYS)
        return row.data if fresh else None

    def cache_put(self, key, data):
        # Upsert: two customers can finish the same query at the same moment.
        ins = pg_insert if self.s.get_bind().dialect.name == "postgresql" else sqlite_insert
        stmt = ins(CachedQuery).values(key=key, data=dict(data), fetched_at=utcnow())
        self.s.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={
            "data": stmt.excluded.data, "fetched_at": stmt.excluded.fetched_at}))
        self.s.commit()

    def before_call(self):
        if platform_usage(self.s, "places") >= Config.PLATFORM_MONTHLY_PLACES_CAP:
            raise PlacesLimitError(
                "Business search is paused for everyone until the 1st because the platform's monthly "
                "Google allowance is used up. Your saved leads are unaffected.")
        if self.usage("places") >= self.plan.places_calls_month:
            raise PlacesLimitError(
                f"You've used this month's {self.plan.places_calls_month} Google lookups on the {self.plan.name} plan. "
                "Repeat searches still work from saved results. Upgrade for more.")

    def after_call(self):
        self.bump("places", platform=True)

    def on_ai_call(self):
        self.bump("gemini", platform=True)

    # ---------- leads ----------

    def _lead(self, lead_id):
        return self.s.scalar(select(Lead).where(Lead.workspace_id == self.wid, Lead.id == int(lead_id)))

    def get_lead(self, lead_id):
        lead = self._lead(lead_id)
        return _row(lead) if lead else None

    def lead_exists(self, place_id):
        return self.s.scalar(select(Lead.id).where(Lead.workspace_id == self.wid, Lead.place_id == place_id)) is not None

    def phone_known(self, digits):
        if not digits:
            return False
        return self.s.scalar(select(Lead.id).where(Lead.workspace_id == self.wid, Lead.phone_digits == digits).limit(1)) is not None

    def insert_lead(self, data):
        """Save a new lead and use one lead credit, in one transaction. Returns the id, or None if it already exists."""
        cols = {c.key for c in Lead.__table__.columns} - {"id", "workspace_id"}
        lead = Lead(workspace_id=self.wid, **{k: v for k, v in data.items() if k in cols})
        try:
            with self.s.begin_nested():
                self.s.add(lead)
                self.s.flush()
        except IntegrityError:
            return None
        for period in (month_key(), day_key()):
            increment(self.s, Usage, {"workspace_id": self.wid, "period": period, "metric": "leads"}, 1)
        self.s.commit()
        return lead.id

    def update_lead(self, lead_id, **fields):
        lead = self._lead(lead_id)
        if not lead:
            return None
        for k, v in fields.items():
            setattr(lead, k, v)
        lead.updated_at = utcnow()
        self.s.commit()
        return _row(lead)

    def delete_lead(self, lead_id):
        self.s.execute(delete(Lead).where(Lead.workspace_id == self.wid, Lead.id == int(lead_id)))
        self.s.commit()

    def list_leads(self, status=None, site_type=None, q=None, search_id=None, sort="priority", limit=2000):
        stmt = select(Lead).where(Lead.workspace_id == self.wid)
        if status:
            stmt = stmt.where(Lead.status.in_([x for x in status.split(",") if x in STATUSES]))
        if site_type:
            stmt = stmt.where(Lead.site_type.in_(site_type.split(",")[:10]))
        if search_id:
            stmt = stmt.where(Lead.search_id == int(search_id))
        if q:
            like = f"%{q[:100]}%"
            stmt = stmt.where(or_(Lead.name.ilike(like), Lead.address.ilike(like), Lead.category.ilike(like),
                                  Lead.phone.ilike(like), Lead.reply_text.ilike(like), Lead.notes.ilike(like)))
        stmt = stmt.order_by(*SORTS.get(sort, SORTS["priority"])).limit(min(int(limit), 5000))
        return [_row(r) for r in self.s.scalars(stmt)]

    def counts(self):
        by_status = dict(self.s.execute(
            select(Lead.status, func.count()).where(Lead.workspace_id == self.wid).group_by(Lead.status)).all())
        by_type = {(k or "unknown"): n for k, n in self.s.execute(
            select(Lead.site_type, func.count()).where(Lead.workspace_id == self.wid).group_by(Lead.site_type)).all()}
        return {"total": sum(by_status.values()), "status": by_status, "type": by_type}

    def queue(self, limit=200):
        """Leads that are ready to message for the first time, best first."""
        stmt = (select(Lead).where(Lead.workspace_id == self.wid, Lead.status == "new", Lead.message != "",
                                   Lead.phone_digits != "")
                .order_by(func.coalesce(Lead.likely_mobile, 1).desc(), Lead.priority.desc(), Lead.reviews.desc())
                .limit(limit))
        return [_row(r) for r in self.s.scalars(stmt)]

    def relink_unsent(self, old_link, new_link):
        """Put the new portfolio link into every drafted message that hasn't been sent yet."""
        leads = self.s.scalars(select(Lead).where(Lead.workspace_id == self.wid, Lead.status == "new",
                                                  Lead.message != "")).all()
        for lead in leads:
            lead.message = relink(lead.message, old_link, new_link)
        self.s.commit()
        return len(leads)

    def followups_due(self, after_days):
        cutoff = utcnow() - timedelta(days=after_days)
        stmt = (select(Lead).where(Lead.workspace_id == self.wid, Lead.status == "sent", Lead.sent_at.is_not(None),
                                   Lead.sent_at <= cutoff).order_by(Lead.sent_at.asc()).limit(200))
        return [_row(r) for r in self.s.scalars(stmt)]

    # ---------- events ----------

    def add_event(self, lead_id, kind):
        self.s.add(LeadEvent(workspace_id=self.wid, lead_id=int(lead_id), kind=kind))
        self.s.commit()

    def remove_last_event(self, lead_id, kind):
        last = self.s.scalar(select(LeadEvent.id).where(
            LeadEvent.workspace_id == self.wid, LeadEvent.lead_id == int(lead_id), LeadEvent.kind == kind
        ).order_by(LeadEvent.id.desc()).limit(1))
        if last:
            self.s.execute(delete(LeadEvent).where(LeadEvent.id == last))
            self.s.commit()

    def sent_today(self):
        start = local_now().replace(hour=0, minute=0, second=0, microsecond=0)
        return self.s.scalar(select(func.count()).select_from(LeadEvent).where(
            LeadEvent.workspace_id == self.wid, LeadEvent.kind.in_(("sent", "followed_up")), LeadEvent.at >= start))

    def sent_by_day(self, days=14):
        start = (local_now() - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
        rows = self.s.execute(select(LeadEvent.kind, LeadEvent.at).where(
            LeadEvent.workspace_id == self.wid, LeadEvent.at >= start)).all()
        out = {}
        for kind, at in rows:
            d = at.astimezone(TZ).strftime("%Y-%m-%d")
            out.setdefault(d, {}).setdefault(kind, 0)
            out[d][kind] += 1
        return out

    # ---------- do-not-contact ----------

    def add_dnc(self, digits, name=""):
        if digits and not self.is_dnc(digits):
            self.s.add(DoNotContact(workspace_id=self.wid, phone_digits=digits, name=name or ""))
            self.s.commit()

    def remove_dnc(self, digits):
        if digits:
            self.s.execute(delete(DoNotContact).where(DoNotContact.workspace_id == self.wid,
                                                      DoNotContact.phone_digits == digits))
            self.s.commit()

    def is_dnc(self, digits):
        return bool(digits) and self.s.get(DoNotContact, (self.wid, digits)) is not None

    # ---------- searches ----------

    def _search(self, search_id):
        return self.s.scalar(select(Search).where(Search.workspace_id == self.wid, Search.id == int(search_id)))

    def create_search(self, category, areas, wanted, user_id=None, center=None, radius_km=None, pincode="", place_label=""):
        lat, lng = center if center else (None, None)
        search = Search(workspace_id=self.wid, created_by=user_id, category=category, areas=list(areas), wanted=wanted,
                        status="queued", center_lat=lat, center_lng=lng, radius_km=radius_km, pincode=pincode or "",
                        place_label=place_label or "", log=[])
        self.s.add(search)
        for period in (month_key(), day_key()):
            increment(self.s, Usage, {"workspace_id": self.wid, "period": period, "metric": "searches"}, 1)
        self.s.commit()
        return search.id

    def get_search(self, search_id, public=False):
        search = self._search(search_id)
        if not search:
            return None
        d = _row(search)
        if public:
            for k in ("pending", "attempts", "heartbeat_at", "created_by", "workspace_id"):
                d.pop(k, None)
        return d

    def update_search(self, search_id, **fields):
        fields["heartbeat_at"] = utcnow()
        self.s.execute(update(Search).where(Search.workspace_id == self.wid, Search.id == int(search_id)).values(**fields))
        self.s.commit()

    def request_cancel(self, search_id=None):
        stmt = update(Search).where(Search.workspace_id == self.wid, Search.status.in_(("queued", "running")))
        if search_id:
            stmt = stmt.where(Search.id == int(search_id))
        n = self.s.execute(stmt.values(cancel_requested=True)).rowcount
        self.s.commit()
        return n

    def cancel_requested(self, search_id):
        return bool(self.s.scalar(select(Search.cancel_requested).where(
            Search.workspace_id == self.wid, Search.id == int(search_id))))

    def active_searches(self):
        return [_row(r) for r in self.s.scalars(select(Search).where(
            Search.workspace_id == self.wid, Search.status.in_(("queued", "running"))).order_by(Search.id.desc()))]

    def list_searches(self, limit=30):
        rows = self.s.scalars(select(Search).where(Search.workspace_id == self.wid).order_by(Search.id.desc()).limit(limit))
        out = []
        for r in rows:
            d = _row(r)
            for k in ("pending", "attempts", "heartbeat_at", "created_by", "workspace_id"):
                d.pop(k, None)
            out.append(d)
        return out

    def delete_search(self, search_id, with_leads=False):
        sid = int(search_id)
        if not self._search(sid):
            return False
        if with_leads:
            self.s.execute(delete(Lead).where(Lead.workspace_id == self.wid, Lead.search_id == sid))
        else:
            self.s.execute(update(Lead).where(Lead.workspace_id == self.wid, Lead.search_id == sid).values(search_id=None))
        self.s.execute(delete(Search).where(Search.workspace_id == self.wid, Search.id == sid))
        self.s.commit()
        return True

    def search_stats(self):
        contacted = case((Lead.status.in_(("sent", "followed_up", "replied", "won", "no")), 1), else_=0)
        replied = case((Lead.status.in_(("replied", "won")), 1), else_=0)
        won = case((Lead.status == "won", 1), else_=0)
        declined = case((Lead.status == "no", 1), else_=0)
        no_site = case((Lead.site_type.in_(("none", "social", "broken")), 1), else_=0)
        rows = self.s.execute(
            select(Lead.search_id, func.count().label("total"), func.sum(contacted).label("contacted"),
                   func.sum(replied).label("replied"), func.sum(won).label("won"),
                   func.sum(declined).label("declined"), func.sum(no_site).label("no_site"))
            .where(Lead.workspace_id == self.wid, Lead.search_id.is_not(None)).group_by(Lead.search_id)
        ).mappings().all()
        return {r["search_id"]: dict(r) for r in rows}

    def totals(self):
        """Pipeline numbers for the overview page."""
        c = self.counts()["status"]
        contacted = sum(c.get(k, 0) for k in ("sent", "followed_up", "replied", "won", "no"))
        replied = c.get("replied", 0) + c.get("won", 0)
        return {"leads": sum(c.values()), "ready": c.get("new", 0), "contacted": contacted, "replied": replied,
                "won": c.get("won", 0), "reply_rate": round(100 * replied / contacted) if contacted else 0}


def _next_month_start():
    now = local_now()
    return (now.replace(day=1) + timedelta(days=32)).replace(day=1)


def _posix():
    import os
    return os.name != "nt"
