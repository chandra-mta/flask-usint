# Usint CLI Interface

For supporting the day-to-day operation of an installation of the Usint Flask application, for example the live installation served by the main cxc web servers and installed at `/proj/web-cxc/wsgi-scripts/cus`, we have a few CLI tools which can update or fetch from that installation's database.

## IMPORTANT NOTE ON APPLICATION CONTEXT
All of the command line functions are designed to create an application object with the cus_app.create_app() factory function by using the within_app_context function decorator. This means that any command line function must include this decorator to safely interface with the app context.

This also means that you can design any CLI tool that works with the flask application context by making use of the flask current_app proxy.
For example, a CLI tool could fetch the configuration options of the running application by using current_app.config

## IMPORTANT NOTE ON CLI CONFIGURATION
The CLI tool will also invoke application configuration settings located in the instance folder for the CLI app context.
```
instance/cli_config.py
```
This is necessary for certain functions which use the web request for certain variables, but the CLI has no web request since functions
are called from the command line. Configuration is app installation specific.

## General Usage

Use of the CLI tools requires two conditions for correct operation.
1. The user CLI terminal must have the flask-usint conda web environment invoked for library dependencies. This could be either invoking the direct environment running the application installation `TO BE DETERMINED`, or creating the conda yourself using the `python-server-configs/environment.yml` chandra-mta github repository file.
2. The terminal must have the current working directory set to the application installation's root directory. For example, the live application has all code files located in the `/proj/web-cxc/wsgi-scripts/cus` application root directory. This is just to avoid any pathing issues which might arise due to our need to determine an installation by a specific directory path.

Once done, run the the `cli.py` python script package entry point for the local python package, followed by the category of command, and the command an args themselves.
The local CLI package will contain `--help` options to document each command.
```
(test_python_web_apps) [waaron@scrapper-12:19:flask-usint]$ pwd
/home/waaron/git/flask-usint
(test_python_web_apps) [waaron@scrapper-12:20:flask-usint]$ cli.py <category> <command> --args
```

## User Category

These commands edit the user database.

```
(test_python_web_apps) [waaron@scrapper-12:21:flask-usint]$ cli.py user --help
Usage: cli.py user [OPTIONS] COMMAND [ARGS]...

  User management commands

Options:
  --help  Show this message and exit.

Commands:
  create  Create a new user in the database.
  groups  Change the group assignments for a user.
  search  Query the database for a specific user.
```

## Schedule Category

These commands edit the TOO duty schedule table.
Some commands are called via a cronjob, such as the maintain schedule command which injects additional time period table entries to maintain a rolling schedule horizon.

```
(test_python_web_apps) [waaron@scrapper-15:33:flask-usint]$ cli.py schedule maintain-schedule --help
Usage: cli.py schedule maintain-schedule [OPTIONS]

  Inject additional schedule time period entries into the schedule table up to
  a point in the future

Options:
  --help  Show this message and exit.

#: Example Cronjob
0 2 * * * cd /proj/web-cxc/wsgi-scripts/cus; /proj/sot/mta/envs/python_web_apps/bin/python cli.py schedule maintain-schedule
```

## Database Category

These commands create, check, and sync the installation's SQLite databases.

The application uses two SQLAlchemy binds, configured by `SQLALCHEMY_BINDS` in the installation's `instance/config.py` (see `installation.md`):
- `app`: The Usint revision database (`usint.db` or `test_usint.db`).
- `sessions`: The Flask-Session server-side session database (`sessions.db`).

There is no default database (`SQLALCHEMY_DATABASE_URI`), so CLI code must select a bind explicitly with `db.engines["app"]` and `db.metadatas["app"]`.
`db.engine` raises a `KeyError` and `db.Model.metadata` contains no tables. See `database.md` for details.

```
(test_python_web_apps) [waaron@scrapper-14:16:flask-usint]$ cli.py database --help
Usage: cli.py database [OPTIONS] COMMAND [ARGS]...

  Database CLI commands

Options:
  --help  Show this message and exit.

Commands:
  create-tables           All database tables must exists before the...
  fetch-approved-obsid    Fetch recently approved obsids.
  fetch-revision-history  Fetch revision history for a given obsid.
  pragma-check            Runs SQL pragma statements to check database...
  sync-test-database      Clear the test database tables to sync with the...
```

- `create-tables`: Creates any missing tables in both binds, the Usint tables in the `app` database and the `sessions` table in the `sessions` database.
- `cleanup-sessions`: Deletes expired server-side web sessions from the `sessions` database. Flask-Session only deletes an expired session when the same browser returns, so this runs as a daily cronjob (see `cronjobs.md`).
- `pragma-check`: Checks database integrity, foreign keys, and `user_version`. Without `--uri`, it checks the configured `app` database. Use `--bind sessions` to check the server-side session database instead.
- `sync-test-database`: Replaces the contents of the test database tables with the production database tables. Only the `app` bind tables (`db.metadatas["app"]`) are synced. The `sessions` database is never synced.
    The rows are copied with explicit column names taken from the models, so columns are matched by name even if the two databases store them in a different order
    (e.g. a column added with `ALTER TABLE ADD COLUMN` in one database is last, while `create-tables` uses the model order). Both databases must have every model column; otherwise the sync is rolled back.
    The command does not create or alter tables. The test database must already exist with its tables, typically as a file copy of the production database.

```
(test_python_web_apps) [waaron@scrapper-14:16:flask-usint]$ cli.py database pragma-check --help
Usage: cli.py database pragma-check [OPTIONS]

  Runs SQL pragma statements to check database validity.
  - integrity_check: checks for low-level database file corruption.
  - foreign_key_check: checks for logic. missing parent keys, broken references.
  - user_version: checks usint database version. Defined by admin.

  Without --uri, checks this installation's configured database for the --bind key
  ("app" Usint revision database by default, or "sessions" server-side session database).

Options:
  --uri TEXT             SQLite URI (or filepath) to database for check.
                         Overrides --bind.
  --bind [app|sessions]  Configured SQLAlchemy bind of this installation to
                         check when --uri is not given.  [default: app]
  --help                 Show this message and exit.

#: Examples
cli.py database pragma-check                          #: Configured app database
cli.py database pragma-check --bind sessions          #: Configured sessions database
cli.py database pragma-check --uri instance/usint.db  #: Any database file
```

## Info Category
Commands to show a given app installation's information.

```
(test_python_web_apps) [waaron@scrapper-17:18:flask-usint]$ cli.py info --help
Usage: cli.py info [OPTIONS] COMMAND [ARGS]...

  App installation information commands

Options:
  --help  Show this message and exit.

Commands:
  print-config  Print the configuration of the application.
  root          Print the absolute path of the configured application root.
```