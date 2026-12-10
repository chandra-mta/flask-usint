# Usint Flask Application

This repository contains the Python Flask application supporting the [Usint Website](https://cxc.cfa.harvard.edu/wsgi/cus/usint/).

For information related to the web server backend, support, and development of this application, consult the **Flask/Usint** folder in the MTA shared drive.

## Gunicorn Server

This is the server process startup command, running under Syshelp control, using the usint.py entrypoint.
https://flask.palletsprojects.com/en/stable/deploying/gunicorn/#running
```
gunicorn -c <server_config_name>.conf.py usint:application
```

The gunicorn server configuration file handles settings to allow the cxc web servers to send requests to the application server.
Flask application specific settings, such as database connections and email settings, exists as flask config files, and thus within MTA file ownership.

## Supplemental Scripts
Using the CLI, we also run a set of support scripts and commands to performs tasks such as database backups, maintenance, and retaining legacy data files. The Cronjobs to run these supplemental tasks are written in the cronjobs.md file

## Logging

Syshelp uses a separate setup for processing logs which relate to their Apache web server operations. For Flask Usint on the Gunicorn sever,
this differs to provided more direct access to compartmentalized logs for each application installation.
Starting at the root folder of the application, `/proj/web-cxc/wsgi-scripts/cus` for example, there is an `instance/logs/<web_server_machine>` directory with a subdirectory for each of the following logs

- **access:** This contains a log of the HTTP requests made to the server. Here you can see what URL's are requested by which user and other HTTP request header information
- **error:** This contains runtime errors for both the gunicorn server running the flask application, and runtime errors within the flask application.
    Application errors (also emailed to the Usint admin) end with the request's database audit context: the user, the URL endpoint, and the database work committed, rolled back, or still pending when the error occurred.
- **operation:** This is a log for normal operational messages, such as a revision being submitted, or a signoff being performed. These are developer determined events written explicitly in the application code.
- **audit:** `audit.jsonl` records every unit of database work (one transaction) on the Usint database as one JSON object per line, written automatically by `cus_app/supple/audit.py`.
    Each records the source (web request user, method, path, and endpoint, or the CLI command), the status (`committed` or `rolled_back`), and each change: the model, operation, primary key, and changed column names.
    Column values are not recorded; use the primary keys to fetch them from the database. Unlike the other logs, this is written in both logging modes, so CLI commands and cron jobs are included.
    Configured by the `AUDIT_*` settings in `baseconfig.py`. See the `cus_app/supple/audit.py` module docstring for the record format.
- **sqlalchemy:** One log per database bind, `app.log` for the Usint revision database and `sessions.log` for the server-side session database, named by each bind's `logging_name` in `SQLALCHEMY_BINDS`.
    The level of each is set by `SQLALCHEMY_LOG_LEVELS` in `baseconfig.py` (overridable in `instance/config.py`). The default `WARNING` only records engine warnings and errors.
    Set a bind to `INFO` to log every SQL statement while debugging, then set it back, as this is high volume. Bound parameter values can be hidden (`hide_parameters` engine option).

## Structure

The top level of this project is the application root, containing the server entrypoint modules, base configuration settings, the instance directory containing file relevant to this application installation's specific runtime, and the cus_app package containing our source code.

* **`usint.py`**  
  Python module entrypoint for the gunicorn server which determine application creation and configuration.
  By acting as an entrypoint, MTA can perform file edits to the application configuration and creation without necessarily requiring a
  gunicorn server restart. Conceptually, the application could still run if gunicorn called the cus_app package create_app() function directly.
  

* **`baseconfig.py`**  
  Configuration file.

* **`instance/`**  
  Instance folder for storing application-specific files such as logs and the `usint.db` database.

* **`cus_app/`**  
  Main Flask application folder containing relevant page generation scripts:

  * **`__init__.py`** — Application instantiation script
  * **`emailing.py`** — Email-related functions for notifications
  * **`models.py`** — SQLAlchemy ORM models for interfacing with the Usint Revision database
  * **`extensions.py`** - Module for instantiating the Flask Extension class instances.

  ### Submodules

  * **`chkupdata/`** — Parameter check page scripts
  * **`errors/`** — Error handler scripts
  * **`express/`** — Express sign-off page scripts
  * **`ocatdatapage/`** — Ocat data page scripts
  * **`orupdate/`** — Parameter status page scripts
  * **`scheduler/`** — TOO duty scheduler page scripts
  * **`supple/`** — Supplemental Python scripts

  ### Static Files (`static/`)

  * `color.json` — Maps color names to RGB values
  * `labels.json` — Maps Ocat parameters to visual labels
  * `parameter_selections.json` — Parameter group mappings used across the application
  * `usint.js` — javascript library for the Ocat data page
  * `ocat_style.css` — CSS styles
  * `ocatdatapage/` — Static files for the Ocat data page
  * `orupdate/` — Static files for the parameter status page
  * `scheduler/` — Static files for the scheduler page

  ### Templates (`templates/`)

  * `base.html` -  Base template block for general web pages.
  * `app_base.html` — Base template for application pages (mainly CSS differences)
  * `index.html` — Main index page
  * Additional page-specific templates (see sections below)

***

## chkupdata

Displays original, requested, and current parameter values for a given `<obsid>.<rev>`.

### Files

* `routes.py` — Main logic
* `forms.py` — WTForms definitions
* `__init__.py` — Module setup

### Templates

* `index.html` — Main page
* `provide_obsidrev.html` — Shown when `<obsid>.<rev>` is not found
* `macros.html` — Template macros

***

## errors

Application error handling.

### Files

* `handlers.py` — Main error handling logic
* `__init__.py` — Module setup

### Templates

* `404.html` — Not found page
* `500.html` — Server error page

***

## express

Express sign-off / approval workflow.

### Files

* `routes.py` — Main logic
* `forms.py` — WTForms definitions
* `__init__.py` — Module setup

### Templates

* `index.html` — Main page
* `confirm.html` — Confirmation page
* `macros.html` — Template macros

***

## ocatdatapage

Ocat data page used for updating parameter values.

### Files

* `routes.py` — Main logic
* `forms.py` — WTForms definitions
* `format_ocat_data.py` — Data formatting utilities
* `__init__.py` — Module setup

### Additional Data

* `<obs_ss>/mp_long_term` — Planned roll angle from MP site
* `<obs_ss>/scheduled_obs_list` — Scheduled observations

### Templates

* `index.html` — Main update page
* `macros.html` — Template macros
* `confirm.html` — Update confirmation page
* `finalize.html` — Job completion page
* `provide_obsid.html` — Shown when `<obsid>` is not found

***

## orupdate

Target parameter status page.

### Files

* `routes.py` — Main logic
* `forms.py` — WTForms definitions
* `__init__.py` — Module setup

### Templates

* `index.html` — Main page
* `macros.html` — Template macros

> **Note:**  
> This page refreshes every 3 minutes to display the latest data. This ensures consistency when multiple users are updating the database simultaneously.

***

## rm\_submission

Remove accidental submissions.

### Files

* `routes.py` — Main logic
* `forms.py` — WTForms definitions
* `__init__.py` — Module setup

### Templates

* `index.html` — Main page
* `macros.html` — Template macros

***

## scheduler

POC duty sign-up sheet.

### Files

* `routes.py` — Main logic
* `forms.py` — WTForms definitions
* `__init__.py` — Module setup

### Templates

* `index.html` — Main page
* `macros.html` — Template macros

***

## supple

Supplemental modules used across the application. These differ from the cronjob scripts in the supplemental_scripts directory located outside of the cus_app source code directory.

### Files

* `database_interface.py` — SQLAlchemy interface for the Usint Revision SQLite database
* `helper_functions.py` — General helper utilities
* `read_ocat_data.py` — Fetches and formats Ocat Sybase data via the `ska_dbi SQSH` interface

### Data Sources

* **CXC Ocat Sybase database** (via `read_ocat_data.py`)
* **Usint Revision SQLite database** (via `database_interface.py`)

> **Note:**  
> `read_ocat_data.py` queries Sybase through `ska_dbi.sqsh.Sqsh`, which runs a separate `sqsh` process per query with no time limit, and `ska_dbi` offers no way to set one.
> A slow or unresponsive Sybase server can therefore hold a Gunicorn worker until the Gunicorn `timeout` kills it, and a single OCAT data page load runs many of these queries in sequence.