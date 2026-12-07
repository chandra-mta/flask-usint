# Database

## Binds

The application connects to two SQLite database files through Flask-SQLAlchemy binds, defined by `SQLALCHEMY_BINDS` in `baseconfig.py` and overridden per installation in `instance/config.py` (see the `Instance config.py Example` section of `installation.md`).

| Bind key | Database file | Contents |
| --- | --- | --- |
| `app` | `usint.db` / `test_usint.db` | Usint revision tables. Every model in `cus_app/models.py` sets `__bind_key__ = "app"`. |
| `sessions` | `sessions.db` | Flask-Session server-side session table (`sessions`), selected by `SESSION_SQLALCHEMY_BIND_KEY`. |

There is intentionally no default database (`SQLALCHEMY_DATABASE_URI`), and `create_app()` refuses to start if one is set. This affects code that works with engines or table metadata directly, such as the CLI tools:
- Use `db.engines["app"]` (or `db.engines["sessions"]`). `db.engine` refers to the default database and raises `KeyError`.
- Use `db.metadatas["app"].sorted_tables`. Models with a bind key are registered in that bind's metadata, so `db.Model.metadata` (the default bind) contains no tables.
- ORM queries through `db.session` (e.g. `db.session.execute(select(Revision))`) are routed to the correct bind automatically. A raw `text()` statement has no model to route by, so execute it on an engine or a bind-specific connection instead.
- `db.create_all()` creates the tables of every bind.

Note that `db.session` is shared between both binds. Flask-Session commits `db.session` whenever it saves a server-side session, which also commits any pending Usint changes. The separate files reduce lock contention between session writes and revision writes, but do not separate their transactions.

## Pragma

The Usint SQLite revision database has certain PRAGMA settings to configure the database engine and connection behavior such that our database
works well with our web application needs. These fall into two categories: Persistent and Per-Connection.
Note that not all PRAGMA settings are edited from their defaults. This is a documentation of potentially impactful settings.

### Persistent:

These settings are stored in the database file itself and operate across all connections made to transact with the database.
As such, they are set by directly interacting with the target database file and running `sqlite3` commands.

https://www.sqlite.org/pragma.html

- `user_version`: This is a meta-data setting which should be incremented by the usint developer anytime there is a change to the database schema or settings.
    - https://www.sqlite.org/pragma.html#pragma_user_version

- `page_size`: 

###### WARNING
- `journal_mode`: Much of the online information for efficiently operating the rollback journal for database integrity suggests using the 'Write-Ahead log" option. However, this setting depends on having the database in operating being on the same host computer as the server. CXc uses almost exclusively a network filesystem for all systems and process, which is suspect for this setting due to requiring a shared memory location between hosts for this to operate.
    - https://www.sqlite.org/pragma.html#pragma_journal_mode
    - https://www.sqlite.org/wal.html

### Per-Connection:

The per-connection pragma settings are set anytime the application starts a connection with the SQLAlchemy engine, as located in the `cus_app/__init__.py` file.
The event listener is registered on every SQLAlchemy `Engine`, so these settings apply to both the `app` and `sessions` binds.

- `foreign_keys`: The foreign key constraint enforces referential integrity between two table columns by requiring a reference match in one table to match the primary key's in another table. This connects table entires such as the `revisions` table to their corresponding `signoffs` entry or their `requests` and `originals` entires.
    - `PRAGMA foreign_keys=ON;`
    - https://www.sqlite.org/pragma.html#pragma_foreign_keys
    - https://www.sqlite.org/foreignkeys.html

- `busy_timeout`: This is the number of milliseconds SQLite should wait for a database lock to clear before returning the SQLITE_BUSY sqlite error.
    - `PRAGMA busy_timeout=15000;`
    - https://www.sqlite.org/pragma.html#pragma_busy_timeout
    - This timeout is mirrored in the `baseconfig.py` timeout connection arguments. These are similar settings in application but do not apply to the exact same processing level. For consistency, they should be keep in sync.

- `synchronous`: controls how frequently the database engine flushes data to physical disk storage.
    - https://www.sqlite.org/pragma.html#pragma_synchronous

- `cache_size`: The cache size determines the maximum number of database disk pages to hold in memory at once per open database file. With a positive number being the setting used for number of database pages, and a negative number being the number of kibibytes.
    - `PRAGMA cache_size=-10000;`
    - https://www.sqlite.org/pragma.html#pragma_cache_size

## Schema

The usint.db database takes the following approach for formatting and documenting multiple different data types and multiple stages of parameter changes into a uniform table database. This approach closely mimics the design utilized in the original usint text files.

### Revision

#### Kinds

Every revision of an observation calls into one of four categories, the category in question recorded in the `kind` parameter of the revision entry.
- norm: A normal change to the observation parameters. This means that this revision entry will be linked to a set of original parameter values and a set of requested values.
- clone: a request to clone this observation. This is an atypical operation.
- remove: a request to remove the observation from the approved list. Given an obsid, the application will search for all corresponding revisions entries, and if the final revision is a `remove` request, then the observation is considered not approved.
- asis: a request to approve the observation. Given an obsid, the application will search for all corresponding revision entries, and if the final revision is an `asis` request, then the observation is considered approved. If no `asis` request is present for an obsid, then the default state of the observation is not approved.

### Original

To document the state of an observation in the ocat at the time of a `norm` revision. Every parameter of the ocat is fetched and written to the `originals` table with an individual `id`, a `revision_id` matching the corresponding `norm` revision of the parameter change request, the `parameter_id`, and the `value` of the parameter.

To save space and improve efficiency of the database entries, any parameter value that is `null` in the ocat at the time of a revision is not written to the `originals` table. Thus if we search for a specific parameter entry matching a specific revision in the originals table and do not find it, we know that the value is `null`.

### Request

The `requests` table builds off the `originals` table to define any parameter that is changed from the original state. It is also possible for a requested value to be `null`, which means that whatever `non-null` value for that parameter in the `originals` table should be cleared out from the `ocat`.
