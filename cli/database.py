"""
Database CLI commands

:NOTE: The flask-usint application connects to two SQLAlchemy binds defined by SQLALCHEMY_BINDS: "app" (Usint revision database)
    and "sessions" (Flask-Session server-side session database). There is no default database, so use db.engines[<bind>]
    and db.metadatas[<bind>] rather than db.engine and db.Model.metadata, which are empty/unset.
    Commands which compare two Usint databases (e.g. production and test) cannot use a single app instance's connections.
    Instead, we manually create these connections and import database ORMs.
"""

import click
from sqlalchemy import create_engine, text, select, delete, or_
from flask import current_app
import os
from urllib.parse import urlparse
from .core import db, with_app_context, models, supple
import json
from datetime import datetime, timedelta, timezone

#: SQLAlchemy bind keys, matching SQLALCHEMY_BINDS in baseconfig.py and each installation's instance/config.py
_APP_BIND = "app"
_SESSIONS_BIND = "sessions"

def _grab_now():
    return datetime.now()

def _file_to_sqlite_uri(filepath: str) -> str:
    """
    Convert a given file path to a sqlite URI
    """
    if not os.path.exists(filepath):
        raise OSError(f"Filepath does not exist: {filepath}")
    
    _absolute = os.path.isabs(filepath)
    
    if _absolute:
        uri = f"sqlite:///{filepath}"
    else:
        uri = f"sqlite:///{os.path.join(os.getcwd(), filepath)}"
    
    return uri

def _sqlite_uri_to_fullpath(uri: str) -> str:
    """
    Parse a given sqlite URI into a file path
    """
    if uri.startswith("sqlite:////"):
        #: Four slashes. Absolute Path
        _absolute = True
    elif uri.startswith("sqlite:///"):
        #: Three slashes/ Relative Path
        _absolute = False
    else:
        #: Incorrect format
        raise OSError(f"SQLite URI invalid (must be absolute or relative) \n URI: {uri}")
    
    _raw_path = urlparse(uri).path.lstrip("/")
    
    if _absolute:
        _full_path = os.path.join("/", _raw_path)
    else:
        _full_path = os.path.join(os.getcwd(), _raw_path)
    return _full_path

@click.command("create-tables")
@with_app_context
def create_tables():
    """
    All database tables must exists before the server starts.
    Otherwise, the error log will pollute with failed table creation statements as every worker tries to create any missing tables

    If the database tables have been manipulated in some way, or the server-side session table dropped,
    then run this script which creates a single application context to generate the tables for this installation.
    Tables are created in every bind: the Usint tables in the "app" database and the server-side session table in the "sessions" database.
    """
    db.create_all()

@click.command("cleanup-sessions")
@with_app_context
def cleanup_sessions():
    """
    \b
    Delete expired server-side web sessions from the "sessions" bind database (sessions.db).
    Flask-Session has no automatic expiry for SQL storage. An expired session is only deleted when the same
    browser returns with its cookie, so abandoned sessions otherwise remain forever.
    Run by a daily cronjob (see cronjobs.md) instead of SESSION_CLEANUP_N_REQUESTS, which would add a DELETE and commit to random web requests.
    """
    #: Flask-Session's model for the server-side session table, bound to SESSION_SQLALCHEMY_BIND_KEY.
    session_model = current_app.session_interface.sql_session_model

    #: Flask-Session stores expiry as a naive UTC datetime (datetime.utcnow() + PERMANENT_SESSION_LIFETIME).
    #: A NULL expiry is also treated as expired by Flask-Session when the session is read.
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    result = db.session.execute(
        delete(session_model).where(or_(session_model.expiry <= now_utc, session_model.expiry.is_(None)))
    )
    db.session.commit()

    remaining = db.session.execute(select(db.func.count()).select_from(session_model)).scalar()
    click.secho(f"Deleted {result.rowcount} expired server-side sessions. {remaining} active sessions remain.", fg="green")

