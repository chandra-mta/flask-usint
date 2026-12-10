"""
**tutorial/common.py**: Shared configuration for the tutorial seed and capture scripts.

The tutorial runs the real application against its own SQLite databases in ``tutorial/data/``,
so that revisions, signoffs, and schedule edits made while capturing screenshots never touch the
test or production Usint databases, and no notification emails are sent.

Only fictional demo users exist in the tutorial database, so screenshots do not show real names.
"""
import os
from pathlib import Path

from baseconfig import BaseConfig, _BASE_ENGINE_OPTIONS

TUTORIAL_DIR = Path(__file__).resolve().parent
APP_ROOT = TUTORIAL_DIR.parent
DATA_DIR = TUTORIAL_DIR / "data"
#: Published tutorial site, served by GitHub Pages from the /docs folder of the branch.
DOCS_DIR = APP_ROOT / "docs"

APP_DB = DATA_DIR / "tutorial_usint.db"
SESSIONS_DB = DATA_DIR / "tutorial_sessions.db"

#: Conda installs the Selenium Manager binary in the environment bin directory rather than in the selenium package,
#: so point Selenium at it explicitly. It locates (and if needed downloads) the chromedriver matching the installed Chrome.
SELENIUM_MANAGER = "/proj/sot/mta/envs/localhost_python_web_apps/bin/selenium-manager"

#: Fictional users for the tutorial database.
#: The groups follow the conventions of the live users table (colon separated).
DEMO_USERS = [
    {"username": "demo_usint", "full_name": "Dana Usint", "groups": "usint:too"},
    {"username": "demo_admin", "full_name": "Alex Admin", "groups": "usint:admin:too"},
    {"username": "demo_too", "full_name": "Taylor Duty", "groups": "usint:too"},
    {"username": "demo_acis", "full_name": "Casey Acis", "groups": "acis"},
    {"username": "demo_hrc", "full_name": "Harper Hrc", "groups": "hrc"},
    {"username": "demo_arcops", "full_name": "Riley Arcops", "groups": "arcops"},
    {"username": "demo_mp", "full_name": "Morgan Planner", "groups": "usint:mp"},
]
for _user in DEMO_USERS:
    _user["email"] = f"{_user['username']}@example.org"

#: Persona used when no tutorial_user cookie is set.
DEFAULT_PERSONA = "demo_usint"
#: Cookie read by RemoteUserFromCookie to choose which demo user the request is authenticated as.
PERSONA_COOKIE = "tutorial_user"


def _sqlite_url(path):
    return f"sqlite:///{path}"


class TutorialConfig(BaseConfig):
    """
    Application configuration for tutorial runs.
    """
    TEST_DATABASE = True
    MAIL_SUPPRESS_SEND = True
    LOGGING_MODE = "console"
    SECRET_KEY = "tutorial_only_secret_key"
    SQLALCHEMY_BINDS = {
        "app": _BASE_ENGINE_OPTIONS | {"url": _sqlite_url(APP_DB), "logging_name": "app"},
        "sessions": _BASE_ENGINE_OPTIONS | {"url": _sqlite_url(SESSIONS_DB), "logging_name": "sessions"},
    }


def make_app():
    """
    Create the Usint application with the tutorial configuration.

    create_app() always applies instance/config.py on top of the configuration object.
    An installation's instance config can override SQLALCHEMY_BINDS or the mail settings,
    so verify afterwards that every database engine points at the tutorial data directory,
    and refuse to continue otherwise.
    """
    #: create_app() reads instance/config.py relative to the application root.
    os.chdir(APP_ROOT)
    DATA_DIR.mkdir(exist_ok=True)

    from cus_app import create_app
    from cus_app.extensions import db

    app = create_app(config_object=TutorialConfig, logging_mode="console")

    #: Read at request time, so overriding after creation is effective even if the instance config changed them.
    app.config["MAIL_SUPPRESS_SEND"] = True
    app.config["TEST_DATABASE"] = True

    expected = {"app": APP_DB, "sessions": SESSIONS_DB}
    with app.app_context():
        for bind, path in expected.items():
            actual = db.engines[bind].url.database
            if actual is None or Path(actual).resolve() != path.resolve():
                raise RuntimeError(
                    f"The '{bind}' database bind points to {actual}, not the tutorial database {path}. "
                    "instance/config.py is likely overriding SQLALCHEMY_BINDS. "
                    "Run the tutorial from a development checkout whose instance config does not set SQLALCHEMY_BINDS."
                )
    return app


class RemoteUserFromCookie:
    """
    WSGI middleware standing in for Apache LDAP authentication on the tutorial server.

    Sets the REMOTE_USER request header from the tutorial_user cookie (default DEFAULT_PERSONA),
    so the capture scripts can switch between demo users without restarting the server.
    Only demo users are accepted.
    """
    def __init__(self, wsgi_app, default=DEFAULT_PERSONA):
        self.wsgi_app = wsgi_app
        self.default = default
        self.allowed = {u["username"] for u in DEMO_USERS}

    def __call__(self, environ, start_response):
        from werkzeug.http import parse_cookie
        persona = parse_cookie(environ).get(PERSONA_COOKIE, self.default)
        if persona not in self.allowed:
            persona = self.default
        environ["HTTP_REMOTE_USER"] = persona
        return self.wsgi_app(environ, start_response)
