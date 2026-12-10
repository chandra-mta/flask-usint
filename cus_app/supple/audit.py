"""
**cus_app/supple/audit.py**: Audit log of Usint database changes

Records every committed (or rolled back) unit of database work made through the SQLAlchemy ORM session (db.session)
on the audited binds (AUDIT_BIND_KEYS, default the "app" Usint database), as one JSON object per line in the `usint.audit` logger.
The logger handler is configured in setup_logging.py (instance/logs/<server>/audit/audit.jsonl).

This is separate from the operations.log, which records developer determined operational events.
The audit log records database changes automatically, without the developer adding logging calls.

A unit of work is one database transaction, from the first change until db.session.commit() (status "committed")
or a rollback (status "rolled_back"). A unit is only written if it contains changes to an audited bind.

    {
        "unit_id": "<uuid hex>",                      #: Unique to this unit of work
        "time": "2026-12-07T14:51:29-05:00",          #: Time of the commit or rollback
        "status": "committed" | "rolled_back",
        "source": {                                   #: What performed the work
            "type": "request",
            "request_id": "<uuid hex>",               #: Shared by every unit of work in the same web request
            "user": "<REMOTE_USER>",
            "method": "POST",
            "path": "/ocatdatapage/12345",
            "endpoint": "ocatdatapage.index"
        },                                            #: or {"type": "cli", "argv": [...]} outside of a web request
        "changes": [
            {"op": "INSERT", "model": "Revision", "table": "revisions", "pk": {"id": 10262}},
            {"op": "UPDATE", "model": "Signoff", "table": "signoffs", "pk": {"id": 10262}, "columns": ["acis_status", "acis_time"]},
            {"op": "DELETE", "model": "Schedule", "table": "schedules", "pk": {"id": 58}},
            {"op": "BULK_DELETE", "model": "Revision", "table": "revisions", "where": "revisions.id = :id_1", "where_params": {"id_1": 10262}}
        ]
    }

A change from a flush that failed (e.g. a constraint violation) is marked "failed_flush": true, and new instances in it have no primary key yet.

Only primary keys, changed column names, and bulk statement WHERE clause parameters are recorded, not column values.
Use the primary keys to fetch the current values from the database. Deleted rows can no longer be fetched.

:NOTE: With AUDIT_NORM_ORIGINALS_REQUESTED_ONLY (default True), a "norm" revision only records the Original INSERTs for the
    parameters it requests a change to. Its other Original INSERTs are summarized in one change, see _refine_changes().

:NOTE: Child rows removed by the database itself through ON DELETE CASCADE (e.g. deleting a Revision removes its Signoff, Requests,
    and Originals with passive_deletes=True) are not seen by the ORM, so only the parent DELETE is recorded.

:NOTE: Error context. Every unit of work is also kept for the current request in flask.g. When the application logs an error,
    AuditContextFilter attaches the request's units of work, plus any changes not yet committed, to the log record.
    The error.log and SMTP error email formatters in setup_logging.py append it to the error message,
    showing what database work the user was performing when the error occurred.

:NOTE: Every hook catches its own exceptions. An audit failure is reported to the application logger and never interrupts the user's transaction.

https://docs.sqlalchemy.org/en/20/orm/session_events.html
"""

import json
import logging
import sys
import uuid
from datetime import datetime

from flask import current_app, g, has_app_context, has_request_context, request
from sqlalchemy import event, inspect

from ..auth import get_remote_username
from ..extensions import db

AUDIT_LOGGER_NAME = "usint.audit"
audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)

#: Key in Session.info for the changes of the current transaction, flushed but not yet committed or rolled back.
_PENDING_KEY = "usint_audit_pending"
#: Key in Session.info for the changes of a flush in progress. Only left behind if the flush fails.
_FLUSHING_KEY = "usint_audit_flushing"
#: Keys in flask.g for the current request (or CLI app context).
_G_UNITS = "usint_audit_units"
_G_REQUEST_ID = "usint_audit_request_id"
#: Key in a change for the column values _refine_changes() needs. Never written to the log.
_REFINE_KEY = "_refine"
#: Columns recorded under _REFINE_KEY for INSERTs into these tables.
_REFINE_COLUMNS = {
    "revisions": ("kind",),
    "requests": ("revision_id", "parameter_id"),
    "originals": ("revision_id", "parameter_id"),
}


def init_audit(app):
    """
    Register the audit session event listeners and the error context logging filter.
    Called once per application in create_app(). Listeners are registered on the module level db.session,
    so they are only added once per process even if create_app() is called again.
    """
    if not app.config.get("AUDIT_LOG_ENABLED", True):
        return

    for event_name, listener in (
        ("before_flush", _before_flush),
        ("after_flush", _after_flush),
        ("do_orm_execute", _do_orm_execute),
        ("after_commit", _after_commit),
        ("after_rollback", _after_rollback),
    ):
        if not event.contains(db.session, event_name, listener):
            event.listen(db.session, event_name, listener)

    if not any(isinstance(log_filter, AuditContextFilter) for log_filter in app.logger.filters):
        app.logger.addFilter(AuditContextFilter())