def _runpragcheck(engine):
    """Run pragma check."""
    with engine.connect() as conn:
        integrity = conn.execute(text("PRAGMA integrity_check")).scalar()
        foreign_key = conn.execute(text("PRAGMA foreign_key_check")).scalar()
        user_version = conn.execute(text("PRAGMA user_version")).scalar()
    if foreign_key is None:
        foreign_key = 'ok'
    return {
        'uri': engine.url,
        'integrity': integrity,
        'foreign_key': foreign_key,
        'user_version': user_version
    }

@with_app_context
def _pragcheck_default_config(bind):
    """
    Pull the configured uri for the given bind key ("app" or "sessions").
    There is no default engine (db.engine) since the application only defines SQLALCHEMY_BINDS.
    """
    uri = db.engines[bind].url
    engine = create_engine(uri, echo=False)
    try:
        return _runpragcheck(engine)
    finally:
        engine.dispose()

def _pragcheck_uri(uri):
    """Format argument uri"""
    if not uri.startswith("sqlite:///"):
        uri = _file_to_sqlite_uri(uri)
    engine = create_engine(uri, echo=False)
    return _runpragcheck(engine)

def _echo_pragcheck(pragcheck):
    """
    Click echo the pragma check
    """
    click.secho(f"Database URI: {pragcheck['uri']}", fg="cyan")
    click.secho(f"Integrity Check: {pragcheck['integrity']}", fg="cyan")
    click.secho(f"Foreign Key Check: {pragcheck['foreign_key']}", fg="cyan")
    click.secho(f"User Version: {pragcheck['user_version']}", fg="cyan")

@click.command("pragma-check")
@click.option("--uri", default=None, help="SQLite URI (or filepath) to database for check. Overrides --bind.")
@click.option(
    "--bind",
    type=click.Choice([_APP_BIND, _SESSIONS_BIND]),
    default=_APP_BIND,
    show_default=True,
    help="Configured SQLAlchemy bind of this installation to check when --uri is not given."
)
def pragma_check(uri, bind):
    """
    \b
    Runs SQL pragma statements to check database validity.
    - integrity_check: checks for low-level database file corruption.
    - foreign_key_check: checks for logic. missing parent keys, broken references.
    - user_version: checks usint database version. Defined by admin.
    \b
    Without --uri, checks this installation's configured database for the --bind key
    ("app" Usint revision database by default, or "sessions" server-side session database).
    """

    if uri is None:
        pragcheck = _pragcheck_default_config(bind)
    else:
        pragcheck = _pragcheck_uri(uri)

    _echo_pragcheck(pragcheck)

def _integrity_bool(pragcheck):
    """
    Return True if integrity and foreign_key checks are 'ok', else False
    """
    return pragcheck.get('integrity') == 'ok' and pragcheck.get('foreign_key') == 'ok'

def _can_sync(prod_pragcheck, test_pragcheck):
    reason = None
    can_sync = False

    if prod_pragcheck.get('uri') == test_pragcheck.get('uri'):
        reason = "Production and test database URIs are the same."
    elif not _integrity_bool(prod_pragcheck):
        reason = "Production database integrity check failed."
    elif not _integrity_bool(test_pragcheck):
        reason = "Test database integrity check failed."
    elif prod_pragcheck.get('user_version') != test_pragcheck.get('user_version'):
        reason = "Production and test database user versions do not match."
    else:
        can_sync = True
    return can_sync, reason

@click.command("sync-test-database")
@click.option("--prod-uri", default="sqlite:///instance/usint.db", help="Production database URI")
@click.option("--test-uri", default="sqlite:///instance/test_usint.db", help="Test database URI")
@click.option("-f", "--force", is_flag=True, help="Force sync without confirmation prompt")
def sync_test_database(prod_uri, test_uri, force):
    """
    \b
    Clear the test database tables to sync with the production database tables.
    This is a destructive operation and will overwrite the test database.
    Note that the tables are not dropped, but all entries are deleted and replaced with the production database entries.
    This preserves schema.
    """
    _test_filename = os.path.basename(test_uri)
    _prod_filename = os.path.basename(prod_uri)
    if not "test" in _test_filename:
        click.secho(f"Warning: Test database does not contain 'test' substring: {test_uri}", fg="yellow")
    if "test" in _prod_filename:
        click.secho(f"Warning: Production database contains 'test' substring: {prod_uri}", fg="yellow")

    test_engine = create_engine(test_uri)
    prod_engine = create_engine(prod_uri)

    prod_pragcheck = _runpragcheck(prod_engine)
    test_pragcheck = _runpragcheck(test_engine)

    can_sync, reason = _can_sync(prod_pragcheck, test_pragcheck)

    if not can_sync:
        click.secho(f"Cannot sync databases: {reason}", fg="red")
        _echo_pragcheck(prod_pragcheck)
        _echo_pragcheck(test_pragcheck)
        prod_engine.dispose()
        test_engine.dispose()
        return

    #: Pragma check has been passed. Proceed with sync.
    prod_engine.dispose()
    #: Only the Usint "app" bind tables are synced. The models declare __bind_key__ = "app", so they are registered in
    #: db.metadatas["app"], not db.Model.metadata (the empty default bind). The "sessions" bind table is never synced.
    tables = db.metadatas[_APP_BIND].sorted_tables #: Auto sorted by foreign key dependence
    if not tables:
        test_engine.dispose()
        raise click.ClickException(f"No tables registered for the '{_APP_BIND}' bind. Check the __bind_key__ of the models in cus_app/models.py.")

    if not force and not click.confirm("Are you sure you want to sync the test database with the production database? This will overwrite the test database."):
        return

    with test_engine.begin() as conn:
        #: Turn off the foreign_key constraint for the duration of the sync. This is necessary because we are deleting and inserting data, which may violate foreign key constraints temporarily.
        conn.execute(text("PRAGMA foreign_keys=OFF"))

        #: Attach the production database to the test database connection
        conn.execute(text(f"ATTACH DATABASE '{_sqlite_uri_to_fullpath(prod_uri)}' AS prod"))

        #: Iterate over the tables in reverse order to drop them (to respect foreign key constraints)
        #: Since we've set PRAGMA foreign_keys=OFF, this will transact regardless, but keep reverse order for safety.
        for table in reversed(tables):
            table_name = table.name
            click.secho(f"Syncing table: {table_name}", fg="yellow")
            conn.execute(text(f"DELETE FROM main.{table_name}"))
            #: Name the columns explicitly (from the model) so SQLite matches them by name, not by position.
            #: A column added with ALTER TABLE ADD COLUMN is always appended last, while create_all() uses the model declaration order,
            #: so two databases with the same columns can store them in different orders. SELECT * would silently swap values between them.
            #: A column missing from either database raises "no such column" here, rolling back the whole sync.
            columns = ", ".join(f'"{column.name}"' for column in table.columns)
            conn.execute(text(f"INSERT INTO main.{table_name} ({columns}) SELECT {columns} FROM prod.{table_name}"))

        #: Run pragma check again to ensure integrity
        conn.execute(text("PRAGMA foreign_keys=ON"))
    
    final_pragcheck = _runpragcheck(test_engine)
    if not _integrity_bool(final_pragcheck):
        _echo_pragcheck(final_pragcheck)
        raise click.ClickException("Test database integrity check failed after sync was completed. Please check the test database for issues.")
    else:
        click.secho("Test database synced successfully with production database.", fg="green")

def _format_approval_info(final_approvals):
    """
    Format SQLAlchemy ORM into JSON dict in old approval list format.
    Must be called in app context wrapper function.
    """
    formatted_approvals = {}
    for obsid,rev in final_approvals.items():
        formatted_approvals[obsid] = {
            'revision': rev.to_dict(),
            'user': rev.user.to_dict()
        }
    _json = supple.helper_functions.coerce_to_json(formatted_approvals)
    return _json

