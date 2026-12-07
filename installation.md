# Installation
Installation of the Usint Flask application consists of a few key build commands followed by a preconfigured rsync of the application source code files.
The procedure involves steps run as the development user and steps run as the `cus` user in order for file ownership to be properly assigned.

# Required Files in GitHub Repo for installation
- cli
- cus_app
- __create_tables.py
- baseconfig.py
- cli.py
- README.md
- setup_logging.py
- usint.py

# Procedure

1. Update the version.conf file as your final development step, following the semantic versioning paradigm. https://semver.org
    This is crucial for keeping track of operating versions. This will typically involve incrementing the patch number following a bug fix.

2. Sign in as the `cus` user
```
su cus
# or
ssh cus@r2d2-v
```

3. Run the `install.sh` bash script with a predetermined application root argument.
```
./install.sh <prod|test|r2d2|home>
```

4. Following the copy of the application source code files, check the  `$APP_ROOT/instance` subdirectory, with the app root selected during the installation.
    The following files and configurations settings are necessary for each installation of the application, though it's likely you will use the already existing instance for each installation.
    - `config.py` (Configuration values which override the baseconfig.py file. This is good for changing the default dev behavior to official testing or production behavior. See [Instance config.py Example](#instance-configpy-example) below.)
        - SQLALCHEMY_BINDS (Do **not** set SQLALCHEMY_DATABASE_URI. The application refuses to start if it is set.)
        - MAIL_SUPPRESS_SEND
        - TEST_DATABASE
        - SECRET_KEY
    - `cli_config.py` (Configuration values used whenever the CLI tool is used. Necessary for certain settings which are only in a web request not present from the command line. An example instance of the cli_config.py module is viewable in the project repository top level.)
        - SERVER_NAME
        - PREFERRED_URL_SCHEME
        - MAIL_DEFAULT_SENDER
    - log subdirectories (For containing the rotating log files). Set these directories to the `gunicorn_cus` group and full read-write-execute permissions. `chmod 777`
        - `logs/<web_server_machine>/access`
        - `logs/<web_server_machine>/error`
        - `logs/<web_server_machine>/operation`
        - `logs/<web_server_machine>/sqlalchemy`
        - `logs/<web_server_machine>/audit` (Written by both the gunicorn workers and the `cus` user CLI commands and cron jobs.)
    - Symlinks to the Usint databases. The following is a workable example
        - test_usint.db -> /data/mta4/CUS/Data_v2.1/test_usint.db
        - usint.db -> /data/mta4/CUS/Data_v2.1/usint.db
    - The server-side sessions database, `sessions.db`. This is created automatically (with its `sessions` table) the first time the application starts.
        It only holds temporary web session data, so it does not need to be backed up or synced between installations.
        The gunicorn workers must be able to write to both the file and the directory containing it, since SQLite creates a journal file alongside it.

# Instance config.py Example

The `instance` folder is not tracked in the git repository and is not created by `install.sh`, so each installation's `instance/config.py` must be written by hand.
Copy the example below into `$APP_ROOT/instance/config.py` and edit the values for the installation (localhost, test, or production).

The application uses two SQLAlchemy binds instead of a single `SQLALCHEMY_DATABASE_URI`:
- `app`: The Usint revision database (`usint.db` or `test_usint.db`). Every model in `cus_app/models.py` is bound here with `__bind_key__ = "app"`.
- `sessions`: The Flask-Session server-side session database (`sessions.db`), selected by `SESSION_SQLALCHEMY_BIND_KEY` in `baseconfig.py`.

Because the models only use the `app` bind, a `SQLALCHEMY_DATABASE_URI` setting would be ignored and the models would silently fall back to the `baseconfig.py` default (`test_usint.db`).
To prevent this, `create_app()` raises a `RuntimeError` at startup if `SQLALCHEMY_DATABASE_URI` is set. Older instance configs must replace it with `SQLALCHEMY_BINDS`.

Relative sqlite URIs (three slashes, `sqlite:///usint.db`) resolve to the installation's `instance` folder. Use four slashes for an absolute path (`sqlite:////data/mta4/CUS/Data_v2.1/usint.db`).

```python
"""
instance/config.py: Installation specific configuration for <localhost | test | production>.
Values here override baseconfig.BaseConfig.
"""
from baseconfig import _BASE_ENGINE_OPTIONS

#: --- Databases
#: Do NOT set SQLALCHEMY_DATABASE_URI. The application refuses to start if it is set.
#: _BASE_ENGINE_OPTIONS holds the shared engine settings (connection pool, SQLite lock timeout, SQL parameter logging), so only the url and logging_name differ per bind.
#: logging_name is required. It names each bind's SQLAlchemy logger and log file (instance/logs/<server>/sqlalchemy/<logging_name>.log).
SQLALCHEMY_BINDS = {
    "app": _BASE_ENGINE_OPTIONS | {
        "url": "sqlite:///usint.db",        #: Production. Use "sqlite:///test_usint.db" for the test and localhost installations.
        "logging_name": "app",
    },
    "sessions": _BASE_ENGINE_OPTIONS | {
        "url": "sqlite:///sessions.db",     #: Server-side web sessions. Created automatically on first startup.
        "logging_name": "sessions",
    },
}
TEST_DATABASE = False                       #: True for the test and localhost installations.

#: --- Security
SECRET_KEY = "<installation specific secret key>"

#: --- Mail
MAIL_SUPPRESS_SEND = False                  #: True for localhost to avoid sending emails.

#: --- Server pathing
AUTH_DIR = "/data/mta4/CUS/authorization"   #: CXC web servers cannot read /home. Omit on localhost to keep the baseconfig.py default.

#: --- Logging
LOGGING_MODE = "files"                      #: 'files' for gunicorn servers, 'console' for local development.
#: SQL statement logging per bind key. Defaults to WARNING (no SQL statements) in baseconfig.py.
#: Uncomment and set a bind to "INFO" to log every SQL statement while debugging, then revert.
#SQLALCHEMY_LOG_LEVELS = {"app": "WARNING", "sessions": "WARNING"}
```

After writing or updating `instance/config.py`, run the CLI `create-tables` command once so that all tables exist in both databases before the gunicorn workers start.