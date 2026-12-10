# Usint Tutorial Generation

These scripts generate an illustrated user tutorial by running the real application and taking screenshots with a script-driven browser.
Because the screenshots come from the current templates, regenerate the tutorial after any change to how a page looks.

## How it works

- **Separate databases.** The tutorial uses its own SQLite databases in `tutorial/data/`, not the test or production Usint databases. `tutorial/common.py:make_app` refuses to start if the instance `config.py` redirects a database bind elsewhere.
- **No emails.** `MAIL_SUPPRESS_SEND` is forced on, so notifications are printed to the console instead of sent.
- **Demo users.** The database contains only the fictional users in `tutorial/common.py` (`demo_usint`, `demo_acis`, `demo_arcops`, ...), so no real names appear in the screenshots. The browser chooses its user with the `tutorial_user` cookie, which `RemoteUserFromCookie` turns into the `REMOTE_USER` header that Apache LDAP normally provides. Later walkthroughs can switch users (for example to sign off as ACIS) without restarting the server.
- **Live OCAT data.** Observation values are read from the OCAT as usual, so run this on a machine with OCAT access and the `/home/cus/authorization` credentials.

## Usage

From the application root, with the web apps environment:

```
PY=/proj/sot/mta/envs/localhost_python_web_apps/bin/python

# 1. Build the tutorial database (demo users, parameters, recent revisions, TOO schedule)
$PY -m tutorial.seed --force

# 2. Run the Ocat Data Page walkthrough
$PY -m tutorial.capture_ocatdatapage
```

Output is written to `docs/ocatdatapage/`: one `stepNN.png` per step and an `index.html` page that shows the steps in order with explanations.

Reseed before each capture so the example revision is always `<obsid>.001`.

## Publishing (GitHub Pages)

The `docs/` folder is the tutorial site. GitHub Pages serves it when the repository's Pages source is set to **Deploy from a branch**, with the branch and the `/docs` folder selected.

- `docs/index.html` is the hand-written landing page. Add a card to it for each new walkthrough.
- `docs/<walkthrough>/` is generated. Commit it after regenerating. Do not edit it by hand, since the next capture replaces it.
- `docs/.nojekyll` makes Pages serve the files as they are, without Jekyll processing.

The tutorial cannot be regenerated in GitHub Actions, because it needs OCAT access and credentials that exist only on the internal network. Regenerate locally, check the screenshots, then commit and push.

**The site is public**, because the repository is public. Before committing, check the screenshots: they show real OCAT data for the example observation and the application's footer contact details.

### Options

- `seed.py --source-db PATH`: Usint database to copy the parameters table and recent revisions from (default `instance/test_usint.db`). It is opened read-only. Copied revisions are assigned to demo users and shifted to recent times.
- `seed.py --revisions N`: number of recent revisions to copy (default 40).
- `capture_ocatdatapage.py --obsid N`: example observation (default 32774). Choose an unobserved observation; observations are eventually observed, so this default will need updating.
- `capture_ocatdatapage.py --show-browser`: show the Chrome window while the script runs.

If a step fails, the script saves the browser's state to `docs/ocatdatapage/error.png`. Do not commit a failed run. Fix the problem and rerun.

## Requirements

- Google Chrome. Selenium Manager (`SE_MANAGER_PATH`, set in `tutorial/common.py`) finds a matching chromedriver and downloads it to `~/.cache/selenium` on the first run.
- Python packages: `selenium` (already in the web apps environment).

## Adding a walkthrough

Copy `capture_ocatdatapage.py` and write a new `walkthrough()` function. Each `rec.shot(title, body, highlight=[...], scroll_to=...)` call adds one step: the screenshot, an outline on the highlighted elements, and the step's explanation (HTML).
