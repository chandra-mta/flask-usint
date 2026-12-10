"""
**tutorial/seed.py**: Build the tutorial database.

Creates ``tutorial/data/tutorial_usint.db`` (and an empty session database) containing:

- **users**: the fictional demo users in tutorial/common.py.
- **parameters**: copied from a source Usint database, as revisions reference them.
- **revisions**: the most recent revisions from the source database, with their signoffs, original values,
  and requests. Every user reference is reassigned to a demo user, revision numbers are renumbered per obsid,
  and times are shifted so the newest revision is a couple of hours old. Open revisions then appear on the
  Target Parameter Status page with realistic content.
- **schedules**: a TOO POC duty schedule starting two weeks ago, with the first few periods assigned to demo users.

The source database is only read.

Usage, from the application root::

    python -m tutorial.seed [--source-db instance/test_usint.db] [--revisions 40] [--force]
"""
import argparse
import sqlite3
import sys
from datetime import datetime, timedelta

from tutorial.common import APP_DB, SESSIONS_DB, APP_ROOT, DEMO_USERS, make_app

#: Which demo user stands in for each kind of user reference in the copied revisions.
_ROLE_TO_DEMO = {
    "revision": "demo_usint",
    "general": "demo_arcops",
    "acis": "demo_acis",
    "acis_si": "demo_acis",
    "hrc_si": "demo_hrc",
    "usint": "demo_usint",
}
_SIGNOFF_COLUMNS = ("general", "acis", "acis_si", "hrc_si", "usint")
#: Newest copied revision is placed this long before the seed time.
_NEWEST_AGE = timedelta(hours=2)
#: Gaps between copied revisions longer than this are compressed, so a burst of old revisions still looks recent.
_MAX_GAP = timedelta(hours=6)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source-db", default=str(APP_ROOT / "instance" / "test_usint.db"),
                        help="Usint database to copy parameters and recent revisions from (read only).")
    parser.add_argument("--revisions", type=int, default=40,
                        help="Number of most recent source revisions to copy (default 40).")
    parser.add_argument("--force", action="store_true",
                        help="Replace an existing tutorial database without asking.")
    return parser.parse_args(argv)


def read_source(path, n_revisions):
    """
    Read the parameters and the most recent revisions (with signoffs, originals, requests) from the source database.
    """
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        parameters = [dict(r) for r in con.execute("SELECT * FROM parameters ORDER BY id")]
        revisions = [dict(r) for r in con.execute("SELECT * FROM revisions ORDER BY id DESC LIMIT ?", (n_revisions,))]
        revisions.reverse()
        rev_ids = [r["id"] for r in revisions]
        marks = ",".join("?" * len(rev_ids))
        signoffs = {r["revision_id"]: dict(r) for r in con.execute(f"SELECT * FROM signoffs WHERE revision_id IN ({marks})", rev_ids)}
        originals, requests = {}, {}
        for table, store in (("originals", originals), ("requests", requests)):
            for r in con.execute(f"SELECT * FROM {table} WHERE revision_id IN ({marks})", rev_ids):
                store.setdefault(r["revision_id"], []).append(dict(r))
    finally:
        con.close()
    return parameters, revisions, signoffs, originals, requests


def build_time_shift(revisions, now):
    """
    Map each source revision time to a recent time, preserving order and compressing long gaps.
    """
    times = sorted({r["time"] for r in revisions})
    if not times:
        return {}
    compressed = [0]
    for prev, cur in zip(times, times[1:]):
        compressed.append(compressed[-1] + min(cur - prev, _MAX_GAP.total_seconds()))
    newest = int((now - _NEWEST_AGE).timestamp())
    offset = newest - compressed[-1]
    return {t: int(c + offset) for t, c in zip(times, compressed)}


