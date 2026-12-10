"""
This python modules contains the base configurations available to every installation of the application.
This means that defining a variable in BaseConfig is meant to be available to localhost, cxc-0web, cxc-test, etc.

This is used in the cus_app/__init__.py application generator function...
- `app.config.from_object(config_object)`
for configurations available to all installations of the app.

As of 2026-06-03, only the BaseConfig is available to all installations.

Installation specific configuration options, handling the differences between localhost, cxc-web, cxc-test,
will be stored in instance config.py files which override the BaseConfig.
- `app.config.from_pyfile('config.py', silent=True)`

See cus_app/configurations/memo.md for more details.

"""

from datetime import timedelta


_BASE_ENGINE_OPTIONS = {
    #: SQL statement logging is controlled by SQLALCHEMY_LOG_LEVELS and setup_logging.py, not echo. Keep echo False so SQLAlchemy does not add its own stdout handler.
    'echo': False,
    #: Hides bound parameter values with a placeholder in SQL logs and exception messages.
    #: Parameter values include revision data and the serialized Flask-Session data blob.
    "hide_parameters": False,
    "pool_pre_ping": True,
    "pool_recycle": 1800,
    "pool_size": 5,
    "max_overflow": 10,
    "pool_timeout": 10,
    "connect_args": {
        #: Initial sqlite3 lock wait in seconds. Replaced on every connection by PRAGMA busy_timeout from SQLITE_BUSY_TIMEOUT_MS (see set_sqlite_pragma in cus_app/__init__.py).
        "timeout": 5}
    }

class BaseConfig(object):
    """
    Base Class for the configuration of the Usint application
    """
    TEST_DATABASE = True
    #
    # --- Database and CSRF secret key
    #
    SECRET_KEY = 'secret_key_for_test'
    #: The authorization directory is where credentials are stored for fetching data from the ocat database.
    #: This is used by the read_ocat_data.py module for the ska_dbi.sqsh library module.

    #: CXC web servers cannot connect to /home file disks.
    #: If we can, then we are running the app locally.
    AUTH_DIR = "/home/cus/authorization"
    #: If running on the CXC web servers, test or production, then overwrite the config in the instance/config.py filer
    #: and use AUTH_DIR="/data/mta4/CUS/authorization"

    #
    # --- SQLAlchemy
    #
    #: With relative database URI's Flask_SQLAlchemy will automatically path the database URI to the instance folder.
    #: In order to store the server side sessions in a separate database, we define two binds: "app" for the Usint models
    #: and "sessions" for the Flask-Session server-side session table. There is intentionally no SQLALCHEMY_DATABASE_URI.
    #: Each installation overrides SQLALCHEMY_BINDS in its instance/config.py. See the 'Instance config.py Example' section of installation.md.
    SQLALCHEMY_BINDS = {
            "app": _BASE_ENGINE_OPTIONS | {"url": "sqlite:///test_usint.db", "logging_name": "app"},
            "sessions": _BASE_ENGINE_OPTIONS | {"url": "sqlite:///sessions.db", "logging_name": "sessions"}
        }
    #: Log level of each bind's SQLAlchemy engine logger (sqlalchemy.engine.Engine.<logging_name>), keyed by bind key. See setup_logging.py.
    #: Files mode writes to instance/logs/<server>/sqlalchemy/<logging_name>.log, console mode writes to stdout.
    #: - "WARNING": Default. Only engine warnings and errors. SQL statements are not logged.
    #: - "INFO": Every SQL statement and transaction BEGIN/COMMIT/ROLLBACK, with parameter values unless hide_parameters is True. For debugging only, as this is high volume.
    #: - "DEBUG": INFO plus every result row. Avoid outside of local development.
    SQLALCHEMY_LOG_LEVELS = {
        "app": "WARNING",
        "sessions": "WARNING"
    }
    #: SQLite lock wait (PRAGMA busy_timeout) in milliseconds, applied to every connection by set_sqlite_pragma in cus_app/__init__.py.
    #: Kept short for web requests: Flask-Session retries a failed query 3 times, so a session save waits at most ~16s, well under the Gunicorn timeout.
    #: CLI and cron jobs have no Gunicorn timeout and override this with a longer wait in instance/cli_config.py.
    SQLITE_BUSY_TIMEOUT_MS = 5000
    SQLALCHEMY_TRACK_MODIFICATIONS = False #: Transactions are still recorded through separate logging instantiation. This jsut prevents it from emitting Blinker signals.
    #
    # --- Database Audit Log
    #
    #: JSON Lines log of every unit of database work on the audited binds (instance/logs/<server>/audit/audit.jsonl).
    #: Records the request (user, endpoint), and the primary keys and changed column names of each change. Column values are not recorded.
    #: Also appended to the error.log and error emails, to show the database work the user was performing when an error occurred.
    #: See cus_app/supple/audit.py.
    AUDIT_LOG_ENABLED = True
    AUDIT_BIND_KEYS = ("app",) #: The "sessions" bind is not audited, as it only holds temporary web session data.
    #: For a "norm" revision, only record the originals INSERTs whose parameter matches one of the revision's requests.
    #: The other originals of the revision are summarized as a count ("omitted_unrequested"). Set False to record every originals INSERT.
    AUDIT_NORM_ORIGINALS_REQUESTED_ONLY = True
    AUDIT_LOG_MAX_BYTES = 5 * 1024 * 1024 #: 5 MB per file
    AUDIT_LOG_BACKUP_COUNT = 10 #: Rotated files kept (audit.jsonl.1 ... audit.jsonl.10)
    #
    # --- Session Settings
    #
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_REFRESH_EACH_REQUEST = False
    SESSION_TYPE = 'sqlalchemy' #: Must set SQLAlchemy instance for session once database connection is instantiated
    SESSION_SQLALCHEMY_BIND_KEY = "sessions"
    #: Expired sessions are deleted by the daily `cli.py database cleanup-sessions` cronjob (see cronjobs.md),
    #: rather than by Flask-Session at the start of a random 1 in N web requests, to keep database writes out of web requests.
    SESSION_CLEANUP_N_REQUESTS = None
    #
    # --- Directory Pathing
    #
    OBS_SS = "/data/mta4/obs_ss/"

    #: Flask Mail Parameters
    MAIL_DEFAULT_SENDER = "cus@cfa.harvard.edu"
    #: HEAD system hosts all run locally trusted mail-transfer-agents
    MAIL_SERVER = "localhost"
    MAIL_PORT = 25
    #: Unsecured protocol usage since security implemented by HEAD system host MTA's
    MAIL_USE_TLS = False
    MAIL_USE_SSL = False
    MAIL_USERNAME = None
    MAIL_PASSWORD = None
    MAIL_SUPPRESS_SEND = True
    
    #: Logging Mode
    #: 'files' -> access.log, error.log with SMTP alerts, operations.log (Normal Operation, Gunicorn Server)
    #: 'console' -> stdout, stderr (Minimal Logging, No Gunicorn Server, Typically CLI Usage)
    LOGGING_MODE = 'files'