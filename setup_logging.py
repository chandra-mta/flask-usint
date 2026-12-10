"""
Gunicorn and Flask contain certain default logging class instances which are referenced by both libraries directly in their internal handling.
This means that the easiest way for us to configure logging altogether is to grab the existing loggers and reconfigure them.
https://docs.python.org/3/library/logging.html#logging.getLogger

This module handles the setup of three distinct python loggers for each distinct installation of the gunicorn server and application.

- access.log: This logger named `gunicorn.access` is instantiated by the gunicorn server process for logging HTTP requests to the server.
    
    For our needs, we want to allow greater configuration and implement file rotation, which is not possible in standard gunicorn configuration modules.
    As such, this module fetches the default `gunicorn.access` logger and reconfigures the handlers inside the server_logging_setup() function.

    :NOTE: In order for this to function, the gunicorn server must contain a configuration option which instantiates this logger for us to grab and reconfigure.
    This is easily done by setting `accesslog='-'` to log to stdout in the <server_name>.conf.py module.
    https://gunicorn.org/reference/settings/#accesslog

- error.log: This logger named `gunicorn.access` is instantiated by the gunicorn server process for handling errors encounter by the server process.
    
    For our needs, we want to allow greater configuration options, implement file rotation, and include the flask application error logs as well.
    As such, this module fetches the default `gunicorn.access` logger and reconfigures the handlers inside the server_logging_setup() function.

    In the application_logging_setup() function, this logger is fetched again to assign it to the flask app instance. Flask creates a default logger accessible by the
    `app.logger` attribute when referencing an application instance. We override the handlers in this logging class and map them to our gunicorn server logging handlers.
    By doing so, Flask will automatically route web application errors to the same location as server process errors.

    :NOTE: In order for this to function, the gunicorn server must contain a configuration option which instantiates this logger for us to grab and reconfigure.
    This is easily done by setting `errorlog='-'` to log to stderr in the <server_name>.conf.py module.
    https://gunicorn.org/reference/settings/#errorlog

- operation.log: This logger named `operations` is instantiated or fetched during the flask application creation. This logger exists specifically for logging normal operations
    of the Flask Usint application. For example, anytime a revision is submitted, this logger is access and written to log the obsid, revision number, and submitting user.

- sqlalchemy/<logging_name>.log: One logger per SQLAlchemy bind in SQLALCHEMY_BINDS, named `sqlalchemy.engine.Engine.<logging_name>` by SQLAlchemy
    (e.g. `sqlalchemy.engine.Engine.app` for the Usint database and `sqlalchemy.engine.Engine.sessions` for the server-side session database).
    The level of each is set by the SQLALCHEMY_LOG_LEVELS configuration, keyed by bind key, and defaults to WARNING so SQL statements are not logged.
    Engines created without a logging_name (e.g. the CLI's direct create_engine() connections) use the unconfigured `sqlalchemy.engine.Engine` logger.
    https://docs.sqlalchemy.org/en/20/core/engines.html#configuring-logging

- audit/audit.jsonl: This logger named `usint.audit` records each unit of database work on the Usint database as one JSON object per line (JSON Lines).
    The records are produced by the session event listeners in cus_app/supple/audit.py. It always writes to a file in both logging modes,
    since CLI commands (e.g. cron jobs) also change the database. Rotation size is set by AUDIT_LOG_MAX_BYTES and AUDIT_LOG_BACKUP_COUNT.

    Error records of the application logger carry the request's audit context (see AuditContextFilter in cus_app/supple/audit.py),
    which the error.log and SMTP email formatter (_ErrorFormatter) append to the error message.
"""

import os
import sys
import logging
#: This logger is very similar to the native RotatingFileHandler class,
#: but implements multi-process handling, necessary due to multiple server workers.
from logging.handlers import RotatingFileHandler, SMTPHandler
from datetime import datetime
import platform
from flask.logging import default_handler

def _grabnow():
    """Function to return now. Called to log timestamp upon function call, not when the logger is instantiated."""
    return datetime.now()

_formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s"
    )

class _ErrorFormatter(logging.Formatter):
    """
    Standard log format, followed by the database audit context of the request when the record carries one.
    The audit_context attribute is attached to application error records by AuditContextFilter in cus_app/supple/audit.py.
    """
    def format(self, record):
        text = super().format(record)
        audit_context = getattr(record, "audit_context", None)
        if audit_context:
            text += "\nDatabase work in this request (audit context):\n" + audit_context
        return text

_error_formatter = _ErrorFormatter(_formatter._fmt)

#: Audit log records are already JSON objects. Write the message alone so every line of the file is valid JSON.
_json_lines_formatter = logging.Formatter("%(message)s")

def build_rotating_handler(path, level, max_bytes=100 * 1024, backup_count=4, formatter=_formatter):
    handler = RotatingFileHandler(
        path,
        maxBytes=max_bytes, #: Default 100KB
        backupCount=backup_count
    )

    handler.setFormatter(formatter)
    handler.setLevel(level)

    return handler

