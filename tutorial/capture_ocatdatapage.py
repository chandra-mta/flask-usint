"""
**tutorial/capture_ocatdatapage.py**: Generate the Ocat Data Page tutorial.

Runs the Usint application against the tutorial database (see tutorial/seed.py), drives it with headless Chrome
through a complete parameter change request, and writes annotated screenshots and a tutorial page to
``docs/ocatdatapage/``, which GitHub Pages publishes.

The walkthrough, as demo user ``demo_usint``:

1. Enter an obsid on the Usint home page.
2. Review the Ocat Data Page.
3. Edit a parameter (Y detector offset) and add a comment explaining the change.
4. Choose the submission type and submit.
5. Check the requested changes on the confirmation page and finalize.
6. Find the new revision on the Target Parameter Status page and its parameter check page.

Observation values are read live from the OCAT, so this must run on a machine with OCAT access.
The revision is only written to the tutorial database, and notification emails are printed instead of sent.

Usage, from the application root::

    python -m tutorial.seed --force
    python -m tutorial.capture_ocatdatapage [--obsid 32774] [--show-browser]
"""
import argparse
import html
import os
import shutil
import sys
import threading
from datetime import datetime
from pathlib import Path

from tutorial.common import (DOCS_DIR, APP_DB, SELENIUM_MANAGER, PERSONA_COOKIE, DEFAULT_PERSONA,
                             RemoteUserFromCookie, make_app)

DEFAULT_OBSID = 32774
WINDOW = (1280, 1000)
#: Outline applied to elements the reader should look at.
HIGHLIGHT_STYLE = "outline: 4px solid #ff6a00; outline-offset: 3px; border-radius: 3px;"


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
class TutorialServer:
    """
    Serve the tutorial application from a background thread on a free local port.
    """
    def __init__(self, app):
        from werkzeug.serving import make_server
        app.wsgi_app = RemoteUserFromCookie(app.wsgi_app)
        self.server = make_server("127.0.0.1", 0, app, threaded=True)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()


# ---------------------------------------------------------------------------
# Browser helpers
# ---------------------------------------------------------------------------
class Recorder:
    """
    Drive the browser and record tutorial steps (screenshot + caption).
    """
    def __init__(self, driver, out_dir):
        self.driver = driver
        self.out_dir = out_dir
        self.steps = []

    def find(self, by, value):
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        return WebDriverWait(self.driver, 30).until(EC.presence_of_element_located((by, value)))

    def scroll_to(self, element, offset=120):
        """Scroll so the element sits near the top of the viewport, leaving a little context above it."""
        #: behavior 'instant' overrides Bootstrap's smooth scrolling, which would otherwise still be animating at screenshot time.
        self.driver.execute_script(
            "window.scrollTo({top: arguments[0].getBoundingClientRect().top + window.scrollY - arguments[1], behavior: 'instant'});",
            element, offset)

    def shot(self, title, body, highlight=(), scroll_to=None, offset=120, top=False):
        """
        Save a viewport screenshot as the next tutorial step.

        :param highlight: Elements outlined in the screenshot.
        :param scroll_to: Element brought near the top of the viewport first.
        :param top: Scroll to the top of the page first.
        """
        if top:
            self.driver.execute_script("window.scrollTo({top: 0, behavior: 'instant'});")
        elif scroll_to is not None:
            self.scroll_to(scroll_to, offset)
        saved = []
        for el in highlight:
            saved.append(el.get_attribute("style") or "")
            self.driver.execute_script("arguments[0].setAttribute('style', arguments[0].getAttribute('style') + ';' + arguments[1]);",
                                       el, HIGHLIGHT_STYLE)
        number = len(self.steps) + 1
        filename = f"step{number:02d}.png"
        self.driver.save_screenshot(str(self.out_dir / filename))
        for el, style in zip(highlight, saved):
            self.driver.execute_script("arguments[0].setAttribute('style', arguments[1]);", el, style)
        self.steps.append({"number": number, "title": title, "body": body, "image": filename})
        print(f"  step {number:2d}: {title}")


def make_driver(show_browser=False):
    from selenium import webdriver
    os.environ.setdefault("SE_MANAGER_PATH", SELENIUM_MANAGER)
    options = webdriver.ChromeOptions()
    if not show_browser:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument(f"--window-size={WINDOW[0]},{WINDOW[1]}")
    options.add_argument("--hide-scrollbars")
    driver = webdriver.Chrome(options=options)
    driver.set_window_size(*WINDOW)
    return driver