#
# --- Describing changes
#

def _audited_bind_keys():
    if not has_app_context():
        return ()
    if not current_app.config.get("AUDIT_LOG_ENABLED", True):
        return ()
    return tuple(current_app.config.get("AUDIT_BIND_KEYS", ("app",)))

def _bind_key(mapper):
    """Flask-SQLAlchemy records each model's bind key in its table metadata."""
    return mapper.persist_selectable.metadata.info.get("bind_key")

def _primary_key(state):
    """
    Primary key of an ORM instance as {attribute: value}, read from the instance without emitting SQL.
    New instances only have their autoincrement primary key after the flush.
    """
    mapper = state.mapper
    identity = state.identity
    pk = {}
    for index, column in enumerate(mapper.primary_key):
        key = mapper.get_property_by_column(column).key
        value = state.dict.get(key)
        if value is None and identity is not None:
            value = identity[index]
        pk[key] = value
    return pk

def _describe_state(state, op):
    mapper = state.mapper
    table = mapper.persist_selectable.name
    change = {
        "op": op,
        "model": mapper.class_.__name__,
        "table": table,
        "pk": _primary_key(state),
    }
    if op == "INSERT" and table in _REFINE_COLUMNS:
        #: Columns used by _refine_changes(), read without emitting SQL. Removed before the unit is written.
        change[_REFINE_KEY] = {key: state.dict.get(key) for key in _REFINE_COLUMNS[table]}
    if op == "UPDATE":
        #: Attribute history does not emit SQL, and still holds the pre-flush changes inside after_flush.
        change["columns"] = sorted(
            attr.key for attr in mapper.column_attrs if state.attrs[attr.key].history.has_changes()
        )
    return change

def _describe_session_changes(session, bind_keys):
    """Describe the session's new, modified, and deleted instances on the audited binds."""
    changes = []
    for op, instances in (("INSERT", session.new), ("UPDATE", session.dirty), ("DELETE", session.deleted)):
        for instance in instances:
            state = inspect(instance)
            if _bind_key(state.mapper) not in bind_keys:
                continue
            #: session.dirty includes instances with attributes set to an unchanged value.
            if op == "UPDATE" and not session.is_modified(instance, include_collections=False):
                continue
            changes.append(_describe_state(state, op))
    return changes

def _refine_changes(changes):
    """
    Reduce a unit of work's changes to those worth recording, and remove the internal _REFINE_KEY columns.

    AUDIT_NORM_ORIGINALS_REQUESTED_ONLY (default True): A "norm" revision records the original value of every non-null
    parameter in the originals table, most of which the revision does not change. For a "norm" Revision inserted in this unit,
    only keep the Original INSERTs whose parameter_id matches a Request INSERT of the same revision. The rest are replaced by
    one summary change per revision, e.g.
        {"op": "INSERT", "model": "Original", "table": "originals", "revision_id": 10262, "omitted_unrequested": 57}
    The omitted originals can still be fetched by their revision_id.
    Changes from a failed flush are never omitted.
    """
    refine = has_app_context() and current_app.config.get("AUDIT_NORM_ORIGINALS_REQUESTED_ONLY", True)
    norm_revisions = set()
    requested = set()
    if refine:
        for change in changes:
            cols = change.get(_REFINE_KEY)
            if cols is None or change.get("failed_flush"):
                continue
            if change["table"] == "revisions" and cols.get("kind") == "norm":
                norm_revisions.add(change["pk"].get("id"))
            elif change["table"] == "requests":
                requested.add((cols.get("revision_id"), cols.get("parameter_id")))
        norm_revisions.discard(None)

    refined = []
    omitted = {}
    for change in changes:
        cols = change.get(_REFINE_KEY)
        if (
            cols is not None
            and change["table"] == "originals"
            and not change.get("failed_flush")
            and cols.get("revision_id") in norm_revisions
            and (cols.get("revision_id"), cols.get("parameter_id")) not in requested
        ):
            if cols["revision_id"] not in omitted:
                #: Summary placed where the revision's first omitted original was.
                omitted[cols["revision_id"]] = {
                    "op": "INSERT",
                    "model": change["model"],
                    "table": "originals",
                    "revision_id": cols["revision_id"],
                    "omitted_unrequested": 0,
                }
                refined.append(omitted[cols["revision_id"]])
            omitted[cols["revision_id"]]["omitted_unrequested"] += 1
            continue
        refined.append({key: value for key, value in change.items() if key != _REFINE_KEY})
    return refined

def _source():
    """Describe what is performing the database work: a web request, or the CLI / other app context."""
    if has_request_context():
        if _G_REQUEST_ID not in g:
            setattr(g, _G_REQUEST_ID, uuid.uuid4().hex)
        return {
            "type": "request",
            "request_id": g.get(_G_REQUEST_ID),
            "user": get_remote_username(request),
            "method": request.method,
            "path": request.path,
            "endpoint": request.endpoint,
        }
    return {"type": "cli", "argv": sys.argv[1:]}