def seed(args):
    from cus_app.extensions import db
    from cus_app import models
    from cli.schedule import _set_order_id

    parameters, revisions, signoffs, originals, requests = read_source(args.source_db, args.revisions)

    #: Start from empty databases.
    for path in (APP_DB, SESSIONS_DB):
        path.unlink(missing_ok=True)

    app = make_app()
    with app.app_context():
        #: Name the binds explicitly. The default "__all__" also visits the unconfigured None bind and raises UnboundExecutionError.
        db.create_all(bind_key=["app", "sessions"])
        #
        # --- Users
        #
        users = {}
        for u in DEMO_USERS:
            user = models.User(is_active=True, **u)
            db.session.add(user)
            users[u["username"]] = user
        db.session.flush()
        role_id = {role: users[name].id for role, name in _ROLE_TO_DEMO.items()}
        #
        # --- Parameters (keep source ids, which the copied originals and requests reference)
        #
        for p in parameters:
            db.session.add(models.Parameter(**p))
        db.session.flush()
        #
        # --- Revisions
        #
        now = datetime.now()
        shift = build_time_shift(revisions, now)
        next_rev_no = {}
        for src in revisions:
            obsid = src["obsid"]
            next_rev_no[obsid] = next_rev_no.get(obsid, 0) + 1
            rev = models.Revision(
                obsid=obsid,
                revision_number=next_rev_no[obsid],
                kind=src["kind"],
                sequence_number=src["sequence_number"],
                time=shift[src["time"]],
                notes=src["notes"],
                user_id=role_id["revision"],
            )
            db.session.add(rev)
            sign_src = signoffs.get(src["id"])
            if sign_src is not None:
                sign_kwargs = {}
                for col in _SIGNOFF_COLUMNS:
                    sign_kwargs[f"{col}_status"] = sign_src[f"{col}_status"]
                    signed = sign_src[f"{col}_signoff_id"] is not None
                    sign_kwargs[f"{col}_signoff_id"] = role_id[col] if signed else None
                    src_time = sign_src[f"{col}_time"]
                    if src_time is not None:
                        #: Keep the signoff delay relative to its revision, capped like the revision gaps.
                        delay = min(max(src_time - src["time"], 0), _MAX_GAP.total_seconds())
                        sign_kwargs[f"{col}_time"] = min(int(rev.time + delay), int(now.timestamp()))
                    else:
                        sign_kwargs[f"{col}_time"] = None
                db.session.add(models.Signoff(revision=rev, **sign_kwargs))
            for o in originals.get(src["id"], []):
                db.session.add(models.Original(revision=rev, parameter_id=o["parameter_id"], value=o["value"]))
            for r in requests.get(src["id"], []):
                db.session.add(models.Request(revision=rev, parameter_id=r["parameter_id"], value=r["value"]))
        #
        # --- TOO POC duty schedule: weekly periods (Monday through Sunday) from two weeks ago, eight months ahead.
        #
        today = datetime(now.year, now.month, now.day)
        start = today - timedelta(days=today.weekday() + 14)
        horizon = today + timedelta(days=240)
        rotation = [users["demo_too"], users["demo_usint"], users["demo_admin"]]
        i = 0
        while start < horizon:
            stop = start + timedelta(days=6)
            #: Assign the first several periods, leaving later ones open so the scheduler shows unassigned slots.
            user = rotation[i % len(rotation)] if i < 6 else None
            db.session.add(models.Schedule(
                start=start, stop=stop,
                user_id=user.id if user else None,
                assigner_id=users["demo_admin"].id if user else None,
            ))
            start = stop + timedelta(days=1)
            i += 1
        db.session.flush()
        _set_order_id()
        db.session.commit()

        n_open = sum(
            1 for s in db.session.execute(db.select(models.Signoff)).scalars()
            if any(getattr(s, f"{c}_status") == "Pending" for c in _SIGNOFF_COLUMNS)
        )
        print(f"Tutorial database written to {APP_DB}")
        print(f"  users: {len(users)}, parameters: {len(parameters)}, revisions: {len(revisions)} ({n_open} open), "
              f"schedule periods: {i}")


def main(argv=None):
    args = parse_args(argv)
    if APP_DB.exists() and not args.force:
        answer = input(f"{APP_DB} exists. Replace it? [y/N] ")
        if answer.strip().lower() != "y":
            print("Aborted.")
            return 1
    seed(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