# ---------------------------------------------------------------------------
# Walkthrough
# ---------------------------------------------------------------------------
def walkthrough(rec, base_url, obsid):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    d = rec.driver

    # --- Log in as the demo persona (stands in for the Apache LDAP login).
    d.get(base_url + "/")
    d.add_cookie({"name": PERSONA_COOKIE, "value": DEFAULT_PERSONA})
    d.get(base_url + "/")

    # --- Home page: enter the obsid.
    obsid_input = rec.find(By.ID, "obsid")
    obsid_input.send_keys(str(obsid))
    submit = d.find_element(By.NAME, "ocat_page")
    rec.shot(
        "Open the Ocat Data Page from the Usint home page",
        "<p>On the Usint home page, type the ObsID into the <b>Ocat Data Page</b> box and click <b>Submit</b>. "
        "The Ocat Data Page for that observation opens in a new window.</p>"
        "<p>The header of every page shows the user you are signed in as and your groups.</p>",
        highlight=[obsid_input, submit], scroll_to=obsid_input, offset=350)

    main_window = d.current_window_handle
    submit.click()
    WebDriverWait(d, 30).until(lambda drv: len(drv.window_handles) > 1)
    d.switch_to.window([h for h in d.window_handles if h != main_window][0])
    # Reading the observation from the OCAT can take several seconds.
    gen_param = rec.find(By.ID, "gen_param")

    # --- Ocat Data Page overview.
    rec.shot(
        "Review the observation",
        "<p>The top of the Ocat Data Page shows any warnings about the observation in red, for example if it is "
        "on the active OR list or already has open revisions. Read these before editing.</p>"
        "<p>The links at the top open the parameter help pages, the DSS, ROSAT, and RASS images of the field, "
        "and the ChaSeR sequence summary with roll, pitch, and visibility plots. "
        "<b>Refresh</b> discards your edits and reloads the current values from the OCAT.</p>",
        top=True)

    rec.shot(
        "General parameters",
        "<p>The page is grouped into sections: General, Dither, Time Constraints, Roll Constraints, Other Constraints, "
        "the instrument sections (HRC or ACIS, and ACIS Window Constraints), TOO parameters, and Comments and Remarks. "
        "Each section heading has a <b>(Help)</b> link describing its parameters.</p>"
        "<p>Values shown as plain text cannot be changed here. Values in input boxes or drop-down lists can.</p>",
        highlight=[gen_param], scroll_to=gen_param, offset=20)

    # --- Edit a parameter.
    y_offset = d.find_element(By.ID, "y_det_offset")
    current = y_offset.get_attribute("value") or ""
    try:
        new_value = "1.0" if abs(float(current) - 0.5) < 1e-6 else "0.5"
    except ValueError:
        new_value = "0.5"
    y_offset.clear()
    y_offset.send_keys(new_value)
    z_offset = d.find_element(By.ID, "z_det_offset")
    rec.shot(
        "Edit a parameter",
        f"<p>Change the values you need. In this example, the <b>Y detector offset</b> is changed from "
        f"<code>{html.escape(current) or 'blank'}</code> to <code>{new_value}</code> arcmin.</p>"
        "<p>Nothing is saved yet: you will review every change on the next page before it is submitted. "
        "For the RA/Dec and dither fields, use the <b>Convert</b> buttons to check the converted values before submitting.</p>",
        highlight=[y_offset], scroll_to=z_offset, offset=300)

    # --- Comments.
    comments = d.find_element(By.ID, "comments")
    comment_text = "Tutorial example: offset requested by the PI to keep the source off a node boundary."
    d.execute_script("arguments[0].value = arguments[0].value ? arguments[0].value + '\\n' + arguments[1] : arguments[1];",
                     comments, comment_text)
    remarks = d.find_element(By.ID, "remarks")
    rec.shot(
        "Explain the change in the comments",
        "<p>Add a note to <b>Comments</b> saying why the change was made. Comments are kept as the record of the revision, "
        "and are where CDO approvals and special instructions for ArcOps belong.</p>"
        "<p>Use <b>Remarks</b> only for remarks about constraints and actions or considerations that apply to the observation itself.</p>",
        highlight=[comments], scroll_to=remarks, offset=200)

    # --- Options and submit.
    options_h2 = d.find_element(By.XPATH, "//h2[normalize-space()='Options']")
    norm_radio = d.find_element(By.ID, "submit_choice-0")
    if not norm_radio.is_selected():
        norm_radio.click()
    multiobsid = d.find_element(By.ID, "multiobsid")
    submit_buttons = d.find_elements(By.CSS_SELECTOR, "input[name='submit']")
    submit_btn = submit_buttons[-1]
    rec.shot(
        "Choose the kind of request and submit",
        "<p>Under <b>Options</b>, choose what you are requesting:</p><ul>"
        "<li><b>Normal Change</b>: any parameter change, as in this example.</li>"
        "<li><b>Observation is Approved for flight</b>: add the ObsID to the approved list, nothing else.</li>"
        "<li><b>ObsID no longer ready to go</b>: remove the ObsID from the approved list, nothing else.</li>"
        "<li><b>Split this ObsID</b>: request a split. Explain why in the comments, or the request cannot be finalized.</li></ul>"
        "<p>To apply the same changes to other observations, list their ObsIDs in the box below the options. "
        "Then click <b>Submit</b>.</p>",
        highlight=[norm_radio, multiobsid, submit_btn], scroll_to=options_h2, offset=20)
    submit_btn.click()

    # --- Confirmation page.
    finalize = rec.find(By.ID, "finalize")
    #: A changed parameter is a red label cell followed by its original and requested value cells.
    changed = []
    for label in d.find_elements(By.XPATH, "//th[span[@style='color:red;']]"):
        changed.append(label)
        changed.extend(label.find_elements(By.XPATH, "following-sibling::td[position() <= 2]"))
    rec.shot(
        "Check the requested changes",
        "<p>The confirmation page lists every parameter with its original value and the requested value. "
        "Changed parameters are shown in <span style='color:red'>red</span>; check that only the parameters you meant "
        "to change are red and that the requested values are correct. Messages in large red text above the table "
        "warn about values that need attention.</p>"
        "<p>If something is wrong, click <b>Previous Page</b> to go back and edit. Your edits are kept.</p>",
        highlight=[finalize] + changed, top=True)

    comments_h3 = d.find_element(By.XPATH, "//h3[normalize-space()='Comments']")
    comments_div = comments_h3.find_element(By.XPATH, "following-sibling::div[1]")
    finalize_bottom = d.find_elements(By.NAME, "finalize")[-1]
    rec.shot(
        "Check the comments and finalize",
        "<p>At the bottom of the page, the remarks and comments are shown with their original and new text. "
        "When everything is correct, click <b>Finalize</b>. Until then, nothing has been submitted.</p>",
        highlight=[comments_div, finalize_bottom], scroll_to=comments_h3, offset=200)
    rec.scroll_to(finalize_bottom, offset=300)
    finalize_bottom.click()

    # --- Finalize page.
    rec.find(By.XPATH, "//strong[contains(., 'has been submitted')]")
    rec.shot(
        "The request is submitted",
        "<p>After <b>Finalize</b>, the revision is recorded and a parameter change email is sent to you, with copies to the "
        "groups whose signoff is needed (ArcOps for general parameters, and ACIS or HRC for instrument changes). "
        "Make sure you receive it.</p>"
        "<p>Changes can take up to 48 hours to appear in the OCAT.</p>",
        top=True)

    # --- Target Parameter Status page.
    d.get(base_url + "/orupdate/")
    #: The first cell of each row links the obsid.revision (underlined) to its parameter check page.
    link = rec.find(By.XPATH, f"//tr/th//u[starts-with(normalize-space(.), '{obsid}.')]")
    row = link.find_element(By.XPATH, "./ancestor::tr[1]")
    obsidrev = link.text.strip()
    rec.shot(
        "Follow the signoffs on the Target Parameter Status page",
        "<p>Open <b>ObsID update verification</b> (Target Parameter Status) from the home page. Your revision is listed as "
        "<code>obsid.revision</code> with one column per signoff. Each group signs off its column; "
        "the USINT column is signed last, and <b>Signoff &amp; Approve</b> also adds the ObsID to the approved list.</p>"
        "<p>Pending signoffs are shown as buttons. <i>Not Required</i> means that group does not need to review this change.</p>",
        highlight=[row], scroll_to=row, offset=250)

    # --- Parameter check page.
    d.get(f"{base_url}/chkupdata/{obsidrev}")
    rec.find(By.TAG_NAME, "table")
    rec.shot(
        "Review a submitted revision",
        f"<p>Each revision has a parameter check page (here <code>{html.escape(obsidrev)}</code>), linked from the status page "
        "and from the notification email. It shows the signoff status and the original and requested values of the revision.</p>",
        top=True)
    return obsidrev