def _build_stdout_handler(logging_name=None):
    """Build a stdout handler with no level, so the logger level alone controls what is written. logging_name is unused."""
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(_formatter)
    return handler

def build_smtp_handler(level, server):
    """
    This mail handler emails all code errors passed the the gunicorn.error logger,
    which includes both server process errors and the running application code errors.

    :NOTE: HEAD computer systems run with a trusted local mail-transfer-agent (MTA) to run as a mail server for each host.
        This means that our server and application code doesn't need to run a mail server ourselves, we just sent SMTP messages to the
        default TCP port 25. Note that the configuration of this MTA on a cxc machine running the gunicorn server is under the 
        purview of Syshelp network administrators. Confer with Syshelp for mail needs.
    """
    handler = SMTPHandler(
        mailhost=("localhost", 25),
        fromaddr="UsintErrorHandler",
        toaddrs=[os.getenv("USINT_ADMIN")],
        subject=f"Usint Error-[{server}]",
        credentials=None,
        secure=None
    )

    handler.setFormatter(_error_formatter)
    handler.setLevel(level)

    return handler

def sqlalchemy_bind_logging_setup(app, build_handler):
    """
    Configure a separate logger for each SQLAlchemy bind in SQLALCHEMY_BINDS.

    SQLAlchemy names an engine's logger `sqlalchemy.engine.Engine.<logging_name>`, using the logging_name engine option of the bind.
    The level of each logger is read from SQLALCHEMY_LOG_LEVELS (keyed by bind key, default WARNING) and is always reapplied,
    while a handler is only added the first time the logger is configured in this process.
    The handler level is left unset so that the logger level alone controls what is written.

    :param build_handler: Function taking the bind's logging_name and returning a new logging handler.
    :return: Dictionary of the configured loggers, keyed by bind key.
    """
    levels = app.config.get("SQLALCHEMY_LOG_LEVELS", {})
    bind_loggers = {}

    for bind_key, options in app.config.get("SQLALCHEMY_BINDS", {}).items():
        logging_name = options.get("logging_name") if isinstance(options, dict) else None
        if not logging_name:
            #: Without a logging_name, the engine logs to the shared sqlalchemy.engine.Engine logger and cannot be separated by bind.
            raise ValueError(f"SQLALCHEMY_BINDS['{bind_key}'] must set a 'logging_name' engine option for its SQLAlchemy logger.")

        bind_logger = logging.getLogger(f"sqlalchemy.engine.Engine.{logging_name}")
        bind_logger.setLevel(levels.get(bind_key, "WARNING"))

        if not bind_logger.handlers:
            bind_handler = build_handler(logging_name)
            bind_handler.set_name(f"sqlalchemy_engine_{logging_name}")
            bind_logger.addHandler(bind_handler)
            bind_logger.propagate = False

        bind_loggers[bind_key] = bind_logger

    return bind_loggers

def server_logging_setup(app_root):
    """
    This function reconfigures the existing gunicorn server loggers to our application needs.
    The `app_root` pathing argument is used to configured logs to be written to the application installation's instance folder.
    """
    _server = platform.node().split('.')[0]
    log_dir = os.path.join(app_root, "instance", "logs", _server)
    access_dir = os.path.join(log_dir, "access")
    error_dir = os.path.join(log_dir, "error")

    os.makedirs(access_dir, exist_ok=True)
    os.makedirs(error_dir, exist_ok=True)

    #: Gunicorn access logger
    gunicorn_access = logging.getLogger("gunicorn.access")
    gunicorn_access.handlers.clear()
    access_handler = build_rotating_handler(
            os.path.join(access_dir, "access.log"),
            logging.INFO
        )
    access_handler.set_name('access')
    gunicorn_access.addHandler(access_handler)
    gunicorn_access.setLevel(logging.INFO)

    #: Gunicorn error logger
    #: Log level set to info as gunicorn server startup events are always routed to stderr.
    #: Setting the level to ERROR would hide those.
    gunicorn_error = logging.getLogger("gunicorn.error")
    gunicorn_error.handlers.clear()
    error_handler = build_rotating_handler(
            os.path.join(error_dir, "error.log"),
            logging.INFO,
            formatter=_error_formatter
        )
    error_handler.set_name('error')
    gunicorn_error.addHandler(error_handler)

    #: Add the SMTP error handler to the gunicorn error logger so that server and application errors will be mailed to Usint Admin.
    email_handler = build_smtp_handler(logging.ERROR, _server)
    email_handler.set_name('email_error')
    gunicorn_error.addHandler(email_handler)

    gunicorn_error.setLevel(logging.INFO)