def _format_revision_history(fetched_revisions):
    """
    Format SQLAlchemy ORM into JSON dict in old revision history list format.
    Must be called in app context wrapper function.
    """
    formatted_revisions = []
    for rev, sign in fetched_revisions:
        formatted_revisions.append({
            'revision': rev.to_dict(),
            'signoff': sign.to_dict()
        })
    _json = supple.helper_functions.coerce_to_json(formatted_revisions)
    return _json

@click.command("fetch-approved-obsid")
@click.option("--start", default = None, help="Specify start time for fetching all approved obsids.")
@click.option("--begin", type=int, default = None, help="Begin <X> number of days ago and fetch all approved obsids before the specified time.")
@click.option("--json-format/--no-json-format", default=False, help="Format user results as JSON file to stdout.")
@with_app_context
def fetch_approved_obsids(start, begin, json_format):
    """
    Fetch recently approved obsids.
    """

    if start is None and begin is None:
        start_epoch = int((_grab_now() - timedelta(days=500)).timestamp())
    elif start is not None:
        start_epoch = int(supple.database_interface.to_epoch(start))
    elif begin is not None:
        start_epoch = int((_grab_now() - timedelta(days=begin)).timestamp())

    query = select(models.Revision).where(models.Revision.kind=='asis').where(models.Revision.time >= start_epoch).order_by(models.Revision.time.asc())
    fetched_approvals = db.session.execute(query).scalars().all()

    #: Since an approval can be later reversed, we need to check the obsids for removal requests
    #: additionally, an obsid can be approved multiple times, but we only want to record the most recent approval.
    final_approvals = {}
    for rev in fetched_approvals:
        if supple.database_interface.is_approved(rev.obsid):
            final_approvals[rev.obsid] = rev

    if json_format:
        _json = _format_approval_info(final_approvals)
        click.echo(_json)
    else:
        for ent in final_approvals.values():
            click.secho(ent)


@click.command("fetch-revision-history")
@click.option("--obsid", type=int, help="Specify obsid to fetch revisions.")
@click.option("--start", default = None, help="Specify start time for fetching revisions.")
@click.option("--stop", default = None, help="Specify stop time for fetching revisions.")
@click.option("--json-format/--no-json-format", default=False, help="Format fetch results as JSON file to stdout.")
@with_app_context
def fetch_revision_history(obsid, start, stop, json_format):
    """
    Fetch revision history for a given obsid. If no obsid is specified, fetch all revisions within the specified time range.
    """
    time_mode = (start is not None and stop is not None)
    obsid_mode = (obsid is not None)
    if not(obsid_mode ^ time_mode):
        raise click.ClickException("Must specify either obsid or start and stop time range. Not both or neither.")

    query = select(models.Revision, models.Signoff).join(models.Signoff)

    if obsid_mode:
        query = query.where(models.Revision.obsid==obsid).order_by(models.Revision.time.asc())
        fetched_revisions = db.session.execute(query).all()
    else:
        try:
            start_epoch = int(start)
            stop_epoch = int(stop)
        except ValueError:
            #: Not convertible, try datetime string formatting conversion.
            start_epoch = supple.database_interface.to_epoch(start)
            stop_epoch = supple.database_interface.to_epoch(stop)
            if start_epoch is None:
                raise click.ClickException(f"Start format unparseable: Use {supple.database_interface.DATETIME_FORMATS}")
            if stop_epoch is None:
                raise click.ClickException(f"Stop format unparseable: Use {supple.database_interface.DATETIME_FORMATS}")
            start_epoch = int(start_epoch)
            stop_epoch = int(stop_epoch)

        query = query.where(models.Revision.time >= start_epoch).where(models.Revision.time <= stop_epoch).order_by(models.Revision.time.asc())
        fetched_revisions = db.session.execute(query).all()

    if len(fetched_revisions) == 0:
        click.secho("No revisions found for the specified criteria.", fg="yellow")
    
    if json_format:
        _json = _format_revision_history(fetched_revisions)
        click.echo(_json)
    else:
        for rev, sign in fetched_revisions:
            click.secho((rev, sign))