# ---------------------------------------------------------------------------
# Output page
# ---------------------------------------------------------------------------
PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Usint Tutorial: Ocat Data Page</title>
<style>
  :root {{ --fg:#1d1d1f; --muted:#5f6368; --bg:#ffffff; --card:#f6f7f9; --accent:#ff6a00; --border:#dadce0; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --fg:#e8eaed; --muted:#9aa0a6; --bg:#18191b; --card:#232427; --border:#3c4043; }}
  }}
  body {{ margin:0; background:var(--bg); color:var(--fg); font:16px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }}
  main {{ max-width: 1000px; margin: 0 auto; padding: 32px 16px 64px; }}
  h1 {{ margin: 0 0 4px; font-size: 1.9rem; }}
  .meta {{ color: var(--muted); margin-bottom: 24px; font-size: .9rem; }}
  nav ol {{ padding-left: 1.3em; columns: 2; column-gap: 32px; }}
  nav li {{ margin: 2px 0; }}
  a {{ color: inherit; }}
  section {{ margin-top: 40px; padding-top: 8px; border-top: 1px solid var(--border); }}
  h2 {{ font-size: 1.3rem; margin: 16px 0 8px; }}
  .num {{ display:inline-block; min-width: 1.8em; height: 1.8em; line-height: 1.8em; text-align:center; border-radius: 50%;
          background: var(--accent); color: #fff; font-size: .9rem; margin-right: 8px; }}
  figure {{ margin: 16px 0 0; }}
  figure img {{ width: 100%; height: auto; border: 1px solid var(--border); border-radius: 6px; display: block; }}
  code {{ background: var(--card); padding: 1px 5px; border-radius: 4px; }}
  .note {{ background: var(--card); border-left: 4px solid var(--accent); padding: 12px 16px; border-radius: 4px; }}
  .back {{ margin: 0 0 16px; font-size: .9rem; }}
  @media (max-width: 640px) {{ nav ol {{ columns: 1; }} }}
</style>
</head>
<body>
<main>
<p class="back"><a href="../index.html">&larr; All Usint tutorials</a></p>
<h1>Submitting a parameter change on the Ocat Data Page</h1>
<div class="meta">Generated {generated} from Usint version {version}. Example observation: ObsID {obsid}.</div>
<p class="note">Highlighted outlines in the screenshots mark what to look at or click in each step.
The screenshots were taken on the test version of the site as a demo user, so the user names and revision history differ from the live site.</p>
<nav><ol>
{toc}
</ol></nav>
{sections}
</main>
</body>
</html>
"""


def write_page(out_dir, steps, obsid, version):
    toc = "\n".join(f'<li><a href="#step{s["number"]}">{html.escape(s["title"])}</a></li>' for s in steps)
    sections = "\n".join(
        f'<section id="step{s["number"]}">\n<h2><span class="num">{s["number"]}</span>{html.escape(s["title"])}</h2>\n'
        f'{s["body"]}\n<figure><img src="{s["image"]}" alt="Step {s["number"]}: {html.escape(s["title"])}" loading="lazy"></figure>\n</section>'
        for s in steps)
    page = PAGE_TEMPLATE.format(generated=datetime.now().strftime("%Y-%m-%d %H:%M"), version=html.escape(version),
                                obsid=obsid, toc=toc, sections=sections)
    path = out_dir / "index.html"
    path.write_text(page)
    return path


# ---------------------------------------------------------------------------
def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--obsid", type=int, default=DEFAULT_OBSID,
                        help=f"Unobserved ObsID to use as the example (default {DEFAULT_OBSID}).")
    parser.add_argument("--out", type=Path, default=DOCS_DIR / "ocatdatapage",
                        help="Output directory (default docs/ocatdatapage, published by GitHub Pages).")
    parser.add_argument("--show-browser", action="store_true", help="Run Chrome with a visible window.")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if not APP_DB.exists():
        print("No tutorial database. Run `python -m tutorial.seed` first.", file=sys.stderr)
        return 1
    if args.out.exists():
        shutil.rmtree(args.out)
    args.out.mkdir(parents=True)

    app = make_app()
    version = app.config.get("APP_VERSION", "unknown")
    if version == "unknown":
        version_conf = Path(app.root_path).parent / "version.conf"
        if version_conf.exists():
            #: Format: VERSION=x.y.z
            version = version_conf.read_text().strip().split("=")[-1]

    print(f"Capturing the Ocat Data Page tutorial for ObsID {args.obsid}")
    with TutorialServer(app) as server:
        driver = make_driver(args.show_browser)
        rec = Recorder(driver, args.out)
        try:
            walkthrough(rec, server.url, args.obsid)
        except Exception:
            #: Keep a screenshot of the failure for debugging.
            driver.save_screenshot(str(args.out / "error.png"))
            print(f"Failed at step {len(rec.steps) + 1}; see {args.out / 'error.png'}", file=sys.stderr)
            raise
        finally:
            driver.quit()

    page = write_page(args.out, rec.steps, args.obsid, version)
    print(f"Tutorial written to {page}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