def app_files_logging_setup(app):
    """
    This function reconfigures a created Flask application to use the gunicorn server logger
    for errors, and fetches / creates a logger for normal operations.
    """
    _server = platform.node().split('.')[0]
    operation_dir = os.path.join(app.instance_path, "logs", _server, "operation")
    sqlalchemy_dir = os.path.join(app.instance_path, "logs", _server, "sqlalchemy")
    os.makedirs(operation_dir, exist_ok=True)
    os.makedirs(sqlalchemy_dir, exist_ok=True)

    #: Route default Flask logger into gunicorn server error logs.
    gunicorn_error = logging.getLogger("gunicorn.error")
    #: Configure default application logger to use gunicorn error handlers
    app.logger.handlers = gunicorn_error.handlers
    app.logger.setLevel(gunicorn_error.level)
    app.logger.propagate = False

    #: Initialize the operations flask logger.
    #: Note that this logger is not accessible by any internal flask library functions.
    #: This is only accessible with the app.op_logger or current_app.op_logger attributes
    
    operations_logger = logging.getLogger("operations")
    
    #: If the fetched logger exists, then it will have a configured handler. Otherwise, create one.
    if not operations_logger.handlers:
        operations_logger.setLevel(logging.INFO)

        operations_handler = build_rotating_handler(
            os.path.join(operation_dir, "operations.log"),
            logging.INFO
        )
        operations_handler.set_name("operation")
        operations_logger.addHandler(operations_handler)
        operations_logger.propagate = False
    
    app.op_logger = operations_logger

    #: Initialize one SQLAlchemy engine logger per database bind, each writing to its own rotating file.
    #: Accessible with the app.sqlalchemy_loggers or current_app.sqlalchemy_loggers dictionary, keyed by bind key.
    app.sqlalchemy_loggers = sqlalchemy_bind_logging_setup(
        app,
        lambda logging_name: build_rotating_handler(
            os.path.join(sqlalchemy_dir, f"{logging_name}.engine.log"),
            logging.NOTSET
        )
    )

def app_console_logging_setup(app):
    """
    This function configures a created Flask application to log without a pre-existing Gunicorn server logger.
    All basic flask application initialize with an error logger in the app.logger attribute using StreamHandler <stderr>
    Thus, we only need to create the operations logger for stdout.
    """
    #: Format the default Flask <stderr> error handler like the error.log, including the request's database audit context.
    default_handler.setFormatter(_error_formatter)

    operations_logger = logging.getLogger("operations")
    
    #: If the fetched logger exists, then it will have a configured handler. Otherwise, create one.
    if not operations_logger.handlers:
        operations_logger.setLevel(logging.INFO)

        operations_handler = logging.StreamHandler(stream=sys.stdout)
        operations_handler.setLevel(logging.INFO)
        operations_handler.set_name("operation")
        operations_handler.setFormatter(_formatter)
        operations_logger.addHandler(operations_handler)
        operations_logger.propagate = False
    
    app.op_logger = operations_logger

    #: Initialize one SQLAlchemy engine logger per database bind, each writing to stdout.
    #: Accessible with the app.sqlalchemy_loggers or current_app.sqlalchemy_loggers dictionary, keyed by bind key.
    app.sqlalchemy_loggers = sqlalchemy_bind_logging_setup(app, _build_stdout_handler)

def audit_logging_setup(app):
    """
    Configure the `usint.audit` logger to write JSON Lines to instance/logs/<server>/audit/audit.jsonl.
    Used in both logging modes, since web requests and CLI commands both change the Usint database.
    Accessible with the app.audit_logger or current_app.audit_logger attributes.
    """
    audit_logger = logging.getLogger("usint.audit")

    if app.config.get("AUDIT_LOG_ENABLED", True) and not audit_logger.handlers:
        _server = platform.node().split('.')[0]
        audit_dir = os.path.join(app.instance_path, "logs", _server, "audit")
        os.makedirs(audit_dir, exist_ok=True)

        audit_logger.setLevel(logging.INFO)
        audit_handler = build_rotating_handler(
            os.path.join(audit_dir, "audit.jsonl"),
            logging.INFO,
            max_bytes=app.config.get("AUDIT_LOG_MAX_BYTES", 5 * 1024 * 1024),
            backup_count=app.config.get("AUDIT_LOG_BACKUP_COUNT", 10),
            formatter=_json_lines_formatter
        )
        audit_handler.set_name("audit")
        audit_logger.addHandler(audit_handler)
        audit_logger.propagate = False

    app.audit_logger = audit_logger

def application_logging_setup(app):
    """
    Check app configuration for logging mode and run corresponding setup function.
    """
    if app.config['LOGGING_MODE'] == "files":
        app_files_logging_setup(app)
    elif app.config['LOGGING_MODE'] == "console":
        app_console_logging_setup(app)
    else:
        raise ValueError(f"Unknown Application Logging Mode: logging_mode={app.config['LOGGING_MODE']}")

    audit_logging_setup(app)