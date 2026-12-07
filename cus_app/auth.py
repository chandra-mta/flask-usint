"""
This module compartmentalizes the Apache LDAP user authentication into the Flask login handler.
Note that no authentication measures, like password checking, occur in this module.
This only ties together the Apache web server authentication interface with the Flask User interface.
"""

import os
#from flask_login import current_user
from .extensions import login, db
from .models import User

def get_remote_username(req):
    """
    Return the Apache LDAP authenticated username for a request, or None if not found.
    Request environment is the Apache Web Server Context with LDAP authentication.
    OS environment is the server process environment (localhost testing user definition).
    Does not query the database, so it is safe to call inside SQLAlchemy session events (see audit.py).
    """
    return req.environ.get("HTTP_REMOTE_USER") or req.headers.get("Remote-User") or os.environ.get("REMOTE_USER")

def init_login():
    """
    Explicity register the authentication hooks with Flask-Login
    """
    @login.user_loader
    def load_user(id):
        """
        Session-based user loading.
        Flask-Login decorator for pairing a logged-in user to the Usint database.
        """
        return db.session.get(User,int(id))

    @login.request_loader
    def load_user_request(req):
        """
        Request-based user loading (Apache REMOTE_USER)
        """
        #: If already loaded via session, skip
        #if current_user.is_authenticated:
        #    return current_user
        username = get_remote_username(req)
        
        if not username:
            raise Exception("Username is None in both request and server environment")

        user = db.session.execute(
            db.select(User).where(User.username == username)
            ).scalar()
        return user