def _report_failure(hook):
    """Report an audit failure to the application logger without interrupting the transaction."""
    if has_app_context():
        current_app.logger.warning(f"Usint audit {hook} hook failed. Database work continues unaudited.", exc_info=True)


#
# --- Session event listeners
#

def _before_flush(session, flush_context, instances):
    """
    Record the changes a flush is about to write. If the flush fails (e.g. a constraint violation), SQLAlchemy discards
    the pending instances before the error is logged, so this record is the only trace of the attempted changes.
    On a successful flush, _after_flush replaces it with the final description, including new primary keys.
    """
    try:
        bind_keys = _audited_bind_keys()
        if bind_keys:
            session.info[_FLUSHING_KEY] = _describe_session_changes(session, bind_keys)
    except Exception:
        _report_failure("before_flush")

def _after_flush(session, flush_context):
    """
    Record the changes of each flush. Inside after_flush the session's new/dirty/deleted collections and attribute history
    still show the pre-flush state, while new instances already have their autoincrement primary keys.
    """
    try:
        session.info.pop(_FLUSHING_KEY, None)
        bind_keys = _audited_bind_keys()
        if bind_keys:
            session.info.setdefault(_PENDING_KEY, []).extend(_describe_session_changes(session, bind_keys))
    except Exception:
        _report_failure("after_flush")

def _failed_flush_changes(session, pop=False):
    """Changes of a flush that started but never finished, marked with "failed_flush": True."""
    changes = session.info.pop(_FLUSHING_KEY, None) if pop else session.info.get(_FLUSHING_KEY)
    return [change | {"failed_flush": True} for change in (changes or [])]

def _do_orm_execute(orm_execute_state):
    """
    Record bulk INSERT/UPDATE/DELETE statements, such as db.session.execute(delete(Revision).where(...)).
    These are executed directly and never appear in a flush.
    """
    try:
        if not (orm_execute_state.is_delete or orm_execute_state.is_update or orm_execute_state.is_insert):
            return
        mapper = orm_execute_state.bind_mapper
        if mapper is None or _bind_key(mapper) not in _audited_bind_keys():
            return

        statement = orm_execute_state.statement
        if orm_execute_state.is_delete:
            op = "BULK_DELETE"
        elif orm_execute_state.is_update:
            op = "BULK_UPDATE"
        else:
            op = "BULK_INSERT"

        change = {"op": op, "model": mapper.class_.__name__, "table": mapper.persist_selectable.name}
        whereclause = getattr(statement, "whereclause", None)
        if whereclause is not None:
            #: Only the WHERE clause parameters (typically keys) are recorded, not the SET or INSERT values.
            compiled = whereclause.compile()
            change["where"] = str(compiled)
            change["where_params"] = compiled.params
        if op == "BULK_INSERT" and isinstance(orm_execute_state.parameters, list):
            change["rows"] = len(orm_execute_state.parameters)
        orm_execute_state.session.info.setdefault(_PENDING_KEY, []).append(change)
    except Exception:
        _report_failure("do_orm_execute")

def _after_commit(session):
    _end_unit(session, "committed")

def _after_rollback(session):
    #: Flask-SQLAlchemy rolls back the session at the end of every request, so most rollbacks have no pending changes and write nothing.
    _end_unit(session, "rolled_back")

def _end_unit(session, status):
    """Write the transaction's changes as one unit of work, and keep it in flask.g for error context."""
    try:
        changes = _refine_changes(session.info.pop(_PENDING_KEY, []) + _failed_flush_changes(session, pop=True))
        if not changes:
            return
        unit = {
            "unit_id": uuid.uuid4().hex,
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "status": status,
            "source": _source(),
            "changes": changes,
        }
        audit_logger.info(json.dumps(unit, default=str))
        if has_app_context():
            g.setdefault(_G_UNITS, []).append(unit)
    except Exception:
        _report_failure(f"after_{status}")


#
# --- Error context
#

def error_context():
    """
    Describe the database work of the current request (or CLI app context) for an error report:
    - units: the units of work already committed or rolled back.
    - uncommitted: changes flushed in the current transaction but not yet committed or rolled back.
    - unflushed: changes added to the session but not yet flushed.
    Does not create a session or emit SQL.
    """
    context = {"source": _source(), "units": g.get(_G_UNITS, [])}
    if db.session.registry.has():
        session = db.session()
        #: Refined separately: unflushed originals are only omitted if their norm revision and requests are also unflushed.
        context["uncommitted"] = _refine_changes(list(session.info.get(_PENDING_KEY, [])) + _failed_flush_changes(session))
        context["unflushed"] = _refine_changes(_describe_session_changes(session, _audited_bind_keys()))
    return context

class AuditContextFilter(logging.Filter):
    """
    Attach the audit error context to ERROR and higher records of the application logger as the `audit_context` attribute (JSON text).
    The error.log and SMTP error email formatters in setup_logging.py append it to the message.
    """
    def filter(self, record):
        if record.levelno >= logging.ERROR and has_app_context() and not hasattr(record, "audit_context"):
            try:
                record.audit_context = json.dumps(error_context(), indent=2, default=str)
            except Exception:
                #: Never prevent the error itself from being logged.
                pass
        return True
