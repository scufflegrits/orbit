"""Browser checks for the feature batches of 2026-11-19 and -20 (F01–F26; there is no F05).

Run with: /home/sysadmin/.venv/bin/python tests/features.py [--only NAME]
   or, in a remote browser such as Edge on the Windows VM:
       python tests/features.py --write-fixture DIR --target http://127.0.0.1:PORT
       python tests/features.py --cdp http://127.0.0.1:9333 --url file:///C:/path/index.html --target ...

Locally it runs in Chromium in file mode and through serve.py's handler (with
--team), against a synthetic map whose web links point at a small local test
site (good and missing pages) for the link check.
"""

import argparse
import base64
import json
import sys
import tempfile
import urllib.error
import urllib.request
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from drag_drop import drag_to, press_and_start, pt, system_moon, tray_row
from helpers import ARTIFACTS, ROOT, QuietHandler, check, download_json, saved_map, upload_json, write_fixture

sys.path.insert(0, str(ROOT))
import serve  # noqa: E402

VIEW = {"width": 1920, "height": 1080}
PROFILE = "full address:s:lab-box-server4:3390\r\nscreen mode id:i:1\r\ndesktopwidth:i:1280\r\n"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def make_map(target):
    """The personal map. Web links on `target` answer; /missing is a 404."""
    return {"groups": [
        {"id": "alpha", "name": "Alpha", "description": "First sun", "color": "#79d9f8", "links": [
            {"name": "Docs Portal", "url": f"{target}/ok/", "tags": ["docs", "prod"], "moons": [
                {"name": "Guide", "url": f"{target}/ok/guide.html", "tags": ["docs"]},
                {"name": "Broken Page", "url": f"{target}/missing"},
            ]},
            {"name": "Status", "url": "https://status.example.test/", "moons": [
                {"name": "Status History", "url": "https://status.example.test/history"},
            ]},
            {"name": "Lab Box", "type": "rdp", "host": "lab-box", "moons": [
                {"name": "lab-box-server3", "type": "rdp", "host": "lab-box-server3"},
                {"name": "lab-box-server4", "type": "rdp", "host": "lab-box-server4:3390", "rdpProfile": PROFILE},
            ]},
        ]},
        {"id": "beta", "name": "Beta", "description": "Second sun", "color": "#c49bff", "links": [
            {"name": "Docs Mirror", "url": f"{target}/ok", "moons": []},
            {"name": "Wiki", "url": "https://wiki.example.test/", "moons": []},
        ]},
    ]}


TEAM = {"groups": [{"id": "ops", "name": "Ops", "description": "Team sun", "color": "#ffad6e", "links": [
    {"name": "Runbook", "url": "https://runbook.example.test/", "moons": [
        {"name": "Pager", "url": "https://pager.example.test/"}]},
]}]}

BOOKMARKS = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><H3 PERSONAL_TOOLBAR_FOLDER="true">Bookmarks bar</H3>
    <DL><p>
        <DT><H3>Work Stuff</H3>
        <DL><p>
            <DT><A HREF="https://tracker.example.test/">Tracker</A>
            <DT><A HREF="javascript:alert(1)">Bookmarklet</A>
            <DT><H3>Reports</H3>
            <DL><p>
                <DT><A HREF="https://reports.example.test/">Reports home</A>
                <DT><A HREF="https://reports.example.test/q3">Q3</A>
            </DL><p>
        </DL><p>
        <DT><A HREF="https://news.example.test/">News</A>
    </DL><p>
    <DT><A HREF="https://loose.example.test/">Loose link</A>
</DL><p>
"""


class Ctx:
    """What every check needs: the page, the Orbit URL, and the run mode."""

    def __init__(self, page, url, mode, target, server_mode):
        self.page, self.url, self.mode, self.target, self.server_mode = page, url, mode, target, server_mode
        self.data = make_map(target)


def fresh(ctx, hash_=""):
    page = ctx.page
    page.goto(ctx.url.split("#")[0], wait_until="load")
    page.evaluate("localStorage.clear()")
    page.goto(ctx.url.split("#")[0] + hash_, wait_until="load")
    page.reload(wait_until="load")
    page.locator(".home-hub, .detail-heading, .galaxy-list").first.wait_for()


def stored(page):
    text = saved_map(page)
    return json.loads(text)["groups"] if text else None


def popups(page, action, expect=0):
    """Run `action` and return the URLs of the tabs it opened.

    With `expect`, wait up to 5 s for that many tabs before the usual 700 ms
    settle (which catches extra tabs), so a slow browser isn't read as no tab.
    """
    opened = []

    def collect(tab):
        opened.append(tab)
    page.context.on("page", collect)
    action()
    for _ in range(50):
        if len(opened) >= expect:
            break
        page.wait_for_timeout(100)
    page.wait_for_timeout(700)
    page.context.remove_listener("page", collect)
    urls = []
    for tab in opened:
        try:
            tab.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:  # noqa: BLE001 - a blocked or failed load still counts as opened
            pass
        # A new tab can report about:blank until its navigation starts.
        for _ in range(50):
            if tab.url != "about:blank":
                break
            page.wait_for_timeout(100)
        urls.append(tab.url)
        tab.close()
    return urls


def open_editor(page):
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    page.get_by_role("button", name="Edit links").click()
    page.locator(".editor-tree").wait_for()


def tree(page, cls, text):
    return page.locator(f".editor-tree .{cls}").filter(has_text=text).first


def close_menu(page):
    if page.locator("#menu-overlay").is_visible():
        page.locator("#menu-close").click()


def search(page, text):
    page.locator("#quick-find").fill(text)
    page.wait_for_timeout(120)
    return page.locator(".find-item strong").all_inner_texts()


# ---- F01 Recent and favorites ----------------------------------------------

def f01_recent_favorites(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    check(page.locator(".quick-bar").count() == 0, f"{mode}: no quick bar before anything is opened")
    search(page, "docs portal")
    urls = popups(page, lambda: page.locator("a.find-item").filter(has_text="Docs Portal").first.click(), expect=1)
    check(urls and urls[0].rstrip("/").endswith("/ok"), f"{mode}: the result opened ({urls})")
    search(page, "guide")
    page.locator(".find-row").filter(has_text="Guide").locator(".favorite-toggle").click()
    check(stored(page)[0]["links"][0]["moons"][0].get("favorite") is True, f"{mode}: the favorite is saved on the moon")
    search(page, "")
    rows = {row.locator(".quick-label").inner_text(): row.locator(".quick-chip").all_inner_texts()
            for row in page.locator(".quick-row").all()}
    check(rows == {"Favorites": ["Guide"], "Recent": ["Docs Portal"]}, f"{mode}: the quick bar shows them ({rows})")
    page.reload(wait_until="load")
    page.locator(".quick-chip").first.wait_for()
    check(page.locator(".quick-chip").count() == 2, f"{mode}: favorites and recent survive a reload")
    # A chip opens its link and moves to the front of Recent.
    urls = popups(page, lambda: page.locator(".quick-chip").filter(has_text="Guide").click(), expect=1)
    check(urls and urls[0].endswith("/ok/guide.html"), f"{mode}: a chip opens its link")
    check(page.locator(".quick-row").nth(1).locator(".quick-chip").all_inner_texts() == ["Guide", "Docs Portal"],
          f"{mode}: the opened link is first in Recent")
    # In Edit mode a chip opens Edit links on that item instead.
    page.locator("#edit-toggle").click()
    urls = popups(page, lambda: page.locator(".quick-chip").first.click())
    check(not urls and "Edit Guide" in page.locator(".editor-pane").inner_text(),
          f"{mode}: in Edit mode a chip opens Edit links ({urls})")
    close_menu(page)
    page.locator("#edit-toggle").click()
    # Settings: hide the bar, and clear Recent.
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    page.get_by_role("button", name="Clear recent links").click()
    page.get_by_label("Show favorites and recent", exact=True).uncheck()
    close_menu(page)
    check(page.locator(".quick-bar").count() == 0, f"{mode}: the setting hides the quick bar")
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    page.get_by_label("Show favorites and recent", exact=True).check()
    close_menu(page)
    check(page.locator(".quick-row").all_inner_texts() and page.locator(".quick-label").all_inner_texts() == ["Favorites"],
          f"{mode}: Clear recent leaves only Favorites")
    print(f"PASS F01 recent and favorites ({mode})")


# ---- F02 Open all ----------------------------------------------------------

def f02_open_all(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx, "#group/alpha")
    row = page.locator(".open-all-row")
    check(row.locator("button").all_inner_texts() == ["Docs Portal + 2 moons", "Status + 1 moon", "Lab Box + 2 moons"],
          f"{mode}: one Open all button per planet with moons")
    # Playwright's Chromium allows every tab; Edge's pop-up blocker allows the
    # first and blocks the rest. Either way the notice must say what happened.
    def opened_or_reported(urls, total, name):
        notice = page.locator("#open-all-notice").inner_text()
        if len(urls) == total:
            return notice == f"Opened {total} tabs for {name}."
        blocked = total - len(urls)
        return f"blocked {blocked} tab{'s' if blocked != 1 else ''}" in notice and "Allow pop-ups" in notice
    urls = popups(page, lambda: row.get_by_role("button", name="Docs Portal + 2 moons").click(), expect=1)
    check(urls and urls[0].rstrip("/").endswith("/ok") and opened_or_reported(urls, 3, "Docs Portal"),
          f"{mode}: the planet and its moons open, or blocked tabs are reported ({urls})")
    # Shift+click a planet does the same.
    urls = popups(page, lambda: page.locator('.detail-satellite[data-planet="1"]').click(modifiers=["Shift"]), expect=1)
    check(urls and urls[0].rstrip("/") == "https://status.example.test" and opened_or_reported(urls, 2, "Status"),
          f"{mode}: Shift+click opens a planet with its moons ({urls})")
    # Remote Desktop links are left out.
    urls = popups(page, lambda: row.get_by_role("button", name="Lab Box + 2 moons").click())
    check(not urls and "has no website links" in page.locator("#open-all-notice").inner_text()
          and "3 Remote Desktop links left out" in page.locator("#open-all-notice").inner_text(),
          f"{mode}: Remote Desktop links are left out ({urls})")
    # A blocked pop-up is reported with how to allow them.
    page.evaluate("window.open = () => null")
    row.get_by_role("button", name="Docs Portal + 2 moons").click()
    notice = page.locator("#open-all-notice").inner_text()
    check("blocked 3 tabs" in notice and "Allow pop-ups" in notice, f"{mode}: blocked tabs are reported ({notice})")
    # Declining the question opens nothing.
    page.reload(wait_until="load")
    page.locator(".open-all-row").wait_for()
    DISMISS_NEXT.add(page)
    urls = popups(page, lambda: page.get_by_role("button", name="Docs Portal + 2 moons").click())
    check(not urls, f"{mode}: Cancel opens nothing")
    print(f"PASS F02 open all ({mode})")


# ---- F03 Smarter Quick find -------------------------------------------------

def f03_search(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    check(search(page, "lab box s3")[:1] == ["lab-box-server3"], f"{mode}: a short form finds lab-box-server3")
    names = search(page, "status.example")
    check(names[:1] == ["Status"] and "Address: status.example.test" in page.locator(".find-why").first.inner_text(),
          f"{mode}: an address matches and says why ({names})")
    check(sorted(search(page, "#docs")) == ["Docs Portal", "Guide"], f"{mode}: #docs keeps only tagged links")
    check(sorted(search(page, "tag:prod")) == ["Docs Portal"], f"{mode}: tag:prod works too")
    check(page.locator(".find-item .tag-chip").all_inner_texts() == ["#docs", "#prod"], f"{mode}: results show their tags")
    check(search(page, "docs protal")[:1] == ["Docs Portal"], f"{mode}: a typo still finds Docs Portal")
    check(search(page, "alpha") == ["Alpha"], f"{mode}: a sun's name does not list everything inside it")
    check(search(page, "alpha guide") == ["Guide"], f"{mode}: a sun's name narrows another word")
    check(search(page, "wiki")[:1] == ["Wiki"] and "Docs Portal" not in search(page, "wiki"),
          f"{mode}: unrelated links stay out")
    check(page.locator(".find-empty").count() == 0 and search(page, "zzzz-none") == [] and
          "#tag" in page.locator(".find-empty").inner_text(), f"{mode}: no results explains the options")
    save_map_js(page, "next[1].links[1].note = 'Alpha'")
    check(search(page, "alpha") == ["Alpha", "Status"], f"{mode}: a direct note match survives the higher-ranked path")
    page.keyboard.press("Control+k")
    page.locator(".palette-input").fill("alpha")
    check("Status" in page.locator(".palette-option strong").all_inner_texts(), f"{mode}: the palette also includes the note match")
    page.keyboard.press("Escape")
    print(f"PASS F03 smarter Quick find ({mode})")


# ---- F04 Command palette -----------------------------------------------------

def f04_palette(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    page.locator(".home-hub").first.focus()
    page.keyboard.press("Control+k")
    palette = page.locator(".palette")
    check(palette.is_visible() and page.evaluate("document.activeElement.classList.contains('palette-input')"),
          f"{mode}: Ctrl+K opens the palette with focus in it")
    page.keyboard.type("guide")
    options = page.locator(".palette-option strong").all_inner_texts()
    check(options[:1] == ["Guide"], f"{mode}: the palette finds a moon ({options})")
    urls = popups(page, lambda: page.keyboard.press("Enter"), expect=1)
    check(urls and urls[0].endswith("/ok/guide.html") and not palette.count(), f"{mode}: Enter opens it and closes ({urls})")
    page.keyboard.press("Control+k")
    page.keyboard.type("docs portal")
    labels = page.locator(".palette-option strong").all_inner_texts()
    check("Open all: Docs Portal + 2 moons" in labels, f"{mode}: Open all is offered for a planet ({labels})")
    page.keyboard.press("ArrowDown")
    check(page.locator('.palette-option[aria-selected="true"] strong').inner_text() == labels[1],
          f"{mode}: arrows move the selection")
    page.keyboard.press("Escape")
    check(page.locator(".palette").count() == 0 and page.evaluate("document.activeElement.classList.contains('home-hub')"),
          f"{mode}: Escape closes it and returns focus")
    page.keyboard.press("Control+k")
    page.keyboard.type("turn on edit")
    page.keyboard.press("Enter")
    check(page.locator("#edit-toggle").get_attribute("aria-pressed") == "true", f"{mode}: a command turns Edit mode on")
    page.keyboard.press("Control+k")
    page.keyboard.type("guide")
    urls = popups(page, lambda: page.keyboard.press("Enter"))
    check(not urls and "Edit Guide" in page.locator(".editor-pane").inner_text(),
          f"{mode}: in Edit mode a result opens Edit links")
    # The palette does not open over the menu, and Escape closes the menu.
    page.keyboard.press("Control+k")
    check(page.locator(".palette").count() == 0, f"{mode}: Ctrl+K does nothing while the menu is open")
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    page.keyboard.type("lab box")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    check("lab-box" in page.locator(".editor-pane").inner_text() or page.locator(".editor-pane").count() == 1,
          f"{mode}: a Remote Desktop result in Edit mode opens Edit links")
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    check(page.locator("#edit-toggle").get_attribute("aria-pressed") == "false", f"{mode}: Escape layers still work")
    print(f"PASS F04 command palette ({mode})")


# ---- F06 Bulk Remote Desktop settings -------------------------------------------

def f06_bulk_rdp(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    tree(page, "editor-tree-planet", "Lab Box").click()
    page.get_by_role("button", name="Apply RDP settings to moons").click()
    page.get_by_label("Settings from", exact=True).select_option(label="lab-box-server4’s imported settings")
    settings = page.locator(".rdp-bulk-settings li").all_inner_texts()
    check(settings == ["screen mode id:i:1", "desktopwidth:i:1280"], f"{mode}: the settings are listed ({settings})")
    check(page.locator(".editor-check input").count() == 3, f"{mode}: the planet and both moons can be chosen")
    page.get_by_role("button", name="Apply to selected links").click()
    lab = stored(page)[0]["links"][2]
    for item in (lab, *lab["moons"]):
        rows = item["rdpProfile"].split("\r\n")
        check(rows[0] == f"full address:s:{item['host']}" and "desktopwidth:i:1280" in rows,
              f"{mode}: {item['name']} gets the settings with its own computer")
    # Clearing from the planet only.
    page.get_by_role("button", name="Apply RDP settings to moons").click()
    checks = page.locator(".editor-check input")
    checks.nth(1).uncheck()
    checks.nth(2).uncheck()
    page.get_by_role("button", name="Clear imported settings").click()
    lab = stored(page)[0]["links"][2]
    check("rdpProfile" not in lab and all("rdpProfile" in moon for moon in lab["moons"]),
          f"{mode}: Clear removes settings only from the chosen links")
    # A file with a password: the password is never kept.
    page.get_by_role("button", name="Apply RDP settings to moons").click()
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Choose .rdp file").click()
    chooser.value.set_files({"name": "team.rdp", "mimeType": "application/x-rdp",
                             "buffer": b"full address:s:other\r\nsession bpp:i:24\r\npassword 51:b:SECRET\r\n"})
    page.locator(".rdp-bulk-settings li").first.wait_for()
    check(page.locator(".rdp-bulk-preview").inner_text().count("sensitive setting") == 1, f"{mode}: excluded settings are reported")
    page.get_by_role("button", name="Apply to selected links").click()
    check("SECRET" not in json.dumps(stored(page)) and "session bpp:i:24" in stored(page)[0]["links"][2]["rdpProfile"],
          f"{mode}: settings from a file apply without its password")
    close_menu(page)
    print(f"PASS F06 bulk Remote Desktop settings ({mode})")


# ---- F07 Tags ------------------------------------------------------------------

def f07_tags(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    tree(page, "editor-tree-planet", "Status").click()
    page.get_by_label("Tags", exact=True).fill("bad_tag!")
    page.get_by_role("button", name="Save planet").click()
    check("invalid tag" in page.locator(".editor-error").inner_text(), f"{mode}: an invalid tag is refused")
    page.get_by_label("Tags", exact=True).fill("Ops, public, ops")
    page.get_by_role("button", name="Save planet").click()
    check(stored(page)[0]["links"][1]["tags"] == ["ops", "public"], f"{mode}: tags are saved lowercase without repeats")
    check("#ops" in tree(page, "editor-tree-planet", "Status").inner_text(), f"{mode}: the tree shows tags")
    page.locator(".editor-header .editor-back").click()
    page.locator(".editor-header .editor-back").click()
    buttons = page.locator(".tag-button").all_inner_texts()
    check(buttons[:1] == ["#docs · 2"] and "#ops · 1" in buttons, f"{mode}: the start screen lists tags ({buttons})")
    page.locator(".tag-button").filter(has_text="#ops").click()
    page.locator(".find-results").wait_for()
    check(page.locator("#quick-find").input_value() == "#ops" and
          page.locator(".find-item strong").all_inner_texts() == ["Status"], f"{mode}: a tag button runs that search")
    print(f"PASS F07 tags ({mode})")


# ---- F08 Broken-link check -----------------------------------------------------

def f08_link_check(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    button = page.get_by_role("button", name="Check links")
    if not ctx.server_mode:
        button.hover()
        tooltip = page.get_by_role("tooltip")
        tooltip.wait_for()
        check(button.is_disabled() and "python3 serve.py" in tooltip.inner_text(), f"{mode}: file mode explains serve.py")
        close_menu(page)
        print(f"PASS F08 link check explains serve.py ({mode})")
        return
    button.click()
    page.get_by_role("button", name="Start check").click()
    page.wait_for_function("document.querySelector('.link-check-status').textContent.startsWith('Checked ') && !document.querySelector('.link-check-status').textContent.includes('…')", timeout=60000)
    failures = [name.strip() for name in page.locator(".link-check-failure strong").all_inner_texts()]
    check("Broken Page" in failures and page.locator(".link-check-failure strong").filter(has_text="Broken Page")
          .locator("svg.icon-triangle-alert").count() == 1, f"{mode}: the missing page is reported with a warning icon ({failures})")
    check(not any(name.endswith(("Docs Portal", "Guide", "Docs Mirror")) for name in failures),
          f"{mode}: working pages pass ({failures})")
    check("HTTP 404" in page.locator(".link-check-failure").filter(has_text="Broken Page").inner_text(),
          f"{mode}: the status is shown")
    check(tree(page, "editor-tree-moon", "Broken Page").locator(".broken-mark").count() == 1,
          f"{mode}: the tree marks the broken link")
    page.locator(".link-check-failure").filter(has_text="Broken Page").get_by_role("button", name="Edit").click()
    check("Edit Broken Page" in page.locator(".editor-pane").inner_text(), f"{mode}: Edit opens the broken link")
    close_menu(page)
    # The API refuses requests that did not come from Orbit itself.
    base = ctx.url.split("/index.html")[0]
    api = f"{base}/api/check-links"
    body = json.dumps({"urls": [f"{ctx.target}/ok/"]}).encode()
    for headers, label in (({"Content-Type": "application/json"}, "without the Orbit header"),
                           ({"Content-Type": "text/plain", "X-Orbit-Check": "1"}, "as plain text"),
                           ({"Content-Type": "application/json", "X-Orbit-Check": "1", "Origin": "https://evil.example"},
                            "with another site's Origin")):
        try:
            status = urllib.request.urlopen(urllib.request.Request(api, data=body, headers=headers), timeout=10).status
        except urllib.error.HTTPError as error:
            status = error.code
        check(status == 403, f"{mode}: the API refuses a request {label} ({status})")
    # A page on another site cannot use it: the browser's preflight is never approved.
    other = page.context.new_page()
    other.goto(f"{ctx.target}/ok/")
    result = other.evaluate("""async url => {
      try { return (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Orbit-Check': '1' },
        body: '{"urls": []}' })).status; }
      catch { return 'blocked'; } }""", api)
    other.close()
    check(result == "blocked", f"{mode}: another site's page is blocked ({result})")
    print(f"PASS F08 link check ({mode})")


def f08_link_check_identity(ctx):
    if not ctx.server_mode:
        return
    page, mode = ctx.page, ctx.mode
    install_team_fixture(ctx, {"groups": []})
    fresh(ctx)
    for reverse in (False, True):
        links = [{"name": name, "url": ctx.target + path} for name, path in (
            ("Working", "/sample"), ("Broken One", "/sample/"), ("Broken Two", "/sample/"))]
        page.evaluate("""links => OrbitTest.saveMap([{ id: 'test', name: 'Test', links }])""",
                      list(reversed(links)) if reverse else links)
        open_editor(page)
        page.get_by_role("button", name="Check links", exact=True).click()
        page.get_by_role("button", name="Start check", exact=True).click()
        expect(page.locator(".link-check-status")).to_contain_text("1 did not answer correctly", timeout=60000)
        expect(page.locator(".editor-tree-broken")).to_have_count(2)
        expect(page.locator(".editor-tree-broken").filter(has_text="Working")).to_have_count(0)
        expect(page.locator(".link-check-failure")).to_have_count(2)
        page.locator(".link-check-failure").filter(has_text="Broken One").get_by_role("button", name="Edit").click()
        expect(page.locator(".editor-header h3")).to_have_text("Edit Broken One")
        close_menu(page)

    pending = []
    page.route("**/api/check-links", lambda route: pending.append(route), times=1)
    open_editor(page)
    page.get_by_role("button", name="Check links", exact=True).click()
    with page.expect_request("**/api/check-links"):
        page.get_by_role("button", name="Start check", exact=True).click()
    close_menu(page)
    page.evaluate("""url => OrbitTest.saveMap([{ id: 'test', name: 'Test', links: [{ name: 'Working', url }] }])""",
                  ctx.target + "/sample")
    open_editor(page)
    page.get_by_role("button", name="Check links", exact=True).click()
    page.get_by_role("button", name="Start check", exact=True).click()
    expect(page.locator(".link-check-status")).to_contain_text("all answered", timeout=60000)
    with page.expect_response("**/api/check-links"):
        pending[0].fulfill(json={ctx.target + "/sample": {"ok": False, "status": 404}})
    page.wait_for_timeout(150)
    expect(page.locator(".editor-tree-broken")).to_have_count(0)
    expect(page.locator(".link-check-failure")).to_have_count(0)
    print(f"PASS F08 exact URLs and stale checks ({mode})")


# ---- F09 Version history -------------------------------------------------------

def f09_history(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    page.get_by_role("button", name="History", exact=True).click()
    check("No earlier versions" in page.locator(".editor-pane").inner_text(), f"{mode}: history starts empty")
    tree(page, "editor-tree-planet", "Wiki").click()
    page.get_by_label("Planet name", exact=True).fill("Team Wiki")
    page.get_by_role("button", name="Save planet").click()
    page.get_by_role("button", name="Remove planet").click()
    check([link["name"] for link in stored(page)[1]["links"]] == ["Docs Mirror"], f"{mode}: the planet is gone")
    page.locator(".editor-header .editor-back").click()
    page.get_by_role("button", name="History", exact=True).click()
    rows = page.locator(".history-row strong").all_inner_texts()
    check(rows == ["Before: Removed planet Team Wiki", "Before: Saved planet Team Wiki"], f"{mode}: changes are listed ({rows})")
    check("+1 planet" in page.locator(".history-row small").first.inner_text(), f"{mode}: the difference is shown")
    page.locator(".history-row").nth(1).get_by_role("button", name="Restore").click()
    check([link["name"] for link in stored(page)[1]["links"]] == ["Docs Mirror", "Wiki"], f"{mode}: the older version is back")
    rows = page.locator(".history-row strong").all_inner_texts()
    check(rows[0].startswith("Before: Restored the version from"), f"{mode}: a restore can be undone ({rows[:1]})")
    # Drags and resets are recorded as well.
    close_menu(page)
    page.evaluate("""() => { const next = OrbitTest.groups(); next.reverse();
      OrbitTest.saveMap(next, { label: 'Moved sun test' }); }""")
    open_editor(page)
    page.get_by_role("button", name="Reset to file data").click()
    page.get_by_role("button", name="History", exact=True).click()
    rows = page.locator(".history-row strong").all_inner_texts()
    check(rows[:2] == ["Before: Reset to file data", "Before: Moved sun test"], f"{mode}: resets and other saves are kept ({rows[:2]})")
    close_menu(page)
    print(f"PASS F09 version history ({mode})")


def f09_history_removal_undo(ctx):
    page = ctx.page
    for kind, name in (("sun", "Beta"), ("planet", "Wiki"), ("moon", "Guide")):
        fresh(ctx)
        open_editor(page)
        tree(page, f"editor-tree-{kind}", name).click()
        page.get_by_role("button", name=f"Remove {kind}", exact=True).click()
        back_steps = {"sun": 0, "planet": 1, "moon": 2}[kind]
        for _ in range(back_steps):
            page.locator(".editor-header .editor-back").click()
        page.get_by_role("button", name="History", exact=True).click()
        page.locator(".history-row").first.get_by_role("button", name="Restore").click()
        expect(page.locator(".editor-undo")).to_have_count(0)
        expect(page.locator(".history-row").first).to_contain_text("Restored the version")
        page.reload(wait_until="load")
        open_editor(page)
        expect(page.locator("#map-removal-notice")).to_have_count(0)
        expect(page.locator(f".editor-tree-{kind}").filter(has_text=name)).to_have_count(1)
        expect(page.locator(".editor-undo")).to_have_count(0)
    print(f"PASS F09 History clears removal Undo ({ctx.mode})")


def f09_stale_workspace(ctx):
    first = ctx.page
    fresh(ctx)
    second = first.context.new_page()
    second.on("dialog", lambda dialog: dialog.accept())
    try:
        second.goto(ctx.url, wait_until="load")
        second.locator(".home-hub").first.wait_for()
        for page, name in ((first, "Wiki"), (second, "Docs Portal")):
            open_editor(page)
            tree(page, "editor-tree-planet", name).click()
        first.get_by_label("Planet name", exact=True).fill("Renamed Wiki")
        first.get_by_role("button", name="Save planet", exact=True).click()
        snapshot = first.evaluate("Object.fromEntries(Object.entries(localStorage))")
        draft = second.get_by_label("Planet name", exact=True)
        draft.fill("Renamed Docs")
        second.get_by_role("button", name="Save planet", exact=True).click()
        expect(second.locator(".editor-error")).to_contain_text("Reload Orbit")
        expect(draft).to_have_value("Renamed Docs")
        close_menu(second)
        search(second, "Docs Portal")
        star = second.get_by_role("button", name="Add Docs Portal to favorites", exact=True)
        star.click()
        expect(second.locator("#open-all-notice")).to_contain_text("Reload Orbit")
        expect(star).to_be_focused()
        check(first.evaluate("Object.fromEntries(Object.entries(localStorage))") == snapshot,
              f"{ctx.mode}: conflicted actions leave storage unchanged")
        second.reload(wait_until="load")
        open_editor(second)
        tree(second, "editor-tree-planet", "Docs Portal").click()
        second.get_by_label("Planet name", exact=True).fill("Renamed Docs")
        second.get_by_role("button", name="Save planet", exact=True).click()
        expect(tree(second, "editor-tree-planet", "Renamed Wiki")).to_be_visible()
        expect(tree(second, "editor-tree-planet", "Renamed Docs")).to_be_visible()
        check("Renamed Wiki" in second.evaluate("localStorage.getItem('orbit:history:v1')"),
              f"{ctx.mode}: the newer map was recorded in History after retry")
    finally:
        second.close()
    print(f"PASS F09 stale workspace guards ({ctx.mode})")


def f09_delayed_import(ctx):
    page = ctx.page
    fresh(ctx)
    add_workspace(page, "Import destination", "An empty map")
    close_menu(page)
    page.get_by_role("combobox", name="Workspace", exact=True).select_option("main")
    open_editor(page)
    tree(page, "editor-tree-sun", "Alpha").click()
    page.evaluate("""() => {
      const text = File.prototype.text;
      File.prototype.text = function () {
        return new Promise(resolve => {
          window.releaseOrbitFile = () => resolve(text.call(this));
        });
      };
    }""")
    upload_json(page, "Import planet", {"format": "orbit-item-v1", "kind": "planet",
                                        "item": {"name": "Delayed", "url": "https://delayed.example.test/"}})
    page.wait_for_function("typeof window.releaseOrbitFile === 'function'")
    close_menu(page)
    page.get_by_role("combobox", name="Workspace", exact=True).select_option("import-destination")
    page.evaluate("window.releaseOrbitFile()")
    expect(page.locator("#open-all-notice")).to_contain_text("Reopen the import")
    expect(page.get_by_role("heading", name="Review planet import")).to_have_count(0)
    check(json.loads(page.evaluate("localStorage.getItem('orbit:map:v1:import-destination')")) == {"groups": []},
          f"{ctx.mode}: delayed import leaves the second workspace alone")
    print(f"PASS F09 delayed import stays in its original workspace ({ctx.mode})")


# ---- F10 Duplicates ------------------------------------------------------------

def f10_duplicates(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    page.get_by_role("button", name="Find duplicates").click()
    groups = page.locator(".duplicate-group")
    check(groups.count() == 1, f"{mode}: one address is used twice ({groups.count()})")
    rows = groups.first.locator(".editor-list-row span").all_inner_texts()
    check(rows == ["Alpha → Docs Portal", "Beta → Docs Mirror"], f"{mode}: both places are listed ({rows})")
    groups.first.get_by_role("button", name="Edit").nth(1).click()
    check("Also in Alpha → Docs Portal" in page.locator(".editor-note").inner_text(), f"{mode}: the editor notes the duplicate")
    tree(page, "editor-tree-planet", "Status").click()
    check(page.locator(".editor-pane .editor-note").count() == 0, f"{mode}: a unique link has no note")
    close_menu(page)
    print(f"PASS F10 duplicates ({mode})")


# ---- F11 Merge import ----------------------------------------------------------

def f11_merge_import(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    before = json.loads(json.dumps(ctx.data["groups"]))
    incoming = {"groups": [
        {"id": "alpha", "name": "Alpha", "links": [
            {"name": "Docs Portal again", "url": f"{ctx.target}/ok/#top", "moons": [
                {"name": "Guide", "url": f"{ctx.target}/ok/guide.html"},
                {"name": "New Moon", "url": "https://moon.example.test/"}]},
            {"name": "Extra", "url": "https://extra.example.test/"}]},
        {"name": "Gamma", "links": [{"name": "G1", "url": "https://g1.example.test/"}]},
    ]}
    open_editor(page)
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file", exact=True).click()
    chooser.value.set_files({"name": "more.json", "mimeType": "application/json", "buffer": json.dumps(incoming).encode()})
    page.wait_for_selector(".import-merge-summary, .editor-error")
    summary = page.locator(".import-merge-summary").inner_text()
    check("adds 1 sun, 2 planets, and 1 moon" in summary and "2 links already in your map are skipped" in summary,
          f"{mode}: the review shows what is new ({summary})")
    check(page.get_by_role("button", name="Replace my map").count() == 1, f"{mode}: Replace is offered")
    page.get_by_role("button", name="Merge into my map").click()
    after = stored(page)
    alpha = after[0]
    check([link["name"] for link in alpha["links"]] == ["Docs Portal", "Status", "Lab Box", "Extra"],
          f"{mode}: the new planet is appended")
    check([moon["name"] for moon in alpha["links"][0]["moons"]] == ["Guide", "Broken Page", "New Moon"],
          f"{mode}: the new moon joins the matching planet")
    check(alpha["links"][0]["name"] == "Docs Portal" and after[1] == before[1], f"{mode}: existing items are unchanged")
    check([sun["name"] for sun in after] == ["Alpha", "Beta", "Gamma"], f"{mode}: the new sun is added")
    # The same file again adds nothing.
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file", exact=True).click()
    chooser.value.set_files({"name": "more.json", "mimeType": "application/json", "buffer": json.dumps(incoming).encode()})
    page.wait_for_selector(".import-merge-summary, .editor-error")
    check(page.get_by_role("button", name="Merge into my map").is_disabled(), f"{mode}: nothing new means nothing to merge")
    close_menu(page)
    print(f"PASS F11 merge import ({mode})")


# ---- F12 Team map --------------------------------------------------------------

def f12_team(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    hubs = page.locator(".hub-name").all_inner_texts()
    check(hubs == ["Ops", "Alpha", "Beta"], f"{mode}: the team sun comes first ({hubs})")
    check(page.locator(".team-card .team-mark").inner_text() == "TEAM", f"{mode}: it is marked TEAM")
    check(search(page, "runbook") == ["Runbook"], f"{mode}: Quick find includes team links")
    page.locator(".find-row").filter(has_text="Runbook").locator(".favorite-toggle").click()
    search(page, "")
    check(page.locator(".quick-chip").all_inner_texts() == ["Runbook"], f"{mode}: a team link can be a favorite")
    check(page.evaluate("localStorage.getItem('orbit:team-favorites')") == '["https://runbook.example.test"]',
          f"{mode}: a team favorite is a preference")
    # Team links can be viewed and exported without changing the team map.
    page.locator("#edit-toggle").click()
    hub = page.locator(".home-hub").first
    hub.hover()
    planet = page.locator('.home-satellite[data-sun="0"]').first
    planet.wait_for(state="visible")
    # Planets glide out from their sun (0.35 s); press where the planet settles.
    page.wait_for_timeout(450)
    box = planet.bounding_box()
    target = page.locator('.home-hub[data-sun="1"]').bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(target["x"] + 40, target["y"] + 40, steps=8)
    page.mouse.up()
    check("read-only" in page.locator("#edit-status").inner_text() and stored(page) is None,
          f"{mode}: team items cannot be dragged")
    page.locator("#edit-toggle").click()
    open_editor(page)
    tree(page, "editor-tree-sun", "Ops").click()
    for name, kind in (("Runbook", "planet"), ("Pager", "moon")):
        label = f"Export {name}"
        button = page.get_by_role("button", name=label, exact=True)
        exported_item = (button.evaluate("node => OrbitTest.captureDownload(() => node.click())")
                         if mode.startswith("remote") else download_json(page, label))
        check(exported_item["kind"] == kind and exported_item["item"]["name"] == name and stored(page) is None,
              f"{mode}: the team {kind} row exports without modifying the map")
        if kind == "planet":
            page.locator(".editor-list-row").filter(has_text=name).get_by_role("button", name="View").click()
    pane = page.locator(".editor-pane").inner_text()
    check("read-only team planet" in pane and page.get_by_role("button", name="Save planet").count() == 0,
          f"{mode}: a team planet is read-only")
    page.get_by_label("Copy to", exact=True).select_option(label="Beta")
    page.get_by_role("button", name="Copy planet to my map").click()
    beta = stored(page)[1]
    check([link["name"] for link in beta["links"]][-1] == "Runbook" and "team" not in json.dumps(stored(page)),
          f"{mode}: the copy is an ordinary personal planet")
    check(all(sun["id"] != "team:ops" for sun in stored(page)), f"{mode}: the team sun is never saved")
    page.locator(".editor-header .editor-back").click()
    page.locator(".editor-header .editor-back").click()
    if mode.startswith("remote"):
        # A remote browser's download cannot be read here; take the data
        # Whole map (JSON) hands to the download instead.
        exported = page.evaluate("OrbitTest.captureDownload(() => OrbitTest.actions.exportMap())")
    else:
        with page.expect_download() as download:
            page.get_by_role("button", name="Whole map (JSON)", exact=True).click()
        exported = json.loads(Path(download.value.path()).read_text())
    check([sun["name"] for sun in exported["groups"]] == ["Alpha", "Beta"], f"{mode}: Export leaves the team map out")
    tree(page, "editor-tree-sun", "Ops").click()
    page.get_by_role("button", name="Hide this team sun").click()
    close_menu(page)
    check(page.locator(".hub-name").all_inner_texts() == ["Alpha", "Beta"], f"{mode}: a team sun can be hidden")
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    source = page.locator(".team-source").inner_text()
    check("1 team sun from" in source, f"{mode}: Settings shows the team map source ({source})")
    page.locator(".team-settings").get_by_role("button", name="Show").click()
    close_menu(page)
    check(page.locator(".hub-name").all_inner_texts()[0] == "Ops", f"{mode}: and shown again")
    print(f"PASS F12 team map ({mode})")


# ---- F13 Bookmark import -------------------------------------------------------

def f13_bookmarks(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file").click()
    chooser.value.set_files({"name": "bookmarks.html", "mimeType": "text/html", "buffer": BOOKMARKS.encode()})
    page.wait_for_selector(".import-merge-summary, .editor-error")
    pane = page.locator(".editor-pane").inner_text()
    check("Read 5 website bookmarks; skipped 1 other link" in pane, f"{mode}: the review counts links ({pane[:300]})")
    check(page.get_by_role("button", name="Replace my map").count() == 0, f"{mode}: bookmarks never replace the map")
    page.get_by_role("button", name="Merge into my map").click()
    suns = {sun["name"]: sun for sun in stored(page)}
    check(set(suns) == {"Alpha", "Beta", "Work Stuff", "Bookmarks bar", "Bookmarks"}, f"{mode}: folders became suns ({list(suns)})")
    work = suns["Work Stuff"]["links"]
    check([link["name"] for link in work] == ["Tracker", "Reports"] and
          work[1]["type"] == "group" and "url" not in work[1] and
          [moon["name"] for moon in work[1]["moons"]] == ["Reports home", "Q3"],
          f"{mode}: a subfolder became a planet with moons ({work})")
    check([link["name"] for link in suns["Bookmarks bar"]["links"]] == ["News"] and
          [link["name"] for link in suns["Bookmarks"]["links"]] == ["Loose link"], f"{mode}: loose links have a home")
    check("javascript" not in json.dumps(stored(page)), f"{mode}: script links are skipped")
    close_menu(page)
    print(f"PASS F13 bookmark import ({mode})")


# ---- F14 Icons -----------------------------------------------------------------

def f14_icons(ctx):
    page, mode = ctx.page, ctx.mode
    # With a Playwright route in place, this Chromium does not load images at
    # all; without one, the example sites simply fail (they do not exist).
    page.context.unroute_all()
    fresh(ctx)
    check(page.locator(".site-icon").count() == 0, f"{mode}: site icons are off by default")
    open_editor(page)
    tree(page, "editor-tree-sun", "Alpha").click()
    page.get_by_label("Icon", exact=True).fill("abc")
    page.get_by_role("button", name="Save sun").click()
    check("one or two characters" in page.locator(".editor-error").inner_text(), f"{mode}: a long icon is refused")
    page.get_by_label("Icon", exact=True).fill("🧪")
    page.get_by_role("button", name="Save sun").click()
    check(stored(page)[0]["icon"] == "🧪", f"{mode}: the icon is saved")
    check(tree(page, "editor-tree-sun", "Alpha").inner_text().startswith("🧪"), f"{mode}: the tree shows the icon")
    close_menu(page)
    check(page.locator('.home-hub[data-sun="1"] .hub-icon').inner_text() == "🧪", f"{mode}: the Galaxy hub shows it")
    sizes_before = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--home-planet-size')")
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    check("favicon.ico" in page.locator(".menu-content").inner_text(), f"{mode}: the setting says where icons come from")
    page.get_by_label("Show site icons", exact=True).check()
    close_menu(page)
    sources = page.evaluate("OrbitTest.groups()[1].links.map(link => OrbitTest.helpers.siteIcon(link)?.getAttribute('src') ?? null)")
    check(sources == [f"{ctx.target}/favicon.ico", "https://status.example.test/favicon.ico", None],
          f"{mode}: each icon comes from its own site, and Remote Desktop links have none ({sources})")
    page.locator('.home-hub[data-sun="1"]').hover()
    page.wait_for_timeout(1500)
    # The local test site has a favicon; the example sites answer 404.
    check(page.locator('.home-satellite[data-sun="1"][data-planet="0"] .site-icon').count() == 1,
          f"{mode}: an icon that loads stays")
    # A site that refuses the request at once (a closed local port).
    page.evaluate("""() => { const node = OrbitTest.helpers.destinationNode({ name: 'Closed', url: 'http://127.0.0.1:9/' }, 'probe-link');
      node.id = 'icon-probe'; document.body.append(node); }""")
    try:
        page.wait_for_function("!document.querySelector('#icon-probe .site-icon')", timeout=10000)
        removed = True
    except Exception:  # noqa: BLE001 - reported by the check below
        removed = False
    check(removed, f"{mode}: an icon that fails is removed")
    sizes_after = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--home-planet-size')")
    check(int(sizes_after.strip()[:-2]) >= int(sizes_before.strip()[:-2]), f"{mode}: circles leave room for icons")
    page.screenshot(path=str(ARTIFACTS / f"features-icons-{mode}.png"))
    print(f"PASS F14 icons ({mode})")


# ---- F15 List view -------------------------------------------------------------

def f15_list(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    page.locator("#view-toggle").click()
    page.locator(".galaxy-list").wait_for()
    names = page.locator(".list-sun-name").all_inner_texts()
    check(names == ["Ops", "Alpha", "Beta"], f"{mode}: the list shows every sun ({names})")
    check(page.locator(".list-link").count() == 2 + 8 + 2, f"{mode}: and every planet and moon")
    check(page.locator("#view-toggle").get_attribute("aria-pressed") == "true", f"{mode}: the toggle shows its state")
    urls = popups(page, lambda: page.locator(".list-link").filter(has_text="Guide").click(), expect=1)
    check(urls and urls[0].endswith("/ok/guide.html"), f"{mode}: a list link opens ({urls})")
    page.locator(".list-link").filter(has_text="Docs Portal").focus()
    page.keyboard.press("Tab")
    check(page.evaluate("document.activeElement.classList.contains('list-link')"), f"{mode}: Tab moves through the list")
    page.reload(wait_until="load")
    page.locator(".galaxy-list").wait_for()
    page.screenshot(path=str(ARTIFACTS / f"features-list-{mode}.png"), full_page=True)
    page.locator(".list-sun").nth(1).locator(".list-open").click()
    page.locator(".detail-heading").wait_for()
    check(page.locator(".detail-heading h1").inner_text() == "Alpha", f"{mode}: Open System works")
    page.locator(".back-link").click()
    page.locator(".galaxy-list").wait_for()
    check(len(search(page, "guide")) == 1 and page.locator(".galaxy-list").is_hidden(), f"{mode}: Quick find works in the list")
    search(page, "")
    page.locator("#edit-toggle").click()
    check("Dragging works in the Orbits view" in page.locator(".list-note").inner_text(), f"{mode}: Edit mode explains dragging")
    urls = popups(page, lambda: page.locator(".list-link").filter(has_text="Guide").click())
    check(not urls and "Edit Guide" in page.locator(".editor-pane").inner_text(), f"{mode}: Edit mode opens Edit links")
    close_menu(page)
    page.locator("#edit-toggle").click()
    page.locator("#view-toggle").click()
    page.locator(".group-grid").wait_for()
    check(page.evaluate("localStorage.getItem('orbit:galaxy-view')") == "orbits", f"{mode}: the choice is remembered")
    print(f"PASS F15 list view ({mode})")


# ---- F16 Open all favorites ------------------------------------------------

def f16_open_all_favorites(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    for name in ("Guide", "Status"):
        search(page, name.lower())
        page.locator(".find-row").filter(has_text=name).first.locator(".favorite-toggle").click()
    search(page, "")
    button = page.locator(".quick-open-all")
    check(button.inner_text() == "Open all (2)", f"{mode}: the Favorites row offers Open all")
    urls = popups(page, button.click, expect=1)
    notice = page.locator("#open-all-notice").inner_text()
    check(urls and (notice == "Opened 2 tabs for your favorites." or "blocked 1 tab" in notice),
          f"{mode}: Open all opens every favorite or reports blocked tabs ({urls}, {notice})")
    page.keyboard.press("Control+k")
    page.keyboard.type("open all fav")
    check(page.locator(".palette-option strong").first.inner_text() == "Open all favorites", f"{mode}: the palette offers it")
    page.keyboard.press("Escape")
    page.locator("#edit-toggle").click()
    check(page.locator(".quick-open-all").count() == 0, f"{mode}: Open all is hidden in Edit mode")
    page.locator("#edit-toggle").click()
    print(f"PASS F16 open all favorites ({mode})")


# ---- F17 Routines ----------------------------------------------------------

def make_routine(page, name, labels):
    if page.get_by_role("button", name="New routine").count() == 0:
        page.get_by_role("button", name="Routines", exact=True).click()
    page.get_by_role("button", name="New routine").click()
    page.get_by_label("Routine name", exact=True).fill(name)
    for label in labels:
        page.locator(".routine-choice").filter(has_text=label).first.locator("input").check()
    page.get_by_role("button", name="Add routine").click()


def f17_routines(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    make_routine(page, "Morning", ["Docs Portal → Guide", "Lab Box (Remote", "Runbook", "Wiki"])
    saved = json.loads(saved_map(page))["routines"]
    check([routine["name"] for routine in saved] == ["Morning"] and len(saved[0]["links"]) == 4,
          f"{mode}: the routine is saved with the map ({saved})")
    check([link["name"] for link in saved[0]["links"]] == ["Runbook", "Guide", "Lab Box", "Wiki"],
          f"{mode}: links follow the map order ({[link['name'] for link in saved[0]['links']]})")
    rows = page.locator(".routine-row small").all_inner_texts()
    check(rows == ["4 links · No schedule"], f"{mode}: the list summarizes it ({rows})")
    # A name already used is refused.
    make_routine(page, "morning", ["Wiki"])
    check("already a routine named" in page.locator(".editor-error").inner_text(), f"{mode}: names are unique")
    # Renaming and moving a link keeps the routine working.
    tree(page, "editor-tree-moon", "Guide").click()
    page.get_by_label("Moon name", exact=True).fill("User Guide")
    page.get_by_role("button", name="Save moon").click()
    tree(page, "editor-tree-planet", "Wiki").click()
    page.get_by_role("button", name="Remove planet").click()
    page.locator(".editor-header .editor-back").click()
    page.get_by_role("button", name="Routines", exact=True).click()
    rows = page.locator(".routine-row small").all_inner_texts()
    check(rows == ["3 links (1 no longer on the map) · No schedule"], f"{mode}: renames survive and removals are counted ({rows})")
    close_menu(page)
    # The quick bar runs it without asking: web links open, Remote Desktop is left out.
    chip = page.locator(".routine-chip")
    check(page.locator(".quick-label").first.inner_text() == "Routines" and chip.inner_text() == "Morning",
          f"{mode}: the quick bar has a Routines row")
    urls = popups(page, chip.click, expect=1)
    notice = page.locator("#open-all-notice").inner_text()
    check(urls and ("Opened 2 tabs for Morning." in notice or "blocked 1 tab" in notice) and
          "1 Remote Desktop link left out" in notice and "1 link in this routine is no longer on the map" in notice,
          f"{mode}: the routine opens its links ({urls}, {notice})")
    # The palette, Edit mode, and history know about it.
    page.keyboard.press("Control+k")
    page.keyboard.type("run routine")
    check(page.locator(".palette-option strong").first.inner_text() == "Run routine: Morning", f"{mode}: the palette lists it")
    page.keyboard.press("Escape")
    page.locator("#edit-toggle").click()
    page.locator(".routine-chip").click()
    check("Edit Morning" in page.locator(".editor-pane").inner_text(), f"{mode}: in Edit mode the chip opens the editor")
    check(page.locator(".routine-choice input:checked").count() == 3, f"{mode}: the editor shows the chosen links")
    page.locator(".editor-header .editor-back").click()
    page.locator(".editor-header .editor-back").click()
    page.get_by_role("button", name="History", exact=True).click()
    check("Before: Added routine Morning" in page.locator(".history-row strong").all_inner_texts(), f"{mode}: history records it")
    close_menu(page)
    page.locator("#edit-toggle").click()
    # Export includes routines; merge adds new names only.
    exported = page.evaluate("OrbitTest.captureDownload(() => OrbitTest.actions.exportMap())")
    check([routine["name"] for routine in exported.get("routines", [])] == ["Morning"], f"{mode}: Whole map (JSON) includes routines")
    incoming = {"groups": [], "routines": [
        {"name": "MORNING", "links": [{"key": "https://wiki.example.test", "name": "Wiki"}]},
        {"name": "Evening", "links": [{"key": "https://status.example.test", "name": "Status"}],
         "schedule": {"time": "18:00", "days": [1, 2, 3, 4, 5]}}]}
    open_editor(page)
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file", exact=True).click()
    chooser.value.set_files({"name": "routines.json", "mimeType": "application/json", "buffer": json.dumps(incoming).encode()})
    page.wait_for_selector(".import-merge-summary, .editor-error")
    check("and 1 routine" in page.locator(".import-merge-summary").inner_text(), f"{mode}: the review counts the new routine")
    page.get_by_role("button", name="Merge into my map").click()
    saved = json.loads(saved_map(page))["routines"]
    check([routine["name"] for routine in saved] == ["Morning", "Evening"] and saved[1]["schedule"]["time"] == "18:00",
          f"{mode}: merge adds Evening and keeps Morning ({[routine['name'] for routine in saved]})")
    page.get_by_role("button", name="Routines", exact=True).click()
    page.locator(".routine-row").filter(has_text="Evening").get_by_role("button", name="Edit").click()
    page.get_by_role("button", name="Remove routine").click()
    check([routine["name"] for routine in json.loads(saved_map(page))["routines"]] == ["Morning"], f"{mode}: a routine can be removed")
    close_menu(page)
    print(f"PASS F17 routines ({mode})")


# ---- F18 Offer routines on arrival ------------------------------------------------

def set_routines(page, routines):
    page.evaluate("""list => { OrbitTest.saveMap(OrbitTest.groups(), { routines: list, label: 'test routines' });
      localStorage.removeItem('orbit:routine-offered:v1'); }""", routines)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    page.wait_for_timeout(200)


def f18_arrival(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    now = page.evaluate("[new Date().getDay(), new Date().getHours() * 60 + new Date().getMinutes()]")
    links = [{"key": "https://status.example.test", "name": "Status"}, {"key": "https://wiki.example.test", "name": "Wiki"}]
    every_day = list(range(7))
    set_routines(page, [{"name": "Morning", "links": links, "schedule": {"time": "00:00", "days": every_day}}])
    banner = page.locator("#routine-banner")
    check(banner.is_visible() and banner.locator(".routine-offer-copy").inner_text() == "Time for Morning: 2 links.",
          f"{mode}: a due routine is offered")
    page.get_by_role("button", name="Not today").click()
    check(banner.count() == 0, f"{mode}: Not today closes the offer")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.locator("#routine-banner").count() == 0, f"{mode}: it is not offered again today")
    set_routines(page, [{"name": "Morning", "links": links, "schedule": {"time": "00:00", "days": every_day}}])
    urls = popups(page, lambda: page.get_by_role("button", name="Open Morning").click(), expect=1)
    notice = page.locator("#open-all-notice").inner_text()
    check(urls and ("Opened 2 tabs for Morning." in notice or "blocked 1 tab" in notice), f"{mode}: Open opens the routine ({urls})")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.locator("#routine-banner").count() == 0, f"{mode}: an opened routine is not offered again today")
    tomorrow = (now[0] + 1) % 7
    set_routines(page, [{"name": "Other day", "links": links, "schedule": {"time": "00:00", "days": [tomorrow]}}])
    check(page.locator("#routine-banner").count() == 0, f"{mode}: a routine for another day waits")
    if now[1] < 23 * 60 + 59:
        set_routines(page, [{"name": "Late", "links": links, "schedule": {"time": "23:59", "days": every_day}}])
        check(page.locator("#routine-banner").count() == 0, f"{mode}: a routine waits for its time")
    set_routines(page, [{"name": "A", "links": links[:1], "schedule": {"time": "00:00", "days": every_day}},
                        {"name": "B", "links": links[1:], "schedule": {"time": "00:00", "days": every_day}},
                        {"name": "Unscheduled", "links": links}])
    check(page.locator(".routine-offer").count() == 2, f"{mode}: due routines share the banner; unscheduled ones are not offered")
    page.locator("#edit-toggle").click()
    check(page.locator("#routine-banner").count() == 0, f"{mode}: Edit mode hides the offer")
    page.locator("#edit-toggle").click()
    check(page.locator(".routine-offer").count() == 2, f"{mode}: it returns when Edit mode is off")
    # The editor saves a schedule.
    open_editor(page)
    page.get_by_role("button", name="Routines", exact=True).click()
    page.locator(".routine-row").filter(has_text="Unscheduled").get_by_role("button", name="Edit").click()
    page.get_by_label("Offer this routine when Orbit opens", exact=True).check()
    page.get_by_label("Offer from", exact=True).fill("07:30")
    page.get_by_label("Sat", exact=True).check()
    page.get_by_role("button", name="Save routine").click()
    saved = [routine for routine in json.loads(saved_map(page))["routines"] if routine["name"] == "Unscheduled"][0]
    check(saved["schedule"] == {"time": "07:30", "days": [1, 2, 3, 4, 5, 6]}, f"{mode}: the schedule is saved ({saved})")
    check("Offered at 07:30, Mon, Tue, Wed, Thu, Fri, Sat" in page.locator(".editor-pane").inner_text(),
          f"{mode}: the list describes the schedule")
    close_menu(page)
    print(f"PASS F18 routine offers ({mode})")


# ---- Batch 3 helpers (in the page, `next[0]` is the team sun Ops) ------------------------------------------------------------

def save_map_js(page, script, label="test setup"):
    """Change the map in the page with JavaScript (`next` is a copy of the groups)."""
    page.evaluate(f"""() => {{ const next = OrbitTest.groups(); {script}; OrbitTest.saveMap(next, {{ label: '{label}' }}); }}""")


def capture_download(page, action_js):
    """Run JavaScript that downloads JSON and return the data instead of a file."""
    return page.evaluate(f"""() => OrbitTest.captureDownload(() => {{ {action_js}; }})""")


def record_download_names(page):
    """Keep the names of downloads the page starts, and skip the files (works in a remote browser too)."""
    page.evaluate("""() => {
      window.__downloadNames = [];
      HTMLAnchorElement.prototype.click = function () { window.__downloadNames.push(this.download); };
    }""")


def last_download_name(locator):
    """Click `locator` and return the name of the download it starts."""
    return locator.evaluate("node => { node.click(); return window.__downloadNames.at(-1); }")


# ---- F19 Notes ------------------------------------------------------------------

def f19_notes(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    tree(page, "editor-tree-planet", "Status").click()
    check(page.get_by_label("Note", exact=True).get_attribute("maxlength") == "500", f"{mode}: notes are limited to 500 characters")
    page.get_by_label("Note", exact=True).fill("Use the ops account")
    page.get_by_role("button", name="Save planet").click()
    check(stored(page)[0]["links"][1]["note"] == "Use the ops account", f"{mode}: the note is saved")
    close_menu(page)
    title = page.locator('.home-satellite[data-sun="1"][data-planet="1"]').get_attribute("title")
    check(title.endswith("\nUse the ops account"), f"{mode}: the tooltip shows the note ({title!r})")
    check(search(page, "ops account") == ["Status"] and page.locator(".find-why").inner_text() == "Matched the note"
          and page.locator(".find-note").inner_text() == "Use the ops account", f"{mode}: Quick find matches and shows notes")
    search(page, "")
    page.locator("#view-toggle").click()
    check("Use the ops account" in page.locator(".list-link").filter(has_text="Status").first.inner_text(),
          f"{mode}: the list view shows notes")
    page.locator("#view-toggle").click()
    page.evaluate("() => { try { OrbitTest.helpers.validDestination({ name: 'x', url: 'https://x.example/', note: 'n'.repeat(501) }, 'X'); window.__noteError = ''; } catch (e) { window.__noteError = e.message; } }")
    check("longer than 500" in page.evaluate("window.__noteError"), f"{mode}: a longer note is refused")
    print(f"PASS F19 notes ({mode})")


# ---- F20 Link variables ---------------------------------------------------------

def f20_variables(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    save_map_js(page, "next[1].links[1].moons.push({ name: 'Ticket', url: 'https://jira.example.test/browse/{ticket}?env={env}' })")
    # Open all leaves the link out until it has values.
    page.goto(ctx.url.split("#")[0] + "#group/alpha")
    page.locator(".open-all-row").wait_for()
    urls = popups(page, lambda: page.get_by_role("button", name="Status + 2 moons").click())
    notice = page.locator("#open-all-notice").inner_text()
    check("1 link with {placeholders} left out" in notice, f"{mode}: Open all waits for values ({notice})")
    page.locator(".back-link").click()
    page.locator(".home-hub").first.wait_for()
    search(page, "ticket")
    result = page.locator(".find-item").filter(has_text="Ticket").first
    check(result.get_attribute("href") is None, f"{mode}: a placeholder link is not a plain link")
    result.click()
    dialog = page.locator(".variable-form")
    check(dialog.is_visible() and page.evaluate("document.activeElement.getAttribute('aria-label')") == "ticket",
          f"{mode}: the form asks for the first value")
    page.keyboard.press("Shift+Tab")
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    page.keyboard.press("Tab")
    expect(dialog.get_by_label("ticket", exact=True)).to_be_focused()
    page.keyboard.press("Tab")
    expect(dialog.get_by_label("env", exact=True)).to_be_focused()
    page.get_by_label("ticket", exact=True).fill("ABC 12")
    page.get_by_label("env", exact=True).fill("prod")
    check(page.locator(".variable-preview").inner_text() == "https://jira.example.test/browse/ABC%2012?env=prod",
          f"{mode}: the preview fills and encodes the values")
    urls = popups(page, lambda: dialog.get_by_role("button", name="Open").click(), expect=1)
    check(urls == ["https://jira.example.test/browse/ABC%2012?env=prod"], f"{mode}: Open opens the filled address ({urls})")
    check(page.locator(".variable-form").count() == 0, f"{mode}: the form closes")
    expect(result).to_be_focused()
    search(page, "")
    check("Ticket" in page.locator(".quick-chip").all_inner_texts(), f"{mode}: the link is recorded as recent")
    chip = page.locator(".quick-chip").filter(has_text="Ticket")
    chip.click()
    urls = popups(page, lambda: dialog.get_by_label("ticket", exact=True).press("Enter"), expect=1)
    check(len(urls) == 1 and urls[0].endswith("?env=prod"), f"{mode}: keyboard submission opens the filled URL")
    expect(chip).to_be_focused()
    page.locator(".quick-chip").filter(has_text="Ticket").click()
    check(page.get_by_label("ticket", exact=True).input_value() == "ABC 12", f"{mode}: the last values are remembered")
    urls = popups(page, lambda: page.keyboard.press("Escape"))
    check(not urls and page.locator(".variable-form").count() == 0 and page.locator(".home-hub").first.is_visible(),
          f"{mode}: Escape cancels without opening")
    page.goto(ctx.url.split("#")[0] + "#group/alpha")
    page.locator(".open-all-row").wait_for()
    urls = popups(page, lambda: page.get_by_role("button", name="Status + 2 moons").click())
    notice = page.locator("#open-all-notice").inner_text()
    check("placeholders" not in notice and (len(urls) == 3 or "blocked" in notice), f"{mode}: with values, Open all includes it ({notice})")
    if "https://jira.example.test/browse/ABC%2012?env=prod" not in urls and len(urls) == 3:
        check(False, f"{mode}: Open all uses the remembered values ({urls})")
    # A brace without a name is refused.
    open_editor(page)
    tree(page, "editor-tree-moon", "Ticket").click()
    page.locator(".editor-pane input[type='url']").fill("https://jira.example.test/{ticket")
    page.get_by_role("button", name="Save moon").click()
    check("http or https URL" in page.locator(".editor-error").inner_text(), f"{mode}: an unmatched brace is refused")
    close_menu(page)
    fresh(ctx)
    save_map_js(page, "next[1].links[1].moons.push({ name: 'Inherited Template', url: 'https://jira.example.test/{constructor}/{__proto__}/{toString}' })")
    search(page, "Inherited Template")
    page.locator(".find-item").filter(has_text="Inherited Template").first.click()
    for name in ("constructor", "__proto__", "toString"):
        check(page.get_by_label(name, exact=True).input_value() == "", f"{mode}: {name} starts empty")
        page.get_by_label(name, exact=True).fill("chosen")
    urls = popups(page, lambda: page.locator(".variable-form").get_by_role("button", name="Open").click(), expect=1)
    check(urls == ["https://jira.example.test/chosen/chosen/chosen"], f"{mode}: explicit inherited-name values open correctly")
    print(f"PASS F20 link variables ({mode})")


def f20_placeholder_focus(ctx):
    page = ctx.page
    fresh(ctx)
    page.evaluate("""() => OrbitTest.saveMap([{ id: 'focus', name: 'Focus Test', links: [
      { name: 'Group', type: 'group', moons: [{ name: 'Ticket', url: 'https://docs.example.test/{id}' }] }
    ] }])""")
    page.locator(".home-hub").filter(has_text="Focus Test").click()
    group = page.locator(".detail-satellite.group-planet")
    group.click()
    moon = page.locator(".moon-link").filter(has_text="Ticket")
    moon.click()
    dialog = page.locator(".variable-form")
    field = dialog.get_by_label("id", exact=True)
    page.keyboard.press("Shift+Tab")
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    page.keyboard.press("Tab")
    expect(field).to_be_focused()
    dialog.get_by_role("button", name="Cancel").click()
    expect(moon).to_be_focused()
    expect(group).to_have_attribute("aria-expanded", "true")
    moon.click()
    page.locator(".variable-overlay .palette-scrim").click(position={"x": 8, "y": 8})
    expect(moon).to_be_focused()
    moon.click()
    page.evaluate("location.hash = ''")
    page.locator(".home-view").wait_for()
    expect(field).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#quick-find")).to_be_focused()
    page.keyboard.press("Control+k")
    page.locator(".palette-input").fill("Ticket")
    page.locator(".palette-option").filter(has_text="Ticket").first.click()
    expect(field).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#quick-find")).to_be_focused()
    print(f"PASS F20 placeholder focus, pinned groups, and redraws ({ctx.mode})")


# ---- F21 Quick add --------------------------------------------------------------

def f21_quick_add(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    page.locator("#quick-find").fill("https://news.example.test/today")
    card = page.locator(".find-add")
    check(card.is_visible() and "https://news.example.test/today" in card.inner_text(), f"{mode}: an address offers Add this link")
    card.click()
    check(page.get_by_label("Destination URL").input_value() == "https://news.example.test/today" and
          page.get_by_label("Planet name", exact=True).input_value() == "News", f"{mode}: the form is prefilled")
    suns = page.get_by_label("Sun", exact=True).locator("option").all_inner_texts()
    check(suns == ["Alpha", "Beta"], f"{mode}: personal suns are offered, not team suns ({suns})")
    page.get_by_label("Sun", exact=True).select_option(label="Beta")
    expect(page.get_by_label("Sun", exact=True)).to_have_value("beta")
    page.get_by_role("button", name="Add planet", exact=True).click()
    check(stored(page)[1]["links"][-1] == {"name": "News", "url": "https://news.example.test/today", "moons": []},
          f"{mode}: a planet is added")
    check("Edit News" in page.locator(".editor-pane").inner_text(), f"{mode}: the new planet opens in the editor")
    close_menu(page)
    page.locator("#quick-find").fill("")
    page.keyboard.press("Control+k")
    page.keyboard.type("www.weather.example.test")
    check(page.locator(".palette-option strong").first.inner_text() == "Add https://www.weather.example.test",
          f"{mode}: the palette offers to add an address")
    page.keyboard.press("Enter")
    # The last destination (Beta) is preset; choose Alpha → Docs Portal instead.
    page.get_by_label("Sun", exact=True).select_option(label="Alpha")
    expect(page.get_by_label("Sun", exact=True)).to_have_value("alpha")
    page.get_by_label("Planet", exact=True).select_option(label="Docs Portal")
    page.get_by_label("Moon name", exact=True).fill("Weather")
    page.get_by_role("button", name="Add moon", exact=True).click()
    moon = stored(page)[0]["links"][0]["moons"][-1]
    check(moon == {"name": "Weather", "url": "https://www.weather.example.test"}, f"{mode}: a moon is added ({moon})")
    close_menu(page)
    page.keyboard.press("Control+k")
    page.keyboard.type("add a link")
    page.keyboard.press("Enter")
    check(page.get_by_label("Destination URL").input_value() == "", f"{mode}: Add a link starts empty")
    expect(page.get_by_label("Destination URL")).to_be_focused()
    close_menu(page)
    print(f"PASS F21 quick add ({mode})")


# ---- F22 Workspaces -------------------------------------------------------------

def open_settings(page):
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()


def add_workspace(page, name, start):
    open_settings(page)
    page.get_by_label("New workspace name", exact=True).fill(name)
    page.get_by_label("Start the new workspace with", exact=True).select_option(label=start)
    page.get_by_role("button", name="Add workspace").click()
    close_menu(page)


def f22_workspaces(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    check(page.locator("#workspace-switch").count() == 0, f"{mode}: no workspace menu with one workspace")
    add_workspace(page, "Home", "An empty map")
    check(page.locator(".hub-name").all_inner_texts() == ["Ops"], f"{mode}: an empty workspace shows only the team map")
    switch = page.locator("#workspace-switch")
    check(switch.locator("option").all_inner_texts() == ["Main", "Home"] and switch.input_value() == "home",
          f"{mode}: the top bar switches workspaces")
    check(json.loads(page.evaluate("localStorage.getItem('orbit:map:v1:home')")) == {"groups": []},
          f"{mode}: the workspace has its own storage")
    switch.select_option(label="Main")
    check(page.locator(".hub-name").all_inner_texts() == ["Ops", "Alpha", "Beta"], f"{mode}: Main is unchanged")
    add_workspace(page, "Work", "A copy of this workspace")
    check(page.locator(".hub-name").all_inner_texts() == ["Ops", "Alpha", "Beta"], f"{mode}: a copy starts with this map")
    save_map_js(page, "next[2].links.pop()", "work change")
    check(len(json.loads(page.evaluate("localStorage.getItem('orbit:map:v1:work')"))["groups"][1]["links"]) == 1,
          f"{mode}: changes stay in this workspace")
    page.keyboard.press("Control+k")
    page.keyboard.type("switch to workspace: main")
    page.keyboard.press("Enter")
    check(page.locator("#workspace-switch").input_value() == "main" and
          page.locator(".home-hub").count() == 3 and len(stored(page) or ctx.data["groups"]) == 2,
          f"{mode}: the palette switches, and Main kept both Beta planets")
    check(page.locator('.home-hub[data-sun="2"] .hub-count').inner_text() == "2 PLANETS", f"{mode}: Main's Beta still has 2 planets")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.locator("#workspace-switch").input_value() == "main", f"{mode}: the open workspace is remembered")
    open_settings(page)
    page.locator(".workspace-row").filter(has_text="Home").get_by_role("button", name="Rename").click()
    page.get_by_label("New workspace name", exact=True).wait_for()
    names = page.locator("#workspace-switch option").all_inner_texts()
    check(names == ["Main", "Home", "Work"], f"{mode}: rename needs an answer; the test accepts the default ({names})")
    page.locator(".workspace-row").filter(has_text="Work").get_by_role("button", name="Remove").click()
    check(page.evaluate("localStorage.getItem('orbit:map:v1:work')") is None and
          page.locator("#workspace-switch option").all_inner_texts() == ["Main", "Home"], f"{mode}: a workspace can be removed")
    check(page.locator(".workspace-row").filter(has_text="Main").get_by_role("button", name="Remove").count() == 0,
          f"{mode}: Main cannot be removed")
    close_menu(page)
    print(f"PASS F22 workspaces ({mode})")


def f22_system_routes(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    base = ctx.url.split("#")[0]
    page.goto(base + "#group/%", wait_until="load")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    page.evaluate("location.hash = 'group/alpha'")
    page.locator(".detail-heading").filter(has_text="Alpha").wait_for()
    page.evaluate("location.hash = 'group/%E0%A4'")
    page.locator(".home-hub").first.wait_for()
    save_map_js(page, "next[1].id = 'alpha%'")
    page.evaluate("location.hash = 'group/alpha%25'")
    page.locator(".detail-heading").filter(has_text="Alpha").wait_for()
    page.evaluate("location.hash = ''")
    page.locator(".home-hub").first.wait_for()
    add_workspace(page, "Other", "An empty map")
    save_map_js(page, "next.push({ id: 'alpha', name: 'Partial ID', links: [] })")
    page.locator("#workspace-switch").select_option(label="Main")
    page.evaluate("location.hash = 'group/alpha%25'")
    page.locator(".detail-heading").filter(has_text="Alpha").wait_for()
    page.locator("#workspace-switch").select_option(label="Other")
    page.locator(".home-hub").filter(has_text="Partial ID").wait_for()
    check(not page.evaluate("location.hash"), f"{mode}: a partial ID does not keep a System route")
    print(f"PASS F22 malformed and encoded System routes ({mode})")


def reset_to_file_data(page):
    open_editor(page)
    page.get_by_role("button", name="Reset to file data").click()
    close_menu(page)


def f27_reset_workspace(ctx):
    """Reset in a workspace other than Main keeps the sample map after a reload."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    add_workspace(page, "Home", "An empty map")
    check(page.locator(".hub-name").all_inner_texts() == ["Ops"], f"{mode}: Home starts empty")
    reset_to_file_data(page)
    check(page.locator(".hub-name").all_inner_texts() == ["Ops", "Alpha", "Beta"], f"{mode}: Reset shows the file data in Home")
    saved = page.evaluate("localStorage.getItem('orbit:map:v1:home')")
    check(saved is not None and [sun["name"] for sun in json.loads(saved)["groups"]] == ["Alpha", "Beta"],
          f"{mode}: Reset saves the file data to Home's own key")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.locator("#workspace-switch").input_value() == "home" and
          page.locator(".hub-name").all_inner_texts() == ["Ops", "Alpha", "Beta"],
          f"{mode}: Home still shows the file data after a reload")
    # Main keeps following the project files: Reset removes its saved map.
    page.locator("#workspace-switch").select_option(label="Main")
    save_map_js(page, "next[2].links.pop()", "main change")
    check(saved_map(page) is not None, f"{mode}: Main has a saved map before Reset")
    reset_to_file_data(page)
    check(saved_map(page) is None and page.locator(".hub-name").all_inner_texts() == ["Ops", "Alpha", "Beta"],
          f"{mode}: Reset in Main removes the saved map, as before")
    check(page.evaluate("localStorage.getItem('orbit:map:v1:home')") is not None, f"{mode}: Reset in Main leaves Home alone")
    print(f"PASS F27 reset in a workspace ({mode})")


def f28_offers_per_workspace(ctx):
    """A routine dismissed in one workspace is still offered in another with the same routine id."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    links = [{"key": "https://status.example.test", "name": "Status"}, {"key": "https://wiki.example.test", "name": "Wiki"}]
    morning = [{"name": "Morning", "links": links, "schedule": {"time": "00:00", "days": list(range(7))}}]
    set_routines(page, morning)
    banner = page.locator("#routine-banner")
    check(banner.is_visible(), f"{mode}: Main offers Morning")
    page.get_by_role("button", name="Not today").click()
    add_workspace(page, "Home", "An empty map")
    # Home gets its own routine named Morning, so the same id; the offer marks are kept.
    page.evaluate("list => OrbitTest.saveMap(OrbitTest.groups(), { routines: list, label: 'test routines' })", morning)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    page.wait_for_timeout(200)
    check(page.locator("#workspace-switch").input_value() == "home" and
          [routine["id"] for routine in json.loads(page.evaluate("localStorage.getItem('orbit:map:v1:home')"))["routines"]] == ["morning"],
          f"{mode}: Home has its own Morning routine with the same id")
    # Home's map is empty, so none of the routine's links are on it: "0 links".
    check(banner.is_visible() and banner.locator(".routine-offer-copy").inner_text().startswith("Time for Morning:"),
          f"{mode}: Home offers its Morning although Main's was dismissed today")
    page.get_by_role("button", name="Not today").click()
    page.locator("#workspace-switch").select_option(label="Main")
    page.wait_for_timeout(200)
    check(page.locator("#routine-banner").count() == 0, f"{mode}: Main's Morning stays dismissed")
    offered = json.loads(page.evaluate("localStorage.getItem('orbit:routine-offered:v1')"))
    check(sorted(offered) == ["morning", "morning:home"] and len(set(offered.values())) == 1,
          f"{mode}: Main keeps the plain routine id; Home's mark adds :home ({offered})")
    print(f"PASS F28 routine offers per workspace ({mode})")


def f29_sun_picker(ctx):
    """A whole-map import lets you pick suns (each whole, with its planets and moons); Replace still takes it all."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    incoming = {"groups": [
        {"id": "alpha", "name": "Alpha", "links": [
            {"name": "Wiki", "url": "https://wiki.example.test/", "moons": [{"name": "Wiki Help", "url": "https://wiki.example.test/help"}]}]},
        {"id": "gamma", "name": "Gamma", "links": [
            {"name": "G1", "url": "https://g1.example.test/", "moons": [
                {"name": "G1 Docs", "url": "https://g1.example.test/docs"}, {"name": "G1 API", "url": "https://g1.example.test/api"}]},
            {"name": "G2", "url": "https://g2.example.test/", "moons": [{"name": "G2 Help", "url": "https://g2.example.test/help"}]}]},
        {"id": "delta", "name": "Delta", "links": [{"name": "D1", "url": "https://d1.example.test/"}]},
    ]}
    buffer = json.dumps(incoming).encode()
    row = lambda name: page.locator(".import-sun").filter(has=page.locator(".import-sun-name", has_text=name))
    open_editor(page)
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file", exact=True).click()
    chooser.value.set_files({"name": "galaxy.json", "mimeType": "application/json", "buffer": buffer})
    page.wait_for_selector(".import-merge-summary, .editor-error")
    check(page.locator(".import-sun").count() == 3, f"{mode}: the review lists every sun in the file")
    check("new sun · 2 planets · 3 moons" in row("Gamma").inner_text() and "adds 1 planet, 1 moon" in row("Alpha").inner_text(),
          f"{mode}: each row says what that sun adds ({page.locator('.import-sun').all_inner_texts()})")
    check(all(row(name).locator("input").is_checked() for name in ("Alpha", "Gamma", "Delta")),
          f"{mode}: everything that adds something starts ticked")
    row("Delta").locator("input").uncheck()
    summary = page.locator(".import-merge-summary").inner_text()
    check("adds 1 sun, 3 planets, and 4 moons" in summary, f"{mode}: the summary follows the ticks ({summary})")
    page.get_by_role("button", name="Merge into my map").click()
    after = {sun["name"]: sun for sun in stored(page)}
    check(list(after) == ["Alpha", "Beta", "Gamma"], f"{mode}: only the ticked suns arrive ({list(after)})")
    check([[moon["name"] for moon in planet["moons"]] for planet in after["Gamma"]["links"]] == [["G1 Docs", "G1 API"], ["G2 Help"]],
          f"{mode}: a picked sun brings all its planets and moons")
    check(after["Alpha"]["links"][-1]["name"] == "Wiki" and after["Alpha"]["links"][-1]["moons"][0]["name"] == "Wiki Help",
          f"{mode}: a sun you already have gains only what is missing")
    # The same file again: Alpha and Gamma have nothing new; Delta still does.
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file", exact=True).click()
    chooser.value.set_files({"name": "galaxy.json", "mimeType": "application/json", "buffer": buffer})
    page.wait_for_selector(".import-merge-summary, .editor-error")
    check(row("Gamma").locator("input").is_disabled() and "nothing new" in row("Gamma").inner_text() and
          row("Delta").locator("input").is_checked(), f"{mode}: a sun with nothing new can't be picked")
    # Replace my map still takes the whole Galaxy, whatever is ticked.
    row("Delta").locator("input").uncheck()
    page.get_by_role("button", name="Replace my map").click()
    check([sun["name"] for sun in stored(page)] == ["Alpha", "Gamma", "Delta"], f"{mode}: Replace takes the whole map")
    # Select none gives a clean slate for choosing a single sun.
    fresh(ctx)
    open_editor(page)
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file", exact=True).click()
    chooser.value.set_files({"name": "galaxy.json", "mimeType": "application/json", "buffer": buffer})
    page.wait_for_selector(".import-merge-summary, .editor-error")
    page.get_by_role("button", name="Select none").click()
    check(page.locator(".import-sun input:checked").count() == 0 and page.get_by_role("button", name="Merge into my map").is_disabled(),
          f"{mode}: Select none clears all the suns")
    row("Gamma").locator("input").check()
    page.get_by_role("button", name="Merge into my map").click()
    check([sun["name"] for sun in stored(page)] == ["Alpha", "Beta", "Gamma"], f"{mode}: the import adds the picked sun")
    close_menu(page)
    print(f"PASS F29 sun picker ({mode})")


# ---- F23 Link packs -------------------------------------------------------------

def f23_link_packs(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    page.evaluate("""() => { const groups = OrbitTest.groups(); const key = OrbitTest.helpers.destinationKey;
      OrbitTest.saveMap(groups, { label: 'test', routines: [{ name: 'Morning',
      links: [{ key: key(groups[1].links[0].moons[0]), name: 'Guide' },
              { key: key(groups[1].links[1]), name: 'Status' }],
      schedule: { time: '08:00', days: [1, 2, 3, 4, 5] } }] }); }""")
    open_editor(page)
    page.get_by_role("button", name="Routines", exact=True).click()
    pack = capture_download(page, "document.querySelector('.routine-row').querySelectorAll('button')[1].click()")
    check(pack["format"] == "orbit-pack-v1" and [link["name"] for link in pack["links"]] == ["Guide", "Status"]
          and pack["routine"] == {"name": "Morning", "schedule": {"time": "08:00", "days": [1, 2, 3, 4, 5]}}
          and "moons" not in pack["links"][1], f"{mode}: Share exports the routine as a pack ({pack})")
    page.locator(".editor-header .editor-back").click()
    page.get_by_role("button", name="Share favorites").click()
    check("no favorites" in page.locator(".editor-error").inner_text(), f"{mode}: sharing no favorites explains why")
    # Someone else's pack, with one link that is new here.
    pack["links"].append({"name": "Calendar", "url": "https://calendar.example.test/"})
    page.get_by_role("button", name="Link pack").click()
    page.get_by_label("Pack text", exact=True).fill(json.dumps(pack))
    page.get_by_role("button", name="Review pasted pack").click()
    summary = page.locator(".import-merge-summary").inner_text()
    check(summary == "3 links: 1 new link to add, 2 already on your map.", f"{mode}: the review counts new links ({summary})")
    page.get_by_role("button", name="Add to my map").click()
    after = json.loads(saved_map(page))
    check(after["groups"][-1]["name"] == "Morning" and [link["name"] for link in after["groups"][-1]["links"]] == ["Calendar"],
          f"{mode}: only the new link is added, in a new sun")
    check([routine["name"] for routine in after["routines"]] == ["Morning", "Morning 2"] and
          len(after["routines"][1]["links"]) == 3, f"{mode}: the routine is added under a free name")
    page.get_by_role("button", name="Link pack").click()
    page.get_by_label("Pack text", exact=True).fill('{"format": "something-else"}')
    page.get_by_role("button", name="Review pasted pack").click()
    check("not an Orbit link pack" in page.locator(".editor-error").inner_text(), f"{mode}: other files are refused")
    close_menu(page)
    print(f"PASS F23 link packs ({mode})")


# ---- F24 Backup reminders -------------------------------------------------------

def set_backup(page, entry):
    page.evaluate("entry => localStorage.setItem('orbit:backup:v1', JSON.stringify({ main: entry }))", entry)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()


def f24_backups(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    check(page.locator("#backup-reminder").count() == 0, f"{mode}: no reminder without changes")
    now = page.evaluate("Date.now()")
    set_backup(page, {"changes": 19, "since": now})
    check(page.locator("#backup-reminder").count() == 0, f"{mode}: 19 changes are not enough")
    save_map_js(page, "next[1].links.pop()", "a change")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    reminder = page.locator("#backup-reminder")
    check(reminder.is_visible() and "20 changes since your last export" in reminder.inner_text(), f"{mode}: 20 changes remind")
    page.get_by_role("button", name="Remind me later").click()
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.locator("#backup-reminder").count() == 0, f"{mode}: Remind me later waits")
    set_backup(page, {"changes": 1, "since": now - 15 * 86400000})
    check("1 change since your last export, 15 days ago" in page.locator("#backup-reminder").inner_text(),
          f"{mode}: 14 days remind too")
    exported = capture_download(page, "document.querySelector('#backup-reminder .routine-offer-open').click()")
    check([sun["name"] for sun in exported["groups"]] == ["Alpha", "Beta"] and page.locator("#backup-reminder").count() == 0,
          f"{mode}: Back up now exports and closes the reminder")
    state = json.loads(page.evaluate("localStorage.getItem('orbit:backup:v1')"))["main"]
    check(state["changes"] == 0 and state["lastExport"] >= now, f"{mode}: exporting resets the count")
    set_backup(page, {"changes": 25, "since": now})
    open_editor(page)
    check(page.locator(".editor-pane .backup-reminder").count() == 1, f"{mode}: Edit links shows the reminder too")
    close_menu(page)
    open_settings(page)
    page.get_by_label("Backup reminders", exact=True).uncheck()
    close_menu(page)
    check(page.locator("#backup-reminder").count() == 0, f"{mode}: reminders can be turned off")
    print(f"PASS F24 backup reminders ({mode})")


def f24_constructor_backup(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    add_workspace(page, "Constructor", "A copy of this workspace")
    page.evaluate("""() => {
      for (let i = 0; i < 20; i++) {
        const groups = OrbitTest.groups();
        groups[1].description = 'Change ' + i;
        OrbitTest.saveMap(groups);
      }
    }""")
    page.reload(wait_until="load")
    reminder = page.locator("#backup-reminder")
    check("20 changes" in reminder.inner_text(), f"{mode}: Constructor counts changes across reload")
    reminder.get_by_role("button", name="Remind me later").click()
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(reminder.count() == 0, f"{mode}: Constructor can snooze its reminder")
    capture_download(page, "OrbitTest.actions.exportMap()")
    check(page.evaluate("readBackupState().constructor.changes") == 0,
          f"{mode}: Constructor can reset its counter by exporting")
    print(f"PASS F24 Constructor backup tracking ({mode})")


# ---- F48 Export file names ----------------------------------------------------

def fix_clock(page):
    """Stop the page clock at 03:04 on 2 January 2026, local time; return the expected whole-map name."""
    page.clock.set_fixed_time(page.evaluate("new Date(2026, 0, 2, 3, 4, 30).getTime()") / 1000)  # Playwright takes seconds
    return "orbitlinks-20260102-0304.json"


def f48_export_filenames(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    expected = fix_clock(page)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    whole = page.evaluate("OrbitTest.captureDownload(() => OrbitTest.actions.exportMap())")
    open_editor(page)
    if not mode.startswith("remote"):
        with page.expect_download() as download:
            page.get_by_role("button", name="Whole map (JSON)", exact=True).click()
        check(download.value.suggested_filename == expected,
              f"{mode}: Whole map (JSON) saves {expected} ({download.value.suggested_filename})")
        check(json.loads(Path(download.value.path()).read_text()) == whole and
              [sun["name"] for sun in whole["groups"]] == ["Alpha", "Beta"],
              f"{mode}: the timestamped file holds the whole active workspace")
    record_download_names(page)
    name = last_download_name(page.get_by_role("button", name="Whole map (JSON)", exact=True))
    check(name == expected, f"{mode}: Whole map (JSON) names the file {expected} ({name})")
    tree(page, "editor-tree-sun", "Alpha").click()
    name = last_download_name(page.get_by_role("button", name="Export Status", exact=True))
    check(name == "orbit-planet-status.json", f"{mode}: a planet export keeps its name ({name})")
    close_menu(page)
    page.evaluate("""() => OrbitTest.saveMap(OrbitTest.groups(), { label: 'test', routines: [{ name: 'Morning',
      links: [{ key: OrbitTest.helpers.destinationKey(OrbitTest.groups()[1].links[1]), name: 'Wiki' }] }] })""")
    open_editor(page)
    record_download_names(page)
    page.get_by_role("button", name="Routines", exact=True).click()
    name = last_download_name(page.locator(".routine-row").first.locator("button").nth(1))
    check(name == "orbit-pack-morning.json", f"{mode}: a link pack keeps its name ({name})")
    close_menu(page)
    # Back up now exports through the same function, so it gets the same name.
    set_backup(page, {"changes": 20, "since": page.evaluate("Date.now()")})
    record_download_names(page)
    name = last_download_name(page.locator("#backup-reminder .routine-offer-open"))
    state = json.loads(page.evaluate("localStorage.getItem('orbit:backup:v1')"))["main"]
    check(name == expected and page.locator("#backup-reminder").count() == 0 and state["changes"] == 0,
          f"{mode}: Back up now names the file {expected} and resets the reminder ({name})")
    print(f"PASS F48 export file names ({mode})")


# ---- F49 Editor tree follows the open item --------------------------------------

TREE_ROW_VISIBLE = """path => {
  const tree = document.querySelector('.editor-tree');
  const row = tree && tree.querySelector(`[data-path="${path}"]`);
  if (!row) return false;
  const top = tree.getBoundingClientRect().top + tree.clientTop, box = row.getBoundingClientRect();
  return box.top >= top - 0.5 && box.bottom <= top + tree.clientHeight + 0.5;
}"""


def f49_editor_tree_scroll(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # The team sun Ops is first (index 0), so Gamma is 3, Delta 4, and Zeta 6.
    # Three tall suns whose planets and moons all share names, then Zeta at the bottom of the tree.
    data = ctx.data
    for name in ("Gamma", "Delta", "Epsilon"):
        data["groups"].append({"id": name.lower(), "name": name, "color": "#79d9f8", "links": [
            {"name": "Docs", "url": f"https://{name.lower()}{i}.example.test/", "moons": [
                {"name": "Guide", "url": f"https://{name.lower()}{i}.example.test/guide"},
                {"name": "Notes", "url": f"https://{name.lower()}{i}.example.test/notes"}]} for i in range(8)]})
    data["groups"].append({"id": "zeta", "name": "Zeta", "color": "#c49bff", "links": [
        {"name": "Docs", "url": "https://zeta.example.test/", "moons": []}]})
    page.evaluate("(map) => localStorage.setItem('orbit:map:v1', JSON.stringify(map))", data)
    page.reload(wait_until="load")
    visible = lambda path: page.evaluate(TREE_ROW_VISIBLE, path)
    tree_top = lambda: page.evaluate("document.querySelector('.editor-tree').scrollTop")
    title = page.locator(".editor-header h3")

    # The Galaxy pencil on the last sun scrolls the tree down to it.
    zeta = page.locator(".home-hub").filter(has_text="Zeta")
    zeta.hover()
    page.locator(".map-edit-button").click()
    title.get_by_text("Edit Zeta", exact=True).wait_for()
    check(page.evaluate("document.querySelector('.editor-tree').scrollHeight > document.querySelector('.editor-tree').clientHeight")
          and tree_top() > 0 and visible("6"), f"{mode}: the Galaxy pencil scrolls the tree to Zeta")
    check(page.evaluate("getComputedStyle(document.querySelector('.editor-tree')).scrollBehavior") == "auto",
          f"{mode}: the tree scrolls immediately")

    # A planet and a moon opened from the pane: only the tree scrolls, to the row
    # for that path, not the first row with the same name; focus stays put.
    tree(page, "editor-tree-sun", "Delta").click()
    title.get_by_text("Edit Delta", exact=True).wait_for()
    isolation = """() => {
      const tree = document.querySelector('.editor-tree');
      return { focus: document.activeElement === tree.querySelector('button'),
               pane: document.querySelector('.editor-pane').scrollTop, page: scrollX + ':' + scrollY };
    }"""
    page.evaluate("() => { const tree = document.querySelector('.editor-tree'); tree.scrollTop = 0; tree.querySelector('button').focus(); }")
    before = page.evaluate(isolation)
    page.locator(".editor-pane .editor-list-row").nth(7).get_by_role("button", name="Edit", exact=True).evaluate("node => node.click()")
    title.get_by_text("Edit Docs", exact=True).wait_for()
    check(visible("4:7") and not visible("3:0") and tree_top() > 0, f"{mode}: opening Delta's eighth Docs shows its own row")
    check(page.evaluate(isolation) == before, f"{mode}: focus, the pane, and the page do not move ({before})")
    page.evaluate("document.querySelector('.editor-tree').scrollTop = 0")
    page.locator(".editor-pane .editor-list-row").filter(has_text="Notes").get_by_role("button", name="Edit", exact=True).evaluate("node => node.click()")
    title.get_by_text("Edit Notes", exact=True).wait_for()
    check(visible("4:7:1") and not visible("3:0:1"), f"{mode}: the moon's own row is shown")

    # A visible row does not jump, and the row stays in view when a save redraws the tree.
    top = tree_top()
    page.locator('.editor-tree [data-path="4:7:0"]').click()
    title.get_by_text("Edit Guide", exact=True).wait_for()
    check(tree_top() == top, f"{mode}: choosing a visible row does not scroll the tree ({top} -> {tree_top()})")
    page.evaluate("document.querySelector('.editor-tree').scrollTop = 0")
    page.get_by_label("Moon name", exact=True).fill("Guide 2")
    page.get_by_role("button", name="Save moon", exact=True).click()
    page.locator('.editor-tree [data-path="4:7:0"]').filter(has_text="Guide 2").wait_for()
    check(visible("4:7:0"), f"{mode}: the row stays in view after the tree is redrawn")

    # A new, unsaved planet has no row: nothing scrolls and nothing fails.
    tree(page, "editor-tree-sun", "Zeta").click()
    top = tree_top()
    page.get_by_role("button", name="Add planet", exact=True).click()
    title.get_by_text("Add planet", exact=True).wait_for()
    check(tree_top() == top and not errors, f"{mode}: a new item leaves the tree alone ({errors})")

    # With reduced motion the row is in view as soon as the editor opens.
    close_menu(page)
    page.emulate_media(reduced_motion="reduce")
    zeta.hover()
    page.locator(".map-edit-button").click()
    title.get_by_text("Edit Zeta", exact=True).wait_for()
    check(visible("6") and page.evaluate("getComputedStyle(document.querySelector('.editor-tree')).scrollBehavior") == "auto",
          f"{mode}: reduced motion shows the row immediately")
    page.emulate_media(reduced_motion=None)
    check(not errors, f"{mode}: no page errors ({errors})")
    close_menu(page)
    print(f"PASS F49 editor tree follows the open item ({mode})")


# ---- F50 Add a link anywhere ---------------------------------------------------

def f50_add_anywhere(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    sun, planet = page.get_by_label("Sun", exact=True), page.get_by_label("Planet", exact=True)
    title, status = page.locator(".editor-header h3"), page.locator(".editor-add-status")

    def choose(select, label, value):
        select.select_option(label=label)
        expect(select).to_have_value(value)

    def add_link_from_palette():
        close_menu(page)
        page.keyboard.press("Control+k")
        page.keyboard.type("add a link")
        page.keyboard.press("Enter")
        sun.wait_for()

    def rdp_file(name, host):
        with page.expect_file_chooser() as chooser:
            page.get_by_role("button", name="Import .rdp file", exact=True).click()
        chooser.value.set_files({"name": name, "mimeType": "application/x-rdp", "buffer": f"full address:s:{host}\n".encode()})
        expect(page.get_by_label("Computer name or IP address")).to_have_value(host)

    # Add planet in Alpha starts there; Back returns to Alpha.
    open_editor(page)
    tree(page, "editor-tree-sun", "Alpha").click()
    page.get_by_role("button", name="Add planet", exact=True).click()
    check(title.inner_text() == "Add planet" and sun.input_value() == "alpha" and planet.input_value() == ""
          and status.inner_text() == "Adds a planet to Alpha." and page.get_by_label("Kind", exact=True).count() == 1,
          f"{mode}: Add planet starts in its sun ({status.inner_text()})")
    expect(page.get_by_label("Destination URL")).to_be_focused()
    page.locator(".editor-back").click()
    title.get_by_text("Edit Alpha", exact=True).wait_for()

    # An imported .rdp file names an unnamed planet; values survive switching to a moon and back.
    page.get_by_role("button", name="Add planet", exact=True).click()
    page.get_by_label("Kind", exact=True).select_option("rdp")
    rdp_file("lab-two.rdp", "lab-two")
    check(page.get_by_label("Planet name", exact=True).input_value() == "lab-two", f"{mode}: an .rdp file names a new link")
    page.get_by_label("Note", exact=True).fill("Jump host")
    page.get_by_label("Tags", exact=True).fill("lab")
    choose(sun, "Beta", "beta")
    choose(planet, "Docs Mirror", "0")
    check(title.inner_text() == "Add moon" and page.get_by_role("button", name="Add moon", exact=True).count() == 1
          and page.get_by_label("Destination type", exact=True).input_value() == "rdp"
          and page.get_by_label("Kind", exact=True).count() == 0
          and page.get_by_label("Moon name", exact=True).input_value() == "lab-two"
          and status.inner_text() == "Adds a moon to Beta \u2192 Docs Mirror.", f"{mode}: choosing a planet makes it a moon and keeps the values")
    choose(sun, "Alpha", "alpha")
    check(planet.input_value() == "" and title.inner_text() == "Add planet", f"{mode}: another sun resets Planet")
    choose(sun, "Beta", "beta")
    page.get_by_label("Planet name", exact=True).fill("Lab Two")
    rdp_file("other.rdp", "other-box")
    check(page.get_by_label("Planet name", exact=True).input_value() == "Lab Two", f"{mode}: an .rdp file keeps a typed name")
    page.get_by_role("button", name="Add planet", exact=True).click()
    title.get_by_text("Edit Lab Two", exact=True).wait_for()
    added = stored(page)[1]["links"][-1]
    check(added["name"] == "Lab Two" and added["type"] == "rdp" and added["host"] == "other-box" and added["note"] == "Jump host"
          and added["tags"] == ["lab"] and added["moons"] == [], f"{mode}: the planet is added to Beta ({added})")

    # A group can't be a moon: choosing a planet puts Kind back to Website.
    tree(page, "editor-tree-sun", "Alpha").click()
    page.get_by_role("button", name="Add planet", exact=True).click()
    page.get_by_label("Kind", exact=True).select_option("group")
    choose(planet, "Status", "1")
    check(page.get_by_label("Destination type", exact=True).input_value() == "web" and "Moons can't be groups" in status.inner_text()
          and page.get_by_label("Destination type", exact=True).locator("option[value='group']").count() == 0,
          f"{mode}: a moon can't be a group ({status.inner_text()})")
    # The name follows the address until typed; a www address gets https and names itself.
    page.get_by_label("Destination URL").fill("www.status-two.example.test")
    check(page.get_by_label("Moon name", exact=True).input_value() == "Status-two", f"{mode}: the address suggests a name")
    page.get_by_label("Moon name", exact=True).fill("")
    page.get_by_role("button", name="Add moon", exact=True).click()
    title.get_by_text("Edit Status-two", exact=True).wait_for()
    check(stored(page)[0]["links"][1]["moons"][-1] == {"name": "Status-two", "url": "https://www.status-two.example.test"},
          f"{mode}: a blank website name uses the suggestion, and www gets https")

    # Add moon starts under its planet; an SSH moon can go elsewhere; Back returns to the planet.
    tree(page, "editor-tree-planet", "Docs Portal").click()
    page.get_by_role("button", name="Add moon", exact=True).click()
    check(sun.input_value() == "alpha" and planet.input_value() == "0" and title.inner_text() == "Add moon",
          f"{mode}: Add moon starts under its planet")
    page.locator(".editor-back").click()
    title.get_by_text("Edit Docs Portal", exact=True).wait_for()
    page.get_by_role("button", name="Add moon", exact=True).click()
    choose(sun, "Beta", "beta")
    choose(planet, "Docs Mirror", "0")
    page.get_by_label("Moon name", exact=True).fill("Lab Shell")
    page.get_by_label("Destination type", exact=True).select_option("ssh")
    check(not page.get_by_role("button", name="Paste from clipboard").is_visible(), f"{mode}: Paste is for websites only")
    page.get_by_label("SSH host", exact=True).fill("new-lab")
    page.get_by_role("button", name="Add moon", exact=True).click()
    title.get_by_text("Edit Lab Shell", exact=True).wait_for()
    shell = stored(page)[1]["links"][0]["moons"][-1]
    check(shell["name"] == "Lab Shell" and shell["type"] == "ssh" and shell["host"] == "new-lab",
          f"{mode}: the SSH moon is added to Docs Mirror ({shell})")

    # The last destination is preset when there is no context, and Back goes to the sun list.
    add_link_from_palette()
    check(sun.input_value() == "beta" and planet.input_value() == "0" and title.inner_text() == "Add moon",
          f"{mode}: Add a link starts at the last destination")
    page.locator(".editor-back").click()
    title.get_by_text("Edit links", exact=True).wait_for()
    tree(page, "editor-tree-sun", "Alpha").click()
    page.get_by_role("button", name="Add planet", exact=True).click()
    check(sun.input_value() == "alpha" and planet.input_value() == "", f"{mode}: a sun's Add planet ignores the last destination")
    tree(page, "editor-tree-planet", "Docs Mirror").click()
    page.get_by_role("button", name="Remove planet", exact=True).click()
    title.get_by_text("Edit Beta", exact=True).wait_for()
    add_link_from_palette()
    check(sun.input_value() == "beta" and planet.input_value() == "", f"{mode}: a removed planet falls back to its sun")
    close_menu(page)
    add_workspace(page, "Work", "A copy of this workspace")
    add_link_from_palette()
    check(sun.input_value() == "alpha", f"{mode}: another workspace has its own last destination")
    close_menu(page)
    page.locator("#workspace-switch").select_option(label="Main")
    add_link_from_palette()
    check(sun.input_value() == "beta", f"{mode}: switching back keeps Main's")
    close_menu(page)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    add_link_from_palette()
    check(sun.input_value() == "alpha" and planet.input_value() == "", f"{mode}: a reload forgets it")

    # With no personal suns there is nothing to choose; team suns are never offered.
    close_menu(page)
    add_workspace(page, "Home", "An empty map")
    close_menu(page)
    page.keyboard.press("Control+k")
    page.keyboard.type("add a link")
    page.keyboard.press("Enter")
    page.get_by_text("Add a sun to your map first", exact=False).wait_for()
    check(sun.count() == 0 and page.get_by_role("button", name="Add sun", exact=True).count() >= 1,
          f"{mode}: an empty map asks for a sun first")
    close_menu(page)
    print(f"PASS F50 add a link anywhere ({mode})")


# ---- F25 Team map updates -------------------------------------------------------

def f25_team_updates(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    seen = json.loads(page.evaluate("localStorage.getItem('orbit:team-seen:v1')"))
    check([entry["name"] for entry in seen] == ["Runbook", "Pager"] and page.locator("#team-updates").count() == 0,
          f"{mode}: the first load records the team map quietly")
    # Pretend this browser saw a different team map last time.
    page.evaluate("""() => localStorage.setItem('orbit:team-seen:v1', JSON.stringify([
      { key: 'https://runbook.example.test', name: 'Runbook' }, { key: 'https://old.example.test', name: 'Old page' }]))""")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    box = page.locator("#team-updates")
    check(box.locator(".routine-offer-copy").inner_text() == "Team map updated: 1 new, 1 removed.", f"{mode}: changes are reported")
    check(box.locator(".team-update-list").is_hidden(), f"{mode}: details start closed")
    box.get_by_role("button", name="Show what’s new").click()
    check(box.locator(".team-update-link").inner_text() == "Pager" and "in Ops → Runbook" in box.inner_text()
          and "Old page" in box.inner_text(), f"{mode}: the list shows new and removed links")
    urls = popups(page, lambda: box.locator(".team-update-link").click(), expect=1)
    check(urls and urls[0].rstrip("/") == "https://pager.example.test", f"{mode}: a new link opens from the list ({urls})")
    box.get_by_role("button", name="Dismiss").click()
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.locator("#team-updates").count() == 0, f"{mode}: Dismiss records the current team map")
    print(f"PASS F25 team map updates ({mode})")


def f25_team_update_identity(ctx):
    page = ctx.page
    payload = {"groups": [
        {"id": "first", "name": "First Team", "links": [{"name": "Welcome", "url": "https://welcome.example.test/"}]},
        {"id": "ops", "name": "Ops", "links": [
            {"name": "Team Runbook", "url": "https://runbook.example.test/#team"},
            {"name": "Team Copy", "url": "https://runbook.example.test/#copy"},
            {"name": "Shared Lab", "type": "rdp", "host": "demo"}]},
    ]}
    install_team_fixture(ctx, payload)
    fresh(ctx)
    page.evaluate("""() => {
      OrbitTest.saveMap([{ id: 'team:ops', name: 'Personal', links: [
        { name: 'My Runbook', url: 'https://runbook.example.test/#personal' }
      ] }]);
      localStorage.setItem('orbit:team-seen:v1', JSON.stringify([{key: 'https://welcome.example.test', name: 'Welcome'}]));
      localStorage.setItem('orbit:team-hidden', JSON.stringify(['team:ops']));
    }""")
    page.reload(wait_until="load")
    box = page.locator("#team-updates")
    box.get_by_role("button", name="Show what’s new").click()
    expect(box).to_contain_text("3 new, 0 removed")
    expect(box).to_contain_text("Team Runbook")
    expect(box).not_to_contain_text("My Runbook")
    expect(box.locator(".team-update-link")).to_have_count(0)
    page.locator("#settings-trigger").click()
    page.locator(".team-settings").get_by_role("button", name="Show", exact=True).click()
    close_menu(page)
    runbook = box.get_by_role("link", name="Open Team Runbook in a new tab", exact=True)
    expect(runbook).to_have_attribute("href", "https://runbook.example.test/#team")
    expect(box.get_by_role("link", name="Open Team Copy in a new tab", exact=True)).to_have_attribute(
        "href", "https://runbook.example.test/#copy")
    open_editor(page)
    tree(page, "editor-tree-sun", "First Team").click()
    page.get_by_role("button", name="Hide this team sun", exact=True).click()
    close_menu(page)
    expect(runbook).to_have_attribute("data-destination", "0:0")
    urls = popups(page, runbook.click, expect=1)
    check(urls == ["https://runbook.example.test/#team"], f"{ctx.mode}: exact shared link opens")
    check(page.evaluate("loadRecent()[0].name") == "Team Runbook", f"{ctx.mode}: team notice records the right item")
    page.locator("#settings-trigger").click()
    page.locator("#settings-group-remote-desktop").locator("..").locator("select").select_option("client")
    close_menu(page)
    expect(box.locator("a.team-update-link").filter(has_text="Shared Lab")).to_have_attribute("href", "orbit-rdp://demo/")
    print(f"PASS F25 team notice keeps item identity ({ctx.mode})")


# ---- F26 Remote Desktop presets ---------------------------------------------------

def install_team_fixture(ctx, fixture):
    if ctx.server_mode:
        ctx.page.route("**/team.json", lambda route: route.fulfill(json=fixture))
    else:
        ctx.page.add_init_script(f"""
          Object.defineProperty(window, 'ORBIT_TEAM_DATA', {{
            get: () => ({json.dumps(fixture)}), set: () => {{}},
          }});
        """)


def f26_team_presets(ctx):
    page = ctx.page
    long_name = "x" * 60
    preset = {"id": "display", "name": long_name, "settings": "screen mode id:i:2"}
    install_team_fixture(ctx, {"groups": [{"id": "ops", "name": "Ops", "links": [
        {"name": "Shared Lab", "type": "rdp", "host": "lab-box", "rdpPreset": "display", "moons": [
            {"name": "Shared Moon", "type": "rdp", "host": "demo", "rdpPreset": "display"},
            {"name": "Oversized Moon", "type": "rdp", "host": "demo", "rdpPreset": "large", "rdpProfile": PROFILE},
        ]},
    ]}], "rdpPresets": [preset, {"id": "large", "name": "Large", "settings": "username:s:" + "x" * 12000}]})
    fresh(ctx)
    page.evaluate("""preset => {
      const next = OrbitTest.groups();
      next.find(sun => sun.id === 'alpha').links[2].rdpPreset = preset.id;
      OrbitTest.saveMap(next, { rdpPresets: [preset] });
    }""", {**preset, "settings": "screen mode id:i:1"})
    page.locator(".home-hub").filter(has_text="Ops").click()
    lab = page.locator(".detail-satellite").filter(has_text="Shared Lab")
    if not ctx.mode.startswith("remote"):
        with page.expect_download() as download:
            lab.click()
        check(Path(download.value.path()).read_text().splitlines() == ["full address:s:lab-box", "screen mode id:i:2"],
              f"{ctx.mode}: shared System download keeps its preset")
    page.locator("#settings-trigger").click()
    page.locator("#settings-group-remote-desktop").locator("..").locator("select").select_option("client")
    close_menu(page)

    def decode(url):
        payload = url.split("?profile=", 1)[1]
        return base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode()

    check("screen mode id:i:2" in decode(lab.get_attribute("href")), f"{ctx.mode}: shared System client settings")
    page.locator(".brand").click()
    search(page, "Shared Moon")
    result = page.locator(".find-item").filter(has_text="Shared Moon")
    check(decode(result.get_attribute("href")).startswith("full address:s:demo\r\nscreen mode id:i:2"),
          f"{ctx.mode}: team moon uses shared settings in Quick find")
    page.evaluate("window.__orbitRdpHandoffs = []")
    page.keyboard.press("Control+k")
    page.locator(".palette-input").fill("Shared Lab")
    page.locator(".palette-option").filter(has_text="Shared Lab").first.click()
    handoffs = page.evaluate("window.__orbitRdpHandoffs")
    check(len(handoffs) == 1 and "screen mode id:i:2" in decode(handoffs[0]), f"{ctx.mode}: palette handed off shared settings")
    search(page, "Shared Lab")
    page.get_by_role("button", name="Add Shared Lab to favorites", exact=True).click()
    search(page, "Lab Box")
    local = page.locator(".find-item").filter(has_text="Lab Box").first
    check("screen mode id:i:1" in decode(local.get_attribute("href")), f"{ctx.mode}: personal settings stay local")
    page.get_by_role("button", name="Add Lab Box to favorites", exact=True).click()
    search(page, "")
    favorites = page.locator(".quick-row").filter(has=page.get_by_role("heading", name="Favorites", exact=True))
    recent = page.locator(".quick-row").filter(has=page.get_by_role("heading", name="Recent", exact=True))
    for row, name, setting in ((favorites, "Lab Box", 1), (favorites, "Shared Lab", 2), (recent, "Shared Lab", 2)):
        chip = row.locator(".quick-chip").filter(has_text=name)
        check(f"screen mode id:i:{setting}" in decode(chip.get_attribute("href")),
              f"{ctx.mode}: {name} chip uses its own settings")
    open_editor(page)
    tree(page, "editor-tree-sun", "Ops").click()
    page.get_by_role("button", name="Copy sun to my map", exact=True).click()
    saved = json.loads(saved_map(page))
    copied = next(group for group in saved["groups"] if group["name"] == "Ops")
    copied_id = copied["links"][0]["rdpPreset"]
    check(copied_id != "display" and copied["links"][0]["moons"][0]["rdpPreset"] == copied_id,
          f"{ctx.mode}: copied links share a remapped local preset")
    check(any(preset["id"] == copied_id and len(preset["name"]) <= 60 for preset in saved["rdpPresets"]),
          f"{ctx.mode}: copied preset name fits validation")
    tree(page, "editor-tree-sun", "Ops").click()
    export = page.get_by_role("button", name="Export sun", exact=True)
    DISMISS_NEXT.add(page)
    cancelled = export.evaluate("button => OrbitTest.captureDownload(() => button.click())")
    check(cancelled is None, f"{ctx.mode}: export can be cancelled")
    exported = export.evaluate("button => OrbitTest.captureDownload(() => button.click())")
    link = exported["item"]["links"][0]
    check("rdpPreset" not in json.dumps(exported) and "screen mode id:i:2" in link["rdpProfile"]
          and "screen mode id:i:1" in link["moons"][1]["rdpProfile"],
          f"{ctx.mode}: export materializes shared presets and keeps fallback settings")
    page.locator(".editor-header .editor-back").click()
    page.get_by_role("button", name="RDP presets", exact=True).click()
    personal_preset = page.locator(".editor-pane .editor-list-row").filter(
        has=page.get_by_text(long_name, exact=True))
    expect(personal_preset).to_contain_text("used by 1 link")
    personal_preset.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_role("button", name="Remove preset", exact=True).click()
    close_menu(page)
    check(all(item["id"] != "display" for item in json.loads(saved_map(page))["rdpPresets"]),
          f"{ctx.mode}: the personal ID was removed")
    add_workspace(page, "No personal presets", "An empty map")
    close_menu(page)
    search(page, "Shared Lab")
    shared = page.locator(".find-item").filter(has=page.get_by_text("Shared Lab", exact=True))
    check("screen mode id:i:2" in decode(shared.get_attribute("href")),
          f"{ctx.mode}: the team preset survives personal deletion and a workspace switch")
    search(page, "Oversized Moon")
    oversized = page.locator(".find-item").filter(has=page.get_by_text("Oversized Moon", exact=True))
    expect(oversized).to_have_attribute("data-rdp-too-large", "true")
    page.locator("#settings-trigger").click()
    page.get_by_label("Remote Desktop launch", exact=True).select_option("download")
    close_menu(page)
    expect(oversized).not_to_have_attribute("data-rdp-too-large", "true")
    if not ctx.mode.startswith("remote"):
        with page.expect_download() as download:
            oversized.click()
        check(b"username:s:" + b"x" * 12000 in Path(download.value.path()).read_bytes(),
              f"{ctx.mode}: the shared oversized preset is available in a download")
    print(f"PASS F26 team RDP preset ownership ({ctx.mode})")


def f26_presets(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    page.get_by_role("button", name="RDP presets").click()
    page.get_by_role("button", name="New preset").click()
    page.get_by_label("Preset name", exact=True).fill("Big screen")
    page.get_by_label("Display", exact=True).select_option(label="Full screen")
    page.get_by_label("Use all monitors", exact=True).check()
    settings = page.get_by_role("textbox", name="Settings", exact=True)
    check(settings.input_value() == "screen mode id:i:2\nuse multimon:i:1",
          f"{mode}: choices write the settings")
    settings.fill("screen mode id:i:2\nuse multimon:i:1\npassword 51:b:SECRET")
    page.get_by_role("button", name="Add preset").click()
    check("never stores credentials" in page.locator(".editor-error").inner_text(), f"{mode}: passwords are refused")
    settings.fill("screen mode id:i:2\nuse multimon:i:1\nfull address:s:ignored")
    page.get_by_role("button", name="Add preset").click()
    presets = json.loads(saved_map(page))["rdpPresets"]
    check(presets == [{"id": "big-screen", "name": "Big screen", "settings": "screen mode id:i:2\r\nuse multimon:i:1"}],
          f"{mode}: the preset is saved without an address ({presets})")
    # One moon chooses it; then the planet applies it to the rest.
    tree(page, "editor-tree-moon", "lab-box-server3").click()
    page.get_by_label("Connection settings", exact=True).select_option(label="Preset: Big screen")
    page.get_by_role("button", name="Save moon").click()
    check(stored(page)[0]["links"][2]["moons"][0].get("rdpPreset") == "big-screen", f"{mode}: a link chooses a preset")
    profile = page.evaluate("OrbitTest.helpers.effectiveRdpProfile(OrbitTest.groups()[1].links[2].moons[0])")
    check(profile == "full address:s:lab-box-server3\r\nscreen mode id:i:2\r\nuse multimon:i:1\r\n",
          f"{mode}: the link opens with the preset and its own computer ({profile!r})")
    check(page.evaluate("OrbitTest.helpers.rdpLaunchUrl(OrbitTest.groups()[1].links[2].moons[0])").startswith("orbit-rdp://lab-box-server3/?profile="),
          f"{mode}: the mstsc.exe launch carries the preset")
    tree(page, "editor-tree-planet", "Lab Box").click()
    page.get_by_role("button", name="Apply RDP settings to moons").click()
    page.get_by_label("Settings from", exact=True).select_option(label="Preset: Big screen")
    page.get_by_role("button", name="Apply to selected links").click()
    lab = stored(page)[0]["links"][2]
    check(all(item.get("rdpPreset") == "big-screen" for item in (lab, *lab["moons"])) and lab["moons"][1].get("rdpProfile"),
          f"{mode}: a preset applies to several links and keeps their own settings for later")
    # Removing the preset leaves the links without it.
    page.locator(".editor-header .editor-back").click()
    page.locator(".editor-header .editor-back").click()
    page.get_by_role("button", name="RDP presets").click()
    check("used by 3 links" in page.locator(".editor-pane").inner_text(), f"{mode}: the list counts its links")
    page.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_role("button", name="Remove preset").click()
    after = json.loads(saved_map(page))
    check("rdpPresets" not in after and not any("rdpPreset" in item for item in [after["groups"][0]["links"][2], *after["groups"][0]["links"][2]["moons"]]),
          f"{mode}: removing a preset clears it from links")
    check(page.evaluate("OrbitTest.helpers.effectiveRdpProfile(OrbitTest.groups()[1].links[2].moons[1])").startswith("full address:s:lab-box-server4:3390"),
          f"{mode}: a link falls back to its own imported settings")
    close_menu(page)
    print(f"PASS F26 Remote Desktop presets ({mode})")


def f26_oversized_preset(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    page.evaluate("""() => {
      const next = OrbitTest.groups();
      next[1].links[2].rdpPreset = 'large';
      OrbitTest.saveMap(next, { rdpPresets: [{ id: 'large', name: 'Large', settings: 'username:s:' + 'x'.repeat(12000) }] });
      localStorage.setItem('orbit:rdp-launch', 'client');
    }""")
    base = ctx.url.split("#")[0]
    page.goto(base + "#group/alpha", wait_until="load")
    page.reload(wait_until="load")
    notice = page.locator("#open-all-notice")
    map_node = page.locator(".detail-satellite").filter(has_text="Lab Box")
    expect(map_node).to_have_attribute("data-rdp-too-large", "true")
    check(map_node.get_attribute("href") is None, f"{mode}: the blocked map action has no protocol URL")
    map_node.press("Enter")
    expect(notice).to_contain_text("too large")
    map_node.click(button="middle")
    page.locator(".brand").click()
    check(search(page, "Lab Box")[0] == "Lab Box", f"{mode}: an oversized link can still be found")
    result = page.locator(".find-item").filter(has_text="Lab Box").first
    check(result.get_attribute("href") is None, f"{mode}: blocked search result has no protocol URL")
    notice.evaluate("node => node.remove()")
    result.click()
    expect(notice).to_contain_text("Download mode")
    result.click(button="middle")
    notice.evaluate("node => node.remove()")
    page.keyboard.press("Control+k")
    page.locator(".palette-input").fill("Lab Box")
    page.locator(".palette-option").filter(has_text="Lab Box").first.click()
    expect(notice).to_contain_text("too large")
    check(page.evaluate("loadRecent().length") == 0, f"{mode}: blocked activations never enter Recent")

    page.evaluate("localStorage.setItem('orbit:rdp-launch', 'download')")
    page.goto(base + "#group/alpha", wait_until="load")
    page.reload(wait_until="load")
    if not mode.startswith("remote"):
        with page.expect_download() as download:
            map_node.click()
        profile = Path(download.value.path()).read_bytes()
        check(len(profile) > 12000 and profile.startswith(b"full address:s:lab-box\r\nusername:s:"),
              f"{mode}: Download mode produces the full profile")
    else:
        expect(map_node).not_to_have_attribute("data-rdp-too-large", "true")
    print(f"PASS F26 oversized RDP preset ({mode})")


def f30_workspace_pins(ctx):
    page, mode = ctx.page, ctx.mode
    install_team_fixture(ctx, {"groups": [
        {"id": "earlier", "name": "Earlier Team", "links": [{"name": "Welcome", "url": "https://example.test/welcome"}]},
        {"id": "ops", "name": "Ops", "links": [{"name": "Team Pins", "type": "group", "moons": [
            {"name": "Team Link", "url": "https://example.test/team"},
        ]}]},
    ]})
    fresh(ctx)
    page.evaluate("localStorage.setItem('orbit:animations', 'false')")
    page.reload(wait_until="load")
    save_map_js(page, """const alpha = next.find(sun => sun.id === 'alpha');
      alpha.links[0] = {name: 'Main Pins', type: 'group', moons: [
        {name: 'Main Link', url: 'https://example.test/main'}]};
      while (alpha.links.length < 8) {
        const index = alpha.links.length;
        alpha.links.push({name: `Extra ${index}`, url: `https://example.test/${index}`});
      }
      alpha.links.push({name: 'Overflow Pins', type: 'group', moons: [
        {name: 'Overflow Link', url: 'https://example.test/overflow'}]});""")
    add_workspace(page, "Work", "A copy of this workspace")
    save_map_js(page, """const alpha = next.find(sun => sun.id === 'alpha');
      alpha.links[0].name = 'Work Pins';
      alpha.links[0].moons[0].name = 'Work Link';""")
    add_workspace(page, "Other", "An empty map")
    picker = page.locator("#workspace-switch")
    sun = page.get_by_role("button", name="Open Alpha system", exact=False)

    def group(name):
        return page.locator("button.group-planet").filter(has_text=name)

    def pin(name, key=None):
        button = group(name)
        if page.locator(".home-view:not(.list-view)").count():
            hub = page.get_by_role("button", name="Open team Ops system", exact=False) if name == "Team Pins" else sun
            hub.hover()
        if key:
            button.press(key)
        else:
            button.click()
        expect(button).to_have_attribute("aria-expanded", "true")
        if key == "ArrowDown":
            expect(button.locator("..").locator(".moon-link").first).to_be_focused()
        picker.focus()
        page.mouse.move(20, 200)

    def pinned(name, link):
        button = group(name)
        expect(button, f"{mode}: {name} is restored").to_have_attribute("aria-expanded", "true", timeout=2000)
        expect(button.locator("..").get_by_text(link, exact=True)).to_be_visible()
        check(button.evaluate("el => getComputedStyle(el).boxShadow.includes('0px 0px 0px 2px')"),
              f"{mode}: {name} has the pin ring")

    picker.select_option("main")
    before = page.evaluate("JSON.stringify(localStorage)")
    pin("Main Pins")
    pinned("Main Pins", "Main Link")
    check(page.evaluate("JSON.stringify(localStorage)") == before, f"{mode}: pinning writes no preferences")
    picker.select_option("work")
    expect(group("Work Pins")).to_have_attribute("aria-expanded", "false")
    pin("Work Pins")
    check(not popups(page, lambda: picker.select_option("main")), f"{mode}: restoring a pin opens no tabs")
    pinned("Main Pins", "Main Link")
    expect(picker).to_be_focused()
    picker.select_option("work")
    pinned("Work Pins", "Work Link")

    def palette(text, mouse=False):
        page.keyboard.press("Control+k")
        page.locator(".palette-input").fill(text)
        if mouse:
            page.locator(".palette-option").filter(has_text=text).first.click()
        else:
            page.keyboard.press("Enter")

    open_settings(page)
    page.locator(".workspace-row").filter(has_text="Main").get_by_role("button", name="Switch").click()
    close_menu(page)
    pinned("Main Pins", "Main Link")
    page.locator("#view-toggle").click()
    expect(page.locator(".galaxy-list")).to_contain_text("Main Pins")
    palette("Switch to workspace: Work", mouse=True)
    expect(page.locator(".galaxy-list")).to_contain_text("Work Pins")
    page.locator("#view-toggle").click()
    pinned("Work Pins", "Work Link")

    finder = page.locator("#quick-find")
    finder.fill("pins")
    palette("Switch to workspace: Main")
    expect(finder).to_have_value("pins")
    expect(group("Main Pins")).to_be_hidden()
    page.mouse.click(20, 200)
    finder.focus()
    page.keyboard.press("Escape")
    pinned("Main Pins", "Main Link")
    page.locator("#edit-toggle").click()
    expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")
    picker.select_option("work")
    expect(group("Work Pins")).to_have_attribute("aria-expanded", "false")
    page.locator("#edit-done").click()
    pinned("Work Pins", "Work Link")
    picker.select_option("main")

    sun.click()
    expect(page.locator(".detail-heading")).to_contain_text("Alpha")
    pinned("Main Pins", "Main Link")
    # Merely returning focus to a moon in another group leaves Main's pin alone.
    overflow = group("Overflow Pins")
    overflow.focus()
    overflow_link = overflow.locator("..").get_by_text("Overflow Link", exact=True)
    overflow_link.focus()
    page.keyboard.press("e")
    expect(page.locator(".editor-pane")).to_contain_text("Edit Overflow Link")
    close_menu(page)
    expect(overflow_link).to_be_focused()
    expect(overflow).to_have_attribute("aria-expanded", "false")
    pinned("Main Pins", "Main Link")
    pin("Overflow Pins", "Enter")
    expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")
    palette("Switch to workspace: Work", mouse=True)
    expect(page.locator(".detail-heading")).to_contain_text("Alpha")
    pinned("Work Pins", "Work Link")
    picker.select_option("main")
    pinned("Overflow Pins", "Overflow Link")
    picker.select_option("other")
    expect(page.locator(".home-view")).to_be_visible()
    picker.select_option("main")
    expect(overflow).to_have_count(0)
    sun.click()
    pinned("Overflow Pins", "Overflow Link")

    page.locator(".back-link").click()
    finder.fill("Main Pins")
    page.locator("button.find-item").filter(has_text="Main Pins").click()
    expect(group("Main Pins")).to_be_focused()
    pinned("Main Pins", "Main Link")
    expect(overflow).to_have_attribute("aria-expanded", "false")

    def check_dismissal(action):
        before = page.evaluate("JSON.stringify(localStorage)")
        action()
        expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")
        check(page.evaluate("JSON.stringify(localStorage)") == before, f"{mode}: dismissal writes no preferences")
        picker.select_option("work")
        picker.select_option("main")
        expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")

    check_dismissal(group("Main Pins").click)
    pin("Main Pins", "ArrowDown")
    check_dismissal(lambda: page.mouse.click(20, 200))
    pin("Main Pins", "Enter")
    check_dismissal(lambda: page.keyboard.press("Escape"))
    group("Main Pins").hover()
    group("Main Pins").focus()
    expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")
    picker.select_option("work")
    picker.select_option("main")
    expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")

    alpha = "const alpha = next.find(sun => sun.id === 'alpha');"
    pin("Main Pins")
    save_map_js(page, "next.find(sun => sun.id === 'beta').name = 'Renamed Beta'")
    pinned("Main Pins", "Main Link")
    save_map_js(page, alpha + "[alpha.links[0], alpha.links[1]] = [alpha.links[1], alpha.links[0]]")
    expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")
    pin("Main Pins")
    save_map_js(page, alpha + """alpha.links[1] = {name: 'Main Pins', type: 'group', moons: [
      {name: 'Replacement Link', url: 'https://example.test/replacement'}]};""")
    expect(group("Main Pins")).to_have_attribute("aria-expanded", "false")
    pin("Main Pins")
    save_map_js(page, alpha + "alpha.links.splice(1, 1)")
    expect(page.locator(".pinned")).to_have_count(0)
    save_map_js(page, alpha + """const twin = {name: 'Twin', type: 'group', moons: [
        {name: 'Twin Link', url: 'https://example.test/twin'}]};
      alpha.links.unshift(twin, twin);""")
    page.locator(".back-link").click()
    sun.hover()
    group("Twin").first.click()
    expect(group("Twin").first).to_have_attribute("aria-expanded", "true")
    picker.select_option("work")
    picker.select_option("main")
    expect(page.locator(".pinned")).to_have_count(0)

    def hide_team(name):
        open_editor(page)
        tree(page, "editor-tree-sun", name).click()
        page.get_by_role("button", name="Hide this team sun", exact=True).click()
        close_menu(page)

    pin("Team Pins")
    hide_team("Earlier Team")
    pinned("Team Pins", "Team Link")
    expect(group("Team Pins")).to_have_attribute("data-sun", "0")
    hide_team("Ops")
    expect(group("Team Pins")).to_have_count(0)
    open_settings(page)
    page.locator(".team-settings .editor-list-row").filter(has_text="Ops").get_by_role("button", name="Show").click()
    close_menu(page)
    pinned("Team Pins", "Team Link")
    reset_to_file_data(page)
    expect(group("Team Pins")).to_have_attribute("aria-expanded", "false")

    picker.select_option("work")
    pin("Team Pins")
    picker.select_option("main")
    open_settings(page)
    page.locator(".workspace-row").filter(has_text="Work").get_by_role("button", name="Remove").click()
    close_menu(page)
    add_workspace(page, "Work", "An empty map")
    expect(group("Team Pins")).to_have_attribute("aria-expanded", "false")
    pin("Team Pins")
    check(page.evaluate("localStorage.getItem('orbit:workspace')") == "work",
          f"{mode}: the active workspace preference is saved")
    page.reload(wait_until="load")
    expect(picker).to_have_value("work")
    expect(group("Team Pins")).to_have_attribute("aria-expanded", "false")
    print(f"PASS F30 workspace pins ({mode})")


def f30_group_planets(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    open_editor(page)
    tree(page, "editor-tree-sun", "Alpha").click()
    tree(page, "editor-tree-planet", "Docs Portal").click()
    check(page.locator(".editor-section-title").inner_text() == "Moons" and
          page.get_by_role("button", name="Add moon", exact=True).count() == 1,
          f"{mode}: an ordinary planet keeps its Moons heading and Add moon action")
    tree(page, "editor-tree-sun", "Alpha").click()
    page.get_by_role("button", name="Add planet", exact=True).click()
    page.get_by_label("Planet name").fill("Monitoring")
    page.get_by_label("Kind", exact=True).select_option("group", timeout=5000)
    check(not page.get_by_label("Destination URL").is_visible() and
          not page.get_by_text("Favorite (shown at the top of the Galaxy)").is_visible(),
          f"{mode}: a group has no destination or favorite field")
    page.get_by_role("button", name="Add planet", exact=True).click()
    check(page.locator(".editor-pane").get_by_text("No links yet", exact=True).is_visible(), f"{mode}: empty groups are allowed")
    check(page.locator(".editor-section-title").inner_text() == "Links (Moons)" and
          page.get_by_role("button", name="Add moon", exact=True).count() == 1 and
          page.get_by_role("button", name="Add link", exact=True).count() == 0,
          f"{mode}: a group labels its children Links (Moons) and offers Add moon")
    for name, path in (("Dashboard", "/ok/"), ("Metrics", "/ok/guide.html")):
        page.get_by_role("button", name="Add moon", exact=True).click()
        page.get_by_label("Moon name").fill(name)
        page.get_by_label("Destination URL").fill(ctx.target + path)
        page.locator("button[form='item-editor-form']").click()
        tree(page, "editor-tree-planet", "Monitoring").click()
    check(page.locator(".editor-section-title").inner_text() == "Links (Moons)" and
          page.get_by_role("button", name="Add moon", exact=True).count() == 1 and
          [moon["name"] for moon in stored(page)[0]["links"][-1]["moons"]] == ["Dashboard", "Metrics"],
          f"{mode}: saving moons returns to the group with its clarified labels")

    def export(button):
        if mode.startswith("remote"):
            return page.get_by_role("button", name=button, exact=True).evaluate(
                "node => OrbitTest.captureDownload(() => node.click())")
        return download_json(page, button)

    exported_item = export("Export planet")
    check(exported_item["item"]["type"] == "group", f"{mode}: planet export keeps the group")
    exported_link = export("Export Dashboard")
    check(exported_link["kind"] == "moon" and exported_link["item"]["name"] == "Dashboard",
          f"{mode}: the group exports individual links from their rows")
    pack = export("Share links as a pack")
    check([link["name"] for link in pack["links"]] == ["Dashboard", "Metrics"],
          f"{mode}: a shared group becomes a pack of its links")
    tree(page, "editor-tree-sun", "Alpha").click()
    check(export("Export Monitoring") == exported_item, f"{mode}: the sun list exports the group and its links")
    close_menu(page)

    def check_group_preview(group, links, view, sun=None):
        def hover():
            if sun is not None:
                sun.hover()
            group.hover()

        def show_links(message):
            expect(links).to_have_count(2)
            for link in links.all():
                expect(link, f"{mode}: {view} {message}").to_be_visible(timeout=2000)

        def ring():
            return group.evaluate("el => getComputedStyle(el).boxShadow.includes('0px 0px 0px 2px')")

        page.mouse.move(20, 200)
        expect(links.first).to_be_hidden()
        hover()
        show_links("hover shows group links")
        check(group.get_attribute("aria-expanded") == "false" and not ring(),
              f"{mode}: {view} hover leaves the group unpinned and has no pin ring")
        page.mouse.move(20, 200)
        expect(links.first).to_be_hidden()

        if sun is not None:
            sun.focus()
        group.focus()
        show_links("keyboard focus shows group links")
        check(group.get_attribute("aria-expanded") == "false", f"{mode}: {view} focus leaves the group unpinned")
        group.blur()
        expect(links.first).to_be_hidden()

        def always_show(enabled):
            open_settings(page)
            page.get_by_role("checkbox", name="Always show moons").set_checked(enabled)
            close_menu(page)

        always_show(True)
        if sun is not None:
            sun.hover()
        show_links("Always show moons shows group links without hovering the group")
        check(not group.evaluate("el => el.matches(':hover, :focus')"), f"{mode}: {view} group is idle")
        always_show(False)

        hover()
        dashboard = links.filter(has_text="Dashboard")
        urls = popups(page, dashboard.click, expect=1)
        check(urls == [ctx.target + "/ok/"], f"{mode}: {view} a hovered link opens one tab ({urls})")
        page.mouse.click(20, 200)

        hover()
        check(popups(page, group.click) == [], f"{mode}: {view} ordinary clicks open no tabs")
        group.blur()
        page.mouse.move(20, 200)
        show_links("pinning keeps group links visible after moving away")
        check(group.get_attribute("aria-expanded") == "true" and ring(), f"{mode}: {view} a pinned group has a ring")
        hover()
        group.click()
        page.wait_for_timeout(250)  # the ring is a box-shadow, which fades out over 0.15 s
        check(group.get_attribute("aria-expanded") == "false" and not ring(),
              f"{mode}: {view} a second click unpins the group and removes the ring")
        group.click()
        page.mouse.click(20, 200)
        check(group.get_attribute("aria-expanded") == "false", f"{mode}: {view} clicking elsewhere unpins the group")

    galaxy_sun = page.get_by_role("button", name="Open Alpha system", exact=False)
    galaxy_sun.hover()
    group = page.locator(".group-planet").filter(has_text="Monitoring")
    group.wait_for()
    check(group.evaluate("el => el.tagName") == "BUTTON" and group.locator(".site-icon").count() == 0,
          f"{mode}: Galaxy draws a group button")
    links = group.locator("..").locator(".moon-link")
    check_group_preview(group, links, "Galaxy", galaxy_sun)
    galaxy_sun.hover()
    group.click()
    page.keyboard.press("Escape")
    check(group.get_attribute("aria-expanded") == "false", f"{mode}: Escape unpins the group")

    check("Monitoring" in search(page, "monitoring"), f"{mode}: Quick find includes the group")
    result = page.locator(".find-row").filter(has_text="Monitoring")
    check("Group in Alpha" in result.inner_text() and result.locator(".favorite-toggle").count() == 0,
          f"{mode}: group search results have no star")
    result.locator(".find-item").click()
    page.locator(".detail-heading").wait_for()
    group = page.locator(".detail-satellite.group-planet").filter(has_text="Monitoring")
    check(group.get_attribute("aria-expanded") == "true", f"{mode}: Quick find pins the group in its System")
    urls = popups(page, lambda: group.click(modifiers=["Shift"]), expect=1)
    notice = page.locator("#open-all-notice").inner_text()
    expected_urls = {ctx.target + "/ok", ctx.target + "/ok/guide.html"}
    opened_urls = {url.rstrip("/") for url in urls}
    check((len(urls) == 2 and opened_urls == expected_urls and notice == "Opened 2 tabs for Monitoring.") or
          (len(urls) == 1 and opened_urls == {ctx.target + "/ok"} and "blocked 1 tab" in notice),
          f"{mode}: Shift-click tries both moons ({urls}, {notice})")
    page.keyboard.press("Escape")
    group.blur()
    check_group_preview(group, group.locator("..").locator(".moon-link"), "System")
    group.focus()
    page.keyboard.press("Enter")
    check(group.get_attribute("aria-expanded") == "true", f"{mode}: Enter pins a focused group")

    open_editor(page)
    exported = export("Whole map (JSON)")
    upload_json(page, "Import a file", exported)
    page.get_by_role("button", name="Replace my map").click()
    upload_json(page, "Import a file", {"groups": [{"name": "Alpha", "links": [
        {"name": "MONITORING", "type": "group", "moons": [{"name": "Status Board", "url": ctx.target + "/status"}]},
    ]}]})
    check("adds 0 planets, 1 moon" in page.locator(".import-sun").inner_text(), f"{mode}: the picker matches the existing group")
    page.get_by_role("button", name="Merge into my map").click()
    page.reload(wait_until="load")
    saved = stored(page)[0]["links"]
    matching = [planet for planet in saved if planet.get("type") == "group"]
    check(len(matching) == 1 and [link["name"] for link in matching[0]["moons"]] == ["Dashboard", "Metrics", "Status Board"],
          f"{mode}: import and reload retain the group and its links")
    open_editor(page)
    tree(page, "editor-tree-sun", "Beta").click()
    upload_json(page, "Import planet", exported_item)
    page.get_by_role("button", name="Add planet", exact=True).click()
    copy = stored(page)[1]["links"][-1]
    check(copy == exported_item["item"], f"{mode}: planet import keeps the group and its links")
    page.get_by_label("Kind", exact=True).select_option("web")
    page.get_by_role("button", name="Save planet", exact=True).click()
    check("needs an http or https URL" in page.locator(".editor-error").inner_text(),
          f"{mode}: converting a group to a website requires a URL")
    page.get_by_label("Destination URL").fill("https://monitoring.example.test/")
    page.get_by_role("button", name="Save planet", exact=True).click()
    page.get_by_label("Kind", exact=True).select_option("group")
    DISMISS_NEXT.add(page)
    page.get_by_role("button", name="Save planet", exact=True).click()
    check(stored(page)[1]["links"][-1]["url"] == "https://monitoring.example.test/",
          f"{mode}: canceling the conversion preserves the website")
    page.get_by_role("button", name="Save planet", exact=True).click()
    check(stored(page)[1]["links"][-1] == copy, f"{mode}: confirmed conversion keeps all the group's links")
    close_menu(page)
    page.locator(".back-link").click()
    page.locator("#view-toggle").click()
    alpha = page.locator(".list-sun").filter(has=page.locator(".list-sun-name", has_text="Alpha"))
    heading = alpha.get_by_role("heading", name="Monitoring", exact=True)
    check(heading.is_visible() and alpha.get_by_role("link", name="Open Metrics in a new tab").is_visible(),
          f"{mode}: the Galaxy list shows a group heading with its links")
    page.locator("#view-toggle").click()
    page.locator(".home-hub").filter(has_text="Alpha").click()
    page.locator("#edit-toggle").click()
    group = page.locator(".detail-satellite.group-planet").filter(has_text="Monitoring")
    sun_index = int(group.get_attribute("data-sun"))
    drag_to(page, system_moon(page, sun_index, 0, 0), pt(group))
    check(stored(page)[0]["links"][-1]["moons"][-1]["name"] == "Guide", f"{mode}: drag a moon onto the group")
    press_and_start(page, pt(group))
    row = tray_row(page, "sun", sun_index + 1)
    page.mouse.move(*pt(row), steps=6)
    page.mouse.up()
    suns = stored(page)
    check(all(p.get("type") != "group" for p in suns[0]["links"]) and
          [moon["name"] for moon in suns[1]["links"][-1]["moons"]] == ["Dashboard", "Metrics", "Status Board", "Guide"],
          f"{mode}: drag the group to another sun with its links")
    page.locator("#edit-toggle").click()
    overflow_map = make_map(ctx.target)
    alpha_links = overflow_map["groups"][0]["links"]
    alpha_links.extend({"name": f"Extra planet {i}", "url": f"https://example.test/{i}"} for i in range(5))
    alpha_links.append(exported_item["item"])
    open_editor(page)
    upload_json(page, "Import a file", overflow_map)
    page.get_by_role("button", name="Replace my map").click()
    close_menu(page)
    page.goto(ctx.url.split("#")[0] + "#group/alpha", wait_until="load")
    overflow = page.locator(".more-links .overflow-planet").filter(has_text="Monitoring")
    check_group_preview(overflow.locator(".group-planet"), overflow.locator(".overflow-moon-link"), "More planets")
    print(f"PASS F30 group planets ({mode})")


def f31_edit_links_layout(ctx):
    page = ctx.page
    fresh(ctx)
    open_editor(page)
    pane = page.locator(".editor-pane")
    check(pane.locator(".editor-actions").first.locator("button").all_inner_texts() == ["Add sun", "Add a link"] and
          pane.locator(".editor-list").evaluate("el => el.previousElementSibling.textContent === 'Suns' && el.previousElementSibling.previousElementSibling.matches('.editor-actions')"),
          "the add actions come before the sun list")
    groups = pane.locator(".editor-group")
    check(groups.locator("h4").all_text_contents() == ["Import", "Export", "Organize", "Start over"],
          "the groups appear in order")
    for i, labels in enumerate([["Import a file", "Link pack"], ["Whole map (JSON)", "Share favorites"],
                                ["Routines", "RDP presets", "Find duplicates", "Check links", "History"],
                                ["Reset to file data"]]):
        check(groups.nth(i).locator("button").all_inner_texts() == labels, f"expected buttons {labels}")
    check(page.get_by_role("button", name="Check links").is_enabled() == ctx.server_mode,
          "Check links can only run in server mode")
    planet = {"name": "Imported planet", "url": "https://example.test/"}
    sun = {"name": "Imported sun", "links": [planet]}
    cases = [
        ({"groups": [sun]}, "Review import"),
        ({"format": "orbit-item-v1", "kind": "sun", "item": sun}, "Review sun import"),
        ({"format": "orbit-item-v1", "kind": "planet", "item": planet}, "Review planet as sun"),
        ({"format": "orbit-item-v1", "kind": "moon", "item": planet}, "This file is a moon"),
        ({}, "This isn't an Orbit map"),
    ]
    for data, title in cases:
        with page.expect_file_chooser() as chooser:
            page.get_by_role("button", name="Import a file").click()
        chooser.value.set_files({"name": "orbit.json", "mimeType": "application/json", "buffer": json.dumps(data).encode()})
        pane.get_by_text(title).wait_for()
        if title.startswith("Review"):
            check(page.get_by_role("button", name="Replace my map").count() == (title == "Review import"),
                  "only whole-map imports can replace the map")
            page.get_by_role("button", name="Cancel").click()
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import a file").click()
    chooser.value.set_files({"name": "bookmarks.html", "mimeType": "text/html", "buffer": BOOKMARKS.encode()})
    pane.get_by_text("Review bookmarks").wait_for()
    check(page.get_by_role("button", name="Replace my map").count() == 0, "bookmarks merge only")
    print(f"PASS F31 Edit links layout and import ({ctx.mode})")


def f32_button_tips(ctx):
    page = ctx.page
    fresh(ctx)
    open_editor(page)
    tip = page.get_by_role("tooltip")
    add = page.get_by_role("button", name="Add sun", exact=True)
    link = page.get_by_role("button", name="Add a link", exact=True)
    add.hover()
    page.wait_for_timeout(500)
    check(not tip.is_visible(), "the normal delay has not elapsed")
    link.hover()
    page.wait_for_timeout(500)
    check(not tip.is_visible(), "the delay restarts for the next button")
    tip.wait_for(timeout=900)
    box = tip.bounding_box()
    check(box["x"] >= 8 and box["x"] + box["width"] <= page.evaluate("innerWidth") - 8,
          "tooltip remains inside the viewport")
    page.keyboard.press("Escape")
    check(not tip.is_visible() and page.locator("#menu-overlay").is_visible(), "Escape only hides the visible tip")
    page.locator(".editor-back").focus()
    page.keyboard.press("Tab")
    tip.wait_for(timeout=1300)
    check(add.evaluate("el => el === document.activeElement"), "keyboard focus shows a tip")
    for value in ("off", "slow"):
        close_menu(page)
        page.locator("#settings-trigger").click()
        page.locator('[data-menu-panel="Settings"]').click()
        page.get_by_role("combobox", name="Button tips").select_option(value)
        page.get_by_role("button", name="Edit links").click()
        add.hover()
        page.wait_for_timeout(1000)
        check(not tip.is_visible(), f"{value} shows no tip after one second")
        if value == "off":
            check("Create a new sun" in add.evaluate("""el => document.getElementById(el.getAttribute("aria-describedby")).textContent"""),
                  "the description is available with tips off")
            page.locator(".editor-back").focus()
            page.keyboard.press("Tab")
            page.wait_for_timeout(900)
            check(not tip.is_visible(), "tips off also disables visual tips from keyboard focus")
        else:
            tip.wait_for(timeout=850)
    page.reload(wait_until="load")
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    check(page.get_by_role("combobox", name="Button tips").input_value() == "slow", "the setting survives a reload")
    print(f"PASS F32 Button tips ({ctx.mode})")


def f33_edit_from_map(ctx):
    page = ctx.page
    fresh(ctx)
    # Make an ordinary and a group planet available together in the Galaxy.
    data = ctx.data
    data["groups"][0]["links"].append({"name": "Monitoring", "type": "group", "moons": [
        {"name": "Dashboard", "url": "https://monitor.example.test/"}]})
    page.evaluate("(map) => localStorage.setItem('orbit:map:v1', JSON.stringify(map))", data)
    page.reload(wait_until="load")
    alpha = page.locator(".home-hub").filter(has_text="Alpha")
    alpha.wait_for()
    pencil = page.locator(".map-edit-button")
    title = page.locator(".editor-header h3")

    def edit_from(item, name, heading, close="back"):
        item.hover()
        pencil.wait_for(timeout=2000)
        check(pencil.get_attribute("aria-label") == name, f"the hover button is for {name}")
        pencil.click()
        title.get_by_text(heading, exact=True).wait_for()
        if close:
            page.locator(".editor-back" if close == "back" else "#menu-close").click()
            page.locator("#menu-overlay").wait_for(state="hidden")
            check(item.evaluate("el => el === document.activeElement"), f"focus returns to {name}")

    alpha.hover()
    page.wait_for_timeout(400)
    check(not pencil.is_visible(), "the pencil waits for the hover delay")
    edit_from(alpha, "Edit Alpha", "Edit Alpha")
    planet = page.locator(".home-satellite").filter(has_text="Docs Portal")
    edit_from(planet, "Edit Docs Portal and its moons", "Edit Docs Portal", close=None)
    check(page.locator(".editor-pane .editor-list-row").filter(has_text="Guide").count() == 1, "the planet editor lists its moons")
    page.locator(".editor-pane .editor-list-row").filter(has_text="Guide").get_by_role("button", name="Edit").click()
    page.locator(".editor-back").click()
    title.get_by_text("Edit Docs Portal", exact=True).wait_for()
    page.locator("#menu-close").click()
    check(planet.evaluate("el => el === document.activeElement"), "closing after deeper navigation restores focus")
    moon = planet.locator("..").locator(".moon-link").filter(has_text="Guide")
    planet.hover()
    edit_from(moon, "Edit Guide", "Edit Guide", close="close")
    group = page.locator(".home-satellite.group-planet").filter(has_text="Monitoring")
    group.click()
    check(group.get_attribute("aria-expanded") == "true", "the group is pinned")
    edit_from(group, "Edit Monitoring and its links", "Edit Monitoring")
    check(group.get_attribute("aria-expanded") == "true", "the pencil leaves the group pinned")
    ops = page.locator(".home-hub").filter(has_text="Ops")
    edit_from(ops, "View Ops", "Ops (team)", close=None)
    check("read-only" in page.locator(".editor-pane").inner_text(), "a team sun opens read-only")
    page.locator("#menu-close").click()

    alpha.click()
    hub = page.locator(".detail-hub")
    edit_from(hub, "Edit Alpha", "Edit Alpha")
    system_planet = page.locator(".detail-satellite").filter(has_text="Docs Portal")
    system_planet.focus()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("e")
    title.get_by_text("Edit Guide", exact=True).wait_for()
    page.get_by_role("textbox", name="Moon name").fill("Renamed Guide")
    page.get_by_role("button", name="Save moon").click()
    title.get_by_text("Edit Renamed Guide", exact=True).wait_for()
    page.locator(".editor-back").click()
    saved_moon = page.locator(".moon-link").filter(has_text="Renamed Guide")
    check(saved_moon.evaluate("el => el === document.activeElement"), "Back restores focus after a save redraws the map")
    page.locator("#edit-toggle").click()
    system_planet.hover()
    system_planet.focus()
    page.keyboard.press("e")
    page.wait_for_timeout(1000)
    check(not pencil.is_visible() and not page.locator(".map-remove-button").is_visible() and
          page.locator("#menu-overlay").is_hidden(), "Edit mode suppresses the hover buttons and E")
    page.locator("#edit-toggle").click()
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    page.get_by_role("combobox", name="Button tips").select_option("off")
    page.locator("#menu-close").click()
    hub.hover()
    pencil.wait_for(timeout=1300)
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    page.get_by_role("checkbox", name="Edit buttons on hover").uncheck()
    page.locator("#menu-close").click()
    hub.hover()
    page.wait_for_timeout(1000)
    check(not pencil.is_visible() and not page.locator(".map-remove-button").is_visible(),
          "the setting disables both hover buttons")
    system_planet.focus()
    page.keyboard.press("e")
    title.get_by_text("Edit Docs Portal", exact=True).wait_for()
    page.locator(".editor-back").click()
    check(system_planet.evaluate("el => el === document.activeElement"), "E still works and returns focus")
    page.locator("#quick-find").focus()
    page.keyboard.press("e")
    check(page.locator("#quick-find").input_value() == "e" and page.locator("#menu-overlay").is_hidden(), "E types normally in Quick find")
    print(f"PASS F33 Edit from the map ({ctx.mode})")


def f34_remove_map_items(ctx):
    page = ctx.page
    fresh(ctx)
    prompts = []
    page.on("dialog", lambda dialog: prompts.append(dialog.message))
    notice = page.locator("#map-removal-notice")
    pencil = page.locator(".map-edit-button")
    trash = page.locator(".map-remove-button")
    undo = notice.get_by_role("button", name="Undo removal")

    def remove(item, name, cancel=False):
        item.hover()
        button = page.get_by_role("button", name=f"Remove {name}", exact=True)
        button.wait_for(timeout=2000)
        check(button.bounding_box()["y"] > pencil.bounding_box()["y"], "the trash button sits below the pencil")
        if cancel:
            DISMISS_NEXT.add(page)
        button.click()

    team = page.locator(".home-hub").filter(has_text="Ops")
    team.hover()
    pencil.wait_for()
    check(trash.count() == 0, "team items only offer View")

    alpha = page.locator(".home-hub").filter(has_text="Alpha")
    alpha.click()
    hub = page.locator(".detail-hub")
    planet = page.locator(".detail-satellite").filter(has_text="Docs Portal")
    moon = page.locator(".moon-link").filter(has_text="Guide")
    planet.hover()
    remove(moon, "Guide", cancel=True)
    check(prompts[-1] == "Remove Guide?" and moon.count() == 1 and not notice.is_visible(),
          "cancelling a map removal leaves the item in place")
    planet.hover()
    remove(moon, "Guide")
    check(moon.count() == 0 and "Guide" in notice.inner_text(), "removing a moon shows its map undo")
    page.reload(wait_until="load")
    undo.click()
    check(moon.count() == 1 and not notice.is_visible(), "map Undo restores the moon")

    remove(planet, "Docs Portal")
    check("2 moons" in prompts[-1] and planet.count() == 0, "a planet prompt counts its moons")
    undo.click()
    check(planet.count() == 1 and moon.count() == 1, "map Undo restores the planet and its moons")
    remove(hub, "Alpha")
    check("3 planets" in prompts[-1] and "5 moons" in prompts[-1], "a sun prompt counts its planets and moons")
    check(alpha.count() == 0 and not page.evaluate("location.hash"), "removing the current sun returns to the Galaxy")
    undo.click()
    alpha.wait_for()

    open_editor(page)
    tree(page, "editor-tree-moon", "Guide").click()
    DISMISS_NEXT.add(page)
    page.get_by_role("button", name="Remove moon").click()
    check(prompts[-1] == "Remove Guide?" and tree(page, "editor-tree-moon", "Guide").count() == 1,
          "editor removal prompts by default too")
    close_menu(page)
    page.locator("#settings-trigger").click()
    page.locator('[data-menu-panel="Settings"]').click()
    preference = page.get_by_role("checkbox", name="Confirm before deleting")
    check(preference.is_checked(), "confirmation is on by default")
    preference.uncheck()
    close_menu(page)
    page.reload(wait_until="load")
    alpha.wait_for()
    before = len(prompts)
    remove(alpha, "Alpha")
    check(len(prompts) == before and alpha.count() == 0, "map removal skips confirmation after reloading the preference")
    undo.click()
    open_editor(page)
    tree(page, "editor-tree-moon", "Guide").click()
    page.get_by_role("button", name="Remove moon").click()
    check(len(prompts) == before and tree(page, "editor-tree-moon", "Guide").count() == 0,
          "editor removal shares the same preference")
    check(not notice.is_visible(), "the map notice hides while the editor offers Undo")
    page.locator(".editor-undo").get_by_role("button", name="Undo removal").click()
    check(tree(page, "editor-tree-moon", "Guide").count() == 1, "editor Undo restores the moon")
    DISMISS_NEXT.add(page)
    page.get_by_role("button", name="Reset to file data").click()
    check(len(prompts) == before + 1 and "Main's edits" in prompts[-1] and "default links" in prompts[-1],
          "reset still asks for confirmation")
    print(f"PASS F34 Remove map items ({ctx.mode})")


def f34_moon_undo_identity(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    save_map_js(page, """const { name, url } = next[1].links[0];
        next[1].links.push({ name, url, moons: [] })""")
    open_editor(page)
    tree(page, "editor-tree-moon", "Guide").click()
    page.get_by_role("button", name="Remove moon", exact=True).click()
    tree(page, "editor-tree-planet", "Docs Portal").click()
    page.get_by_role("button", name="Move planet", exact=True).click()
    page.get_by_role("button", name="Move down", exact=True).click()
    page.get_by_role("textbox", name="Planet name").fill("Renamed Docs")
    page.get_by_role("button", name="Save planet", exact=True).click()
    page.reload(wait_until="load")
    open_editor(page)
    page.locator(".editor-undo").get_by_role("button", name="Undo removal").click()
    links = stored(page)[0]["links"]
    renamed = next(planet for planet in links if planet["name"] == "Renamed Docs")
    twin = next(planet for planet in links if planet["name"] == "Docs Portal")
    check([moon["name"] for moon in renamed["moons"]] == ["Guide", "Broken Page"] and not twin["moons"],
          f"{mode}: Undo restores Guide to the renamed parent after reload")
    exported = capture_download(page, "OrbitTest.actions.exportMap()")
    check(all("planetId" not in planet for sun in exported["groups"] for planet in sun["links"]),
          f"{mode}: exported maps omit browser-local planet IDs")
    print(f"PASS F34 moon undo identity ({mode})")


def f35_item_editor_toolbar(ctx):
    page = ctx.page
    fresh(ctx)
    open_editor(page)
    tree(page, "editor-tree-sun", "Alpha").click()
    row = page.locator(".editor-list-row").filter(has_text="Docs Portal")
    edit = row.get_by_role("button", name="Edit", exact=True)
    check(edit.inner_text().strip() == "" and edit.locator("svg.icon-pencil").count() == 1, "the planet row uses an icon with its Edit name")
    edit.click()
    header = page.locator(".editor-header")
    save = header.get_by_role("button", name="Save planet", exact=True)
    export = header.get_by_role("button", name="Export planet", exact=True)
    move = header.get_by_role("button", name="Move planet", exact=True)
    remove = header.get_by_role("button", name="Remove planet", exact=True)
    for action in (save, export, move, remove):
        check(action.is_visible(), "the planet action is available at the top")
    check(save.locator("svg.icon-save").count() == 1 and "Save planet" in save.inner_text(), "Save has an icon and a label")
    export.hover()
    page.get_by_role("tooltip").filter(has_text="Export planet").wait_for(timeout=2000)

    original_viewport = page.viewport_size
    page.set_viewport_size({"width": 950, "height": 580})
    pane = page.locator(".editor-pane")
    pane.evaluate("el => el.scrollTop = el.scrollHeight")
    check(pane.evaluate("el => el.scrollTop") > 50, "the editor pane actually scrolls")
    check(abs(header.bounding_box()["y"] - pane.bounding_box()["y"]) < 24, "the action bar stays at the top")
    page.set_viewport_size(original_viewport)

    move.focus()
    page.keyboard.press("Enter")
    check(header.get_by_role("button", name="Move up", exact=True).is_disabled(), "the first planet can't move up")
    check(header.get_by_role("button", name="Move down", exact=True).is_enabled(), "the planet can move down")
    check(header.get_by_role("button", name="Move to another sun").is_visible(), "the cross-sun move is offered")
    page.keyboard.press("Escape")
    check(page.locator("#menu-overlay").is_visible() and not header.get_by_role("button", name="Move down").is_visible(),
          "Escape closes the Move choices and leaves the editor open")
    page.get_by_role("textbox", name="Planet name").fill("Renamed Portal")
    save.click()
    check(header.get_by_role("heading", name="Edit Renamed Portal").is_visible(), "the header submit saves the planet")
    row = page.locator(".editor-list-row").filter(has_text="Guide")
    row.get_by_role("button", name="Edit", exact=True).click()
    check(header.get_by_role("button", name="Save moon", exact=True).is_visible() and
          header.get_by_role("button", name="Export moon", exact=True).is_visible() and
          header.get_by_role("button", name="Copy moon", exact=True).is_visible(),
          "the moon's actions are also at the top")
    header.get_by_role("button", name="Move moon", exact=True).click()
    header.get_by_role("button", name="Move down", exact=True).click()
    check(stored(page)[0]["links"][0]["moons"][1]["name"] == "Guide", "the menu moves the moon")
    DISMISS_NEXT.add(page)
    header.get_by_role("button", name="Remove moon", exact=True).click()
    check(header.get_by_role("heading", name="Edit Guide").is_visible(), "Remove still asks before deleting")
    print(f"PASS F35 Item editor toolbar ({ctx.mode})")


def f36_sun_row_actions(ctx):
    page = ctx.page
    fresh(ctx)
    open_editor(page)
    rows = page.locator(".editor-pane .editor-list-row")
    ops = rows.filter(has_text="Ops")
    alpha = rows.filter(has_text="Alpha")
    beta = rows.filter(has_text="Beta")

    check(ops.get_by_role("button").count() == 2 and
          ops.get_by_role("button", name="View", exact=True).locator("svg.icon-eye").count() == 1,
          "the team row offers just its View and Export icons")
    check(alpha.get_by_role("button").count() == 5 and
          alpha.get_by_role("button", name="Edit", exact=True).locator("svg.icon-pencil").count() == 1,
          "a personal sun row has all five icons")

    for row, name in ((ops, "Ops"), (alpha, "Alpha")):
        label = f"Export {name}"
        button = row.get_by_role("button", name=label, exact=True)
        data = (button.evaluate("node => OrbitTest.captureDownload(() => node.click())")
                if ctx.mode.startswith("remote") else download_json(page, label))
        check(data["kind"] == "sun" and data["item"]["name"] == name and len(data["item"]["links"]) > 0,
              "row export downloads the selected sun with its planets")
        check(page.get_by_role("heading", name="Edit links", exact=True).is_visible(),
              "row export stays in the sun list")

    up = alpha.get_by_role("button", name="Move Alpha up", exact=True)
    down = alpha.get_by_role("button", name="Move Alpha down", exact=True)
    check(up.is_disabled() and beta.get_by_role("button", name="Move Beta down", exact=True).is_disabled(),
          "a personal sun can't move above the team sun or beyond the end")
    down.click()
    check([sun["name"] for sun in stored(page)] == ["Beta", "Alpha"] and
          page.locator(".hub-name").all_inner_texts() == ["Ops", "Beta", "Alpha"],
          "the arrow saves the new order and updates the Galaxy")
    check(up.is_enabled() and down.is_disabled(), "the available directions update after moving")
    close_menu(page)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.locator(".hub-name").all_inner_texts() == ["Ops", "Beta", "Alpha"], "the saved order survives reload")
    open_editor(page)
    up.click()
    check([sun["name"] for sun in stored(page)] == ["Alpha", "Beta"], "the up arrow also saves")

    remove = alpha.get_by_role("button", name="Remove Alpha", exact=True)
    DISMISS_NEXT.add(page)
    remove.click()
    check(alpha.count() == 1, "cancelling removal leaves the sun in the list")
    remove.click()
    check(alpha.count() == 0 and [sun["name"] for sun in stored(page)] == ["Beta"],
          "the trash icon removes the sun and its descendants")
    page.get_by_role("button", name="Undo removal", exact=True).click()
    check(alpha.count() == 1 and stored(page)[0]["links"][0]["moons"][0]["name"] == "Guide",
          "Undo restores the sun in place with its planets and moons")
    print(f"PASS F36 Sun row actions ({ctx.mode})")


def f37_child_row_actions(ctx):
    page = ctx.page
    fresh(ctx)
    data = ctx.data
    data["groups"][0]["links"].append({"name": "Monitoring", "type": "group", "moons": [
        {"name": "Dashboard", "url": "https://monitor.example.test/"}]})
    page.evaluate("(map) => localStorage.setItem('orbit:map:v1', JSON.stringify(map))", data)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    open_editor(page)
    editor = page.locator(".editor-pane")
    rows = editor.locator(".editor-list-row")

    def row_action(item, label):
        return rows.filter(has_text=item).get_by_role("button", name=label, exact=True)

    def export(label):
        button = editor.get_by_role("button", name=label, exact=True)
        return (button.evaluate("node => OrbitTest.captureDownload(() => node.click())")
                if ctx.mode.startswith("remote") else download_json(page, label))

    tree(page, "editor-tree-sun", "Alpha").click()
    sun_name = editor.get_by_role("textbox", name="Sun name")
    sun_name.fill("Unsaved sun name")
    down = row_action("Docs Portal", "Move Docs Portal down")
    down.wait_for(timeout=2000)
    check(rows.filter(has_text="Docs Portal").get_by_role("button").count() == 5 and
          row_action("Docs Portal", "Move Docs Portal up").is_disabled(), "planet rows share the five-icon layout")
    down.click()
    check(stored(page)[0]["links"][1]["name"] == "Docs Portal" and sun_name.input_value() == "Unsaved sun name",
          "reordering planets saves the order and preserves the sun draft")
    DISMISS_NEXT.add(page)
    row_action("Docs Portal", "Remove Docs Portal").click()
    check(rows.filter(has_text="Docs Portal").count() == 1, "cancelling keeps the planet")
    row_action("Docs Portal", "Remove Docs Portal").click()
    check(sun_name.input_value() == "Unsaved sun name" and
          all(link["name"] != "Docs Portal" for link in export("Export sun")["item"]["links"]),
          "the sun draft remains open and its export reflects the removal")
    editor.get_by_role("button", name="Undo removal").click()
    check(stored(page)[0]["links"][1]["moons"][0]["name"] == "Guide" and
          sun_name.input_value() == "Unsaved sun name", "Undo restores the planet and its moons in the same editor")

    row_action("Docs Portal", "Edit").click()
    planet_name = editor.get_by_role("textbox", name="Planet name")
    planet_name.fill("Unsaved planet name")
    row_action("Guide", "Move Guide down").click()
    check(stored(page)[0]["links"][1]["moons"][1]["name"] == "Guide" and
          planet_name.input_value() == "Unsaved planet name", "moving a moon preserves the planet draft")
    row_action("Guide", "Remove Guide").click()
    check([moon["name"] for moon in export("Export planet")["item"]["moons"]] == ["Broken Page"],
          "toolbar export uses the saved moons")
    editor.get_by_role("button", name="Undo removal").click()
    check(planet_name.input_value() == "Unsaved planet name" and
          row_action("Guide", "Move Guide down").is_disabled(), "the last moon cannot move down after Undo")
    editor.get_by_role("button", name="Save planet").click()
    check(stored(page)[0]["links"][1]["name"] == "Unsaved planet name" and
          stored(page)[0]["links"][1]["moons"][1]["name"] == "Guide",
          "saving the parent keeps the updated child order without resurrecting stale data")

    tree(page, "editor-tree-planet", "Monitoring").click()
    check(row_action("Dashboard", "Move Dashboard up").is_disabled() and
          row_action("Dashboard", "Move Dashboard down").is_disabled(), "a group's only link can't be reordered")
    row_action("Dashboard", "Remove Dashboard").click()
    check(editor.get_by_text("No links yet", exact=True).is_visible() and
          not editor.get_by_role("button", name="Share links as a pack").is_visible(), "removing the last group link refreshes its actions")
    editor.get_by_role("button", name="Undo removal").click()
    check(editor.get_by_role("button", name="Share links as a pack").is_visible(), "Undo restores the group's share action")

    tree(page, "editor-tree-sun", "Ops").click()
    check(rows.filter(has_text="Runbook").get_by_role("button").count() == 2, "team planets show View and Export")
    row_action("Runbook", "View").click()
    check(rows.filter(has_text="Pager").get_by_role("button").count() == 2, "team moons show View and Export")
    print(f"PASS F37 Child row actions ({ctx.mode})")


# ---- F38 Lucide icons --------------------------------------------------------------

# Icon-like symbols that buttons and markers used before Lucide icons (prose arrows in
# sentences, sizes such as 1920 x 1080, and a sun's own emoji are not buttons' own text).
ICON_SCAN = r"""() => {
  const glyphs = /[✎⤓↑↓↕💾👁⧉↗☰◎⚙×★☆📁⚠▶→←]/u;
  const markers = '.editor-icon, .find-arrow, .broken-mark, .editor-tree-group, .list-favorite';
  const glyphText = [], noIcon = [], unnamed = [];
  for (const el of document.querySelectorAll(`button, a, [role=button], ${markers}`)) {
    // The menu's backdrop is a full-screen, unseen close target, not an icon button.
    if (!el.getClientRects().length || getComputedStyle(el).visibility === 'hidden' || el.matches('.menu-scrim')) continue;
    const own = el.matches(markers) ? el.textContent
      : [...el.childNodes].filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.data).join('');
    const label = `${el.tagName.toLowerCase()}.${String(el.className).split(' ')[0]} "${(el.getAttribute('aria-label') || own).trim().slice(0, 30)}"`;
    if (glyphs.test(own)) glyphText.push(label);
    if (el.matches('button, [role=button]') && !/[\p{L}\p{N}]/u.test(el.textContent || '')) {
      if (!el.querySelector('svg.icon')) noIcon.push(label);
      if (!el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby')) unnamed.push(label);
    }
  }
  const chips = [...document.querySelectorAll('.routine-chip')].filter(chip => getComputedStyle(chip, '::before').content.includes('▶'));
  return { glyphText, noIcon, unnamed, cssTrash: document.querySelectorAll('.trash-icon').length, cssPlay: chips.length };
}"""


def f38_lucide_icons(ctx):
    """Buttons and markers draw Lucide icons, never text symbols; icon-only buttons have an icon and a name."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    data = ctx.data
    data["groups"][0]["links"].append({"name": "Monitoring", "type": "group", "moons": [
        {"name": "Dashboard", "url": "https://monitor.example.test/"}]})
    page.evaluate("(map) => localStorage.setItem('orbit:map:v1', JSON.stringify(map))", data)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()

    def scan(where):
        found = page.evaluate(ICON_SCAN)
        check(not found["glyphText"], f"{mode}: {where}: no text symbols on buttons or markers ({found['glyphText']})")
        check(not found["noIcon"], f"{mode}: {where}: every icon-only button draws an icon ({found['noIcon']})")
        check(not found["unnamed"], f"{mode}: {where}: every icon-only button has a name ({found['unnamed']})")
        check(found["cssTrash"] == 0 and found["cssPlay"] == 0, f"{mode}: {where}: no CSS-drawn icons ({found})")

    toggle = page.locator("#view-toggle")
    check(toggle.locator("svg.icon-list").count() == 1, f"{mode}: the view toggle shows the list icon in orbits view")
    scan("Galaxy")
    toggle.click()
    page.locator(".galaxy-list, .list-sun").first.wait_for()
    check(toggle.locator("svg.icon-orbit").count() == 1, f"{mode}: the view toggle shows the orbit icon in list view")
    scan("list view")
    toggle.click()
    page.locator(".home-hub").first.wait_for()
    # The hover edit and remove buttons on a planet.
    # A team sun is read-only: its hover button is View (an eye) and there's no remove button.
    team_hub = page.locator(".team-card .home-hub").first
    if team_hub.count():
        team_hub.hover()
        page.locator(".map-edit-button").first.wait_for(state="visible", timeout=4000)
        check(page.locator(".map-edit-button svg.icon-eye").count() == 1 and page.locator(".map-remove-button").count() == 0,
              f"{mode}: a team sun's hover button is View, with an eye")
        page.mouse.move(5, 5)
    hub = page.locator(".home-hub").filter(has_text="Alpha")
    hub.hover()
    planet = page.locator(".home-orbit:hover .home-satellite").first
    planet.wait_for(state="visible")
    planet.hover()
    page.locator(".map-edit-button").first.wait_for(state="visible", timeout=4000)
    check(page.locator(".map-edit-button svg.icon-pencil").count() == 1 and
          page.locator(".map-remove-button svg.icon-trash-2").count() == 1, f"{mode}: map buttons draw pencil and trash")
    scan("map hover buttons")
    # Quick find: result arrows and the favorite star, filled once it's a favorite.
    page.mouse.move(5, 5)
    page.locator("#quick-find").fill("Guide")
    row = page.locator(".find-row").filter(has_text="Guide").first
    row.wait_for()
    star = row.locator(".favorite-toggle")
    fill = lambda: star.locator("svg.icon-star").evaluate("svg => getComputedStyle(svg).fill")
    check(star.locator("svg.icon-star").count() == 1 and fill() == "none", f"{mode}: an unfavorited star is an outline")
    star.click()
    star = page.locator(".find-row").filter(has_text="Guide").first.locator(".favorite-toggle")
    check(fill() not in ("none", ""), f"{mode}: a favorite's star is filled ({fill()})")
    scan("Quick find")
    page.locator("#quick-find").fill("")
    # The editor: sun list, a sun, a planet, a moon, and the tree's group marker.
    open_editor(page)
    scan("Edit links")
    check(page.locator(".editor-tree-group svg.icon-folder").count() >= 1, f"{mode}: the tree marks a group with a folder icon")
    page.locator(".editor-list-row").filter(has_text="Alpha").get_by_role("button", name="Edit", exact=True).click()
    page.locator(".editor-list-row").first.wait_for()
    scan("sun editor")
    page.locator(".editor-list-row").filter(has_text="Docs Portal").get_by_role("button", name="Edit", exact=True).click()
    page.locator(".editor-header h3").wait_for()
    scan("planet editor")
    moon_rows = page.locator(".editor-list-row")
    if moon_rows.count():
        moon_rows.first.get_by_role("button", name="Edit", exact=True).click()
        page.locator(".editor-header h3").wait_for()
        scan("moon editor")
    check(page.locator(".editor-back svg.icon-arrow-left").count() == 1, f"{mode}: Back has an arrow icon")
    close_menu(page)
    print(f"PASS F38 Lucide icons ({mode})")


# ---- F39 Change level: moon to planet, planet to moon ----------------------------

def f39_level_change(ctx):
    """The editor turns a moon into a planet and a moonless planet into a moon; drags show why not."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    # A favorite moon keeps its star when it becomes a planet.
    page.locator("#quick-find").fill("Broken")
    page.locator(".find-row").filter(has_text="Broken Page").first.locator(".favorite-toggle").click()
    page.locator("#quick-find").fill("")
    open_editor(page)

    # Moon editor: Make it a planet of... Beta.
    tree(page, "editor-tree-moon", "Broken Page").click()
    page.get_by_role("button", name="Move moon", exact=True).click()
    page.get_by_role("button", name="Make it a planet of…", exact=True).click()
    page.get_by_label("Make it a planet of", exact=True).select_option(label="Beta")
    page.get_by_role("button", name="Make it a planet", exact=True).click()
    page.locator(".editor-header h3").filter(has_text="Broken Page").wait_for()
    beta = stored(page)[1]
    check([planet["name"] for planet in beta["links"]] == ["Docs Mirror", "Wiki", "Broken Page"] and
          beta["links"][2]["moons"] == [] and beta["links"][2].get("favorite") is True,
          f"{mode}: Broken Page is Beta's last planet and still a favorite ({beta['links'][-1]})")
    check(page.get_by_label("Planet name", exact=True).input_value() == "Broken Page",
          f"{mode}: the planet editor opens at the new planet")
    check([moon["name"] for moon in stored(page)[0]["links"][0]["moons"]] == ["Guide"], f"{mode}: Docs Portal lost the moon")

    # Planet editor: Make it a moon of... is offered only for a planet without moons that isn't a group.
    tree(page, "editor-tree-planet", "Docs Portal").click()
    page.get_by_role("button", name="Move planet", exact=True).click()
    check(page.get_by_role("button", name="Make it a moon of…", exact=True).count() == 0,
          f"{mode}: a planet with moons isn't offered Make it a moon")
    tree(page, "editor-tree-planet", "Wiki").click()
    page.get_by_role("button", name="Move planet", exact=True).click()
    page.get_by_role("button", name="Make it a moon of…", exact=True).click()
    page.get_by_label("Make it a moon of", exact=True).select_option(label="Alpha → Status")
    page.get_by_role("button", name="Make it a moon", exact=True).click()
    page.locator(".editor-header h3").filter(has_text="Wiki").wait_for()
    after = stored(page)
    check([moon["name"] for moon in after[0]["links"][1]["moons"]] == ["Status History", "Wiki"] and
          "moons" not in after[0]["links"][1]["moons"][1] and [p["name"] for p in after[1]["links"]] == ["Docs Mirror", "Broken Page"],
          f"{mode}: Wiki is Status's last moon ({after[0]['links'][1]['moons']})")
    check(page.get_by_label("Moon name", exact=True).input_value() == "Wiki", f"{mode}: the moon editor opens at the new moon")
    close_menu(page)
    check(page.locator(".quick-chip").filter(has_text="Broken Page").count() >= 1, f"{mode}: the favorite is still in Favorites")

    # A group isn't offered Make it a moon either; in a drag its pill is disabled with the reason.
    data = ctx.data
    data["groups"][0]["links"].append({"name": "Monitoring", "type": "group", "moons": [
        {"name": "Dashboard", "url": "https://monitor.example.test/"}]})
    page.evaluate("(map) => localStorage.setItem('orbit:map:v1', JSON.stringify(map))", data)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    open_editor(page)
    tree(page, "editor-tree-planet", "Monitoring").click()
    page.get_by_role("button", name="Move planet", exact=True).click()
    check(page.get_by_role("button", name="Make it a moon of…", exact=True).count() == 0, f"{mode}: a group isn't offered Make it a moon")
    close_menu(page)
    page.locator("#edit-toggle").click()
    page.locator("#edit-bar").wait_for(state="visible")

    def press_drag(item):
        box = item.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 6, y + 10, steps=2)

    alpha = page.locator(".home-hub").filter(has_text="Alpha")
    alpha.hover()
    group = page.locator(".home-orbit:hover .home-satellite").filter(has_text="Monitoring")
    group.wait_for(state="visible")
    # Planets glide out from their sun (0.35 s), behind it until clear; press where the planet settles.
    page.wait_for_timeout(450)
    press_drag(group)
    wiki_free = page.locator(".home-hub").filter(has_text="Beta")
    page.mouse.move(*(lambda b: (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2))(wiki_free.bounding_box()), steps=6)
    beta_planet = page.locator('.home-satellite[data-sun="2"][data-planet="0"]')
    beta_planet.wait_for(state="visible")
    # Planets glide out from their sun (0.35 s), behind it until clear; press where the planet settles.
    page.wait_for_timeout(450)
    page.mouse.move(*(lambda b: (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2))(beta_planet.bounding_box()), steps=6)
    pill = page.locator('.drop-choices [data-action="moon"]')
    pill.wait_for(timeout=3000)
    check(pill.get_attribute("aria-disabled") == "true" and "a group's links stay in the group" in pill.inner_text(),
          f"{mode}: a dragged group sees why it can't be a moon ({pill.inner_text()!r})")
    page.keyboard.press("Escape")
    page.mouse.up()

    # A moon on a team sun's circle: the choice is disabled, with the reason.
    alpha.hover()
    docs = page.locator('.home-satellite[data-sun="1"][data-planet="0"]')
    docs.wait_for(state="visible")
    docs.hover()
    guide = page.locator('.moon-link[data-sun="1"][data-planet="0"][data-moon="0"]')
    guide.wait_for(state="visible")
    press_drag(guide)
    ops = page.locator(".team-card .home-hub").first
    page.mouse.move(*(lambda b: (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2))(ops.bounding_box()), steps=6)
    choice = page.locator('.drop-choices [data-action="planet"]')
    choice.wait_for(timeout=3000)
    check(choice.get_attribute("aria-disabled") == "true" and "Team suns are read-only" in choice.inner_text(),
          f"{mode}: a team sun's circle shows it's read-only ({choice.inner_text()!r})")
    page.keyboard.press("Escape")
    page.mouse.up()
    page.locator("#edit-done").click()
    print(f"PASS F39 change level ({mode})")


# ---- F40 Fonts: Inter by default, Orbit classic as the alternative -------------------

LOADED_FONTS = "() => [...document.fonts].filter(face => face.status === 'loaded').map(face => face.family.replace(/[\"']/g, '')).sort()"
SPLIT_LABELS = r"""() => [...document.querySelectorAll('.home-satellite, .moon-link')].flatMap(node => {
  const text = [...node.childNodes].find(child => child.nodeType === Node.TEXT_NODE);
  if (!text) return [];
  return [...text.data.matchAll(/\S+/g)].filter(match => {
    const range = document.createRange();
    range.setStart(text, match.index);
    range.setEnd(text, match.index + match[0].length);
    return new Set([...range.getClientRects()].map(rect => Math.round(rect.top))).size > 1;
  }).map(match => match[0]);
})"""


def f40_fonts(ctx):
    """Inter is the default, loaded from Orbit's own fonts/ folder; Settings > Font offers Orbit classic."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    page.wait_for_function("document.fonts.status === 'loaded'")
    family = lambda selector: page.locator(selector).first.evaluate("node => getComputedStyle(node).fontFamily")
    size = lambda: page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--home-planet-size').trim()")
    check(family(".hub-name").startswith("Inter") and family("body").startswith("Inter"),
          f"{mode}: Inter is the default ({family('.hub-name')!r}, {family('body')!r})")
    check(page.evaluate(LOADED_FONTS) == ["Inter"], f"{mode}: only Inter is loaded ({page.evaluate(LOADED_FONTS)})")
    check(page.evaluate("document.fonts.check('600 16px Inter')"), f"{mode}: Inter is ready to draw")
    if mode == "server":
        # Over http the browser records each file it fetched (a file:// page may not).
        fonts = page.evaluate("performance.getEntriesByType('resource').map(entry => entry.name).filter(name => /\\.woff2?$/.test(name))")
        check(len(fonts) == 1 and fonts[0].endswith("/fonts/Inter.woff2"), f"{mode}: Inter comes from Orbit's own fonts folder ({fonts})")
    inter_size = size()

    # Settings > Font > Orbit classic: DM Sans and Space Grotesk, and the circles are measured again.
    open_settings(page)
    font = page.get_by_label("Font", exact=True)
    check(font.input_value() == "inter" and font.locator("option").all_inner_texts() == ["Inter (default)", "Orbit classic (DM Sans and Space Grotesk)"],
          f"{mode}: the Font setting offers Inter and Orbit classic ({font.locator('option').all_inner_texts()})")
    font.select_option("classic")
    page.wait_for_function("document.documentElement.dataset.fontFamily === 'classic'")
    page.wait_for_function("[...document.fonts].some(face => face.family.includes('Space Grotesk') && face.status === 'loaded')")
    page.wait_for_timeout(300)
    close_menu(page)
    check(family(".hub-name").startswith('"Space Grotesk"') and family("body").startswith('"DM Sans"'),
          f"{mode}: classic uses Space Grotesk and DM Sans ({family('.hub-name')!r}, {family('body')!r})")
    switched_size = size()
    check(page.evaluate(SPLIT_LABELS) == [], f"{mode}: after switching, no label splits a word ({page.evaluate(SPLIT_LABELS)})")
    check(page.evaluate("localStorage.getItem('orbit:font-family')") == "classic", f"{mode}: the choice is saved")

    # A reload keeps classic and measures the circles exactly as the switch did.
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    page.wait_for_function("document.fonts.status === 'loaded'")
    page.wait_for_timeout(300)
    check(page.evaluate("document.documentElement.dataset.fontFamily") == "classic" and size() == switched_size,
          f"{mode}: a reload keeps classic with the same circle size ({size()} vs {switched_size}; Inter was {inter_size})")
    check(page.evaluate(LOADED_FONTS) == ["DM Sans", "Space Grotesk"], f"{mode}: classic doesn't load Inter ({page.evaluate(LOADED_FONTS)})")

    # An unknown saved value falls back to Inter.
    page.evaluate("localStorage.setItem('orbit:font-family', 'comic')")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.evaluate("document.documentElement.dataset.fontFamily") == "inter" and family(".hub-name").startswith("Inter"),
          f"{mode}: an unknown value falls back to Inter")
    print(f"PASS F40 fonts ({mode})")


# ---- F41 Constellations and Northrop backgrounds, themes, particle strength -------------

# Pixel statistics of the backdrop canvas: a checksum (to tell frames apart), the brightest alpha,
# and how many clearly drawn pixels lie within `radius` CSS px of a point.
CANVAS_STATS = """([x, y, radius]) => {
  const c = document.querySelector('.backdrop canvas');
  if (!c) return null;
  const scale = c.width / c.clientWidth, d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let sum = 0, max = 0, lit = 0, near = 0;
  for (let i = 3; i < d.length; i += 4) {
    const a = d[i];
    if (!a) continue;
    sum = (sum + a * (i % 9973)) % 1000000007; max = Math.max(max, a); if (a > 20) lit++;
    if (x != null && a > 20) { const p = (i - 3) / 4, px = (p % c.width) / scale, py = Math.floor(p / c.width) / scale; if (Math.hypot(px - x, py - y) < radius) near++; }
  }
  return { sum, max, lit, near };
}"""


def backdrop_ignores_pointer(page, stats, label):
    """With motion off, moving the pointer changes neither the canvas nor the glow."""
    glow = lambda: page.evaluate("(() => { const b = document.querySelector('.backdrop'); return [b.hasAttribute('data-pointer'), b.style.getPropertyValue('--cx'), b.style.getPropertyValue('--cy')]; })()")
    before_canvas, before_glow = stats(), glow()
    box = page.viewport_size
    page.mouse.move(box["width"] * 0.3, box["height"] * 0.6, steps=6)
    page.mouse.move(box["width"] * 0.7, box["height"] * 0.4, steps=6)
    page.wait_for_timeout(300)
    after_canvas, after_glow = stats(), glow()
    check(before_canvas["sum"] == after_canvas["sum"], f"{label}: moving the pointer leaves the still frame unchanged")
    check(not after_glow[0] and after_glow[1:] == before_glow[1:],
          f"{label}: the pointer glow stays off and doesn't follow the pointer ({before_glow} → {after_glow})")


BLOB_STATES = """() => [...document.querySelectorAll('.backdrop .blob')].map(b => {
  const s = getComputedStyle(b); return [s.animationPlayState, s.transform]; })"""


def leave_backdrop(page):
    page.evaluate("""() => new Promise(resolve => {
      document.documentElement.dispatchEvent(new PointerEvent('pointerleave'));
      requestAnimationFrame(() => requestAnimationFrame(resolve));
    })""")


def check_calm_backdrop(page, stats, point, label):
    """Check the pointer response and frozen frame in the Galaxy with Settings closed."""
    layer = page.locator(".backdrop")
    frame = lambda: layer.locator("canvas").evaluate("canvas => canvas.toDataURL()")
    problems = []

    leave_backdrop(page)
    resting = frame()
    nearby = stats(point, 120)["near"]
    first_blobs = page.evaluate(BLOB_STATES)
    page.wait_for_timeout(400)
    if frame() != resting or layer.get_attribute("data-pointer") is not None:
        problems.append("stars must hold still without a pointer")
    if (len(first_blobs) != 4 or any(state != "paused" for state, _ in first_blobs)
            or page.evaluate(BLOB_STATES) != first_blobs):
        problems.append("all four blobs must hold still")

    page.mouse.move(*point, steps=6)
    page.wait_for_timeout(100)
    glow = layer.evaluate("""el => [el.hasAttribute('data-pointer'),
        parseFloat(el.style.getPropertyValue('--cx')), parseFloat(el.style.getPropertyValue('--cy'))]""")
    if stats(point, 120)["near"] <= nearby + 20:
        problems.append("the canvas must draw lines and brighten near the pointer")
    if not glow[0] or any(value is None or abs(value - coordinate) > 1 for value, coordinate in zip(glow[1:], point)):
        problems.append(f"the glow must follow the pointer ({glow}, {point})")
    if page.evaluate(BLOB_STATES) != first_blobs:
        problems.append("pointer movement must not move the blobs")
    leave_backdrop(page)
    exact_frame = frame() == resting
    glow_hidden = layer.get_attribute("data-pointer") is None
    if not exact_frame or not glow_hidden:
        problems.append(f"leaving must remove pointer effects and restore the exact frame ({exact_frame=}, {glow_hidden=})")

    page.evaluate("""() => {
      const request = window.requestAnimationFrame;
      const callbacks = [];
      window.animationTest = { request, callbacks };
      window.requestAnimationFrame = callback => {
        callbacks.push(callback.name || '(anonymous)');
        return request.call(window, callback);
      };
    }""")
    try:
        page.wait_for_timeout(1000)
    finally:
        calls = page.evaluate("""() => {
          const { request, callbacks } = window.animationTest;
          window.requestAnimationFrame = request;
          delete window.animationTest;
          return callbacks;
        }""")
    if calls:
        problems.append(f"no frame requests while idle ({len(calls)} calls to {sorted(set(calls))})")

    open_settings(page)
    page.wait_for_timeout(200)
    if page.evaluate(BLOB_STATES) != first_blobs or layer.get_attribute("data-pointer") is not None or frame() != resting:
        problems.append("opening Settings must keep the backdrop still and dismiss pointer effects")
    close_menu(page)
    check(not problems, f"{label}: {', '.join(problems)}")


def check_calm_interface(page, label):
    animation_count = page.locator("#settings-trigger").evaluate(
        "el => { el.click(); return document.querySelector('.menu-sheet').getAnimations().length; }")
    check(animation_count > 0, f"{label}: Calm keeps the menu animation")
    moves = page.locator(".home-hub").first.evaluate("""el => {
        const css = getComputedStyle(el);
        return css.transitionProperty !== 'none' && parseFloat(css.transitionDuration) > 0;
    }""")
    check(moves, f"{label}: Calm keeps the sun transitions")


def f41_backdrop(ctx):
    """Background None by default; Constellations draws behind Orbit, follows the pointer, freezes on request."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    stats = lambda point=(None, None), radius=0: page.evaluate(CANVAS_STATS, [point[0], point[1], radius])
    grid = lambda: page.evaluate("getComputedStyle(document.body, '::before').display")
    check(page.evaluate("document.documentElement.dataset.background") == "none" and page.locator(".backdrop").count() == 0
          and grid() != "none", f"{mode}: the default is today's look, with no animated background")

    # Settings: Background, Particles (only with Constellations), and Aurora among the themes.
    open_settings(page)
    background = page.get_by_label("Background", exact=True)
    animations = page.get_by_label("Animations", exact=True)
    check(animations.locator("option").evaluate_all("options => options.map(el => el.value)") == ["full", "calm", "off"],
          f"{mode}: Animations offers Full, Calm, and Off")
    check(animations.input_value() == "full", f"{mode}: Animations defaults to Full")
    check(background.locator("option").all_inner_texts() == ["None", "Constellations", "Northrop spacecraft", "Northrop production line"],
          f"{mode}: Background offers both still Northrop images")
    check(page.get_by_label("Particles", exact=True).is_hidden(), f"{mode}: Particles is hidden while the background is None")
    check(page.get_by_label("Theme", exact=True).locator("option").all_inner_texts() == ["Default", "Red", "Blue", "Aurora", "Northrop"],
          f"{mode}: the themes include Northrop")
    background.select_option("northrop-production")
    production_loaded = page.evaluate("""async () => {
      const image = new Image(); image.src = new URL('assets/backgrounds/northrop-production.webp', location.href);
      await image.decode(); return image.naturalWidth === 560 && image.naturalHeight === 500;
    }""")
    check(production_loaded and page.evaluate(
        "getComputedStyle(document.body, '::after').backgroundImage.includes('northrop-production.webp')"),
        f"{mode}: the full Northrop production image loads uncropped and muted")
    background.select_option("northrop")
    image_loaded = page.evaluate("""async () => {
      const image = new Image(); image.src = new URL('assets/backgrounds/northrop-mev.webp', location.href);
      await image.decode(); return image.naturalWidth >= 1000;
    }""")
    check(page.locator(".backdrop").count() == 0 and page.get_by_label("Particles", exact=True).is_hidden()
          and page.evaluate("getComputedStyle(document.body, '::after').backgroundImage.includes('northrop-mev.webp')")
          and image_loaded,
          f"{mode}: Northrop spacecraft loads the local image without creating the animated canvas")
    page.set_viewport_size({"width": 375, "height": 812})
    check(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{mode}: Northrop background has no horizontal overflow at a narrow viewport")
    page.set_viewport_size({"width": 1280, "height": 900})
    for level in ("full", "calm", "off"):
        animations.select_option(level)
        check(page.evaluate("getComputedStyle(document.body, '::after').animationName") == "none"
              and page.locator(".backdrop").count() == 0,
              f"{mode}: the Northrop photo remains still in {level.title()}")
    page.emulate_media(reduced_motion="reduce")
    check(page.evaluate("getComputedStyle(document.body, '::after').animationName") == "none"
          and page.locator(".backdrop").count() == 0,
          f"{mode}: reduced motion does not start a background animation")
    page.emulate_media(reduced_motion="no-preference")
    animations.select_option("full")
    page.get_by_label("Theme", exact=True).select_option("northrop")
    check(page.evaluate("document.documentElement.dataset.theme === 'northrop' && document.documentElement.dataset.background === 'northrop'"),
          f"{mode}: theme and background are independently selectable")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.evaluate("document.documentElement.dataset.theme === 'northrop' && document.documentElement.dataset.background === 'northrop'")
          and page.locator(".backdrop").count() == 0,
          f"{mode}: Northrop theme and still background persist after reload")
    open_settings(page)
    background = page.get_by_label("Background", exact=True)
    background.select_option("none")
    page.get_by_label("Theme", exact=True).select_option("default")
    close_menu(page)
    open_settings(page)
    background.select_option("constellations")
    particles = page.get_by_label("Particles", exact=True)
    check(particles.is_visible() and particles.input_value() == "normal" and
          particles.locator("option").all_inner_texts() == ["Subtle", "Normal", "Bold"], f"{mode}: Particles appears, set to Normal")
    close_menu(page)
    page.mouse.move(2, 400)
    page.wait_for_timeout(500)
    first = page.evaluate("document.body.firstElementChild.className")
    check(first == "backdrop" and page.evaluate("getComputedStyle(document.querySelector('.backdrop')).pointerEvents") == "none"
          and grid() == "none", f"{mode}: the backdrop is body's first layer, takes no pointer input, and replaces the dot grid ({first})")
    hub = page.locator(".home-hub").first
    box = hub.bounding_box()
    under = page.evaluate("([x, y]) => document.elementFromPoint(x, y)?.closest('.home-hub') !== null", [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2])
    check(under, f"{mode}: a sun under the backdrop still gets the pointer")
    a = stats()
    page.wait_for_timeout(300)
    b = stats()
    check(a["lit"] > 50 and a["sum"] != b["sum"], f"{mode}: particles are drawn and moving ({a}, {b})")

    # The pointer: dots near it brighten and reach out to it with lines.
    gap = page.locator(".group-card").first.bounding_box()
    point = (gap["x"] + gap["width"] + 10, gap["y"] + 40)
    before = stats(point, 120)
    page.mouse.move(*point, steps=8)
    page.wait_for_timeout(600)
    after = stats(point, 120)
    check(after["near"] > before["near"] + 20, f"{mode}: the pointer draws the constellation to it ({before['near']} → {after['near']})")

    # Animations Off freezes it; Full makes it move again.
    open_settings(page)
    animations.select_option("off")
    close_menu(page)
    page.wait_for_timeout(200)
    a, b = stats(), (page.wait_for_timeout(350), stats())[1]
    check(a["lit"] > 50 and a["sum"] == b["sum"], f"{mode}: Animations off leaves a still frame")
    backdrop_ignores_pointer(page, stats, f"{mode}: Animations off")
    open_settings(page)
    animations.select_option("full")
    close_menu(page)
    page.wait_for_timeout(200)
    a, b = stats(), (page.wait_for_timeout(350), stats())[1]
    check(a["sum"] != b["sum"], f"{mode}: Animations Full makes it move again")

    # Reduced motion freezes it too.
    page.emulate_media(reduced_motion="reduce")
    page.wait_for_timeout(200)
    a, b = stats(), (page.wait_for_timeout(350), stats())[1]
    check(a["lit"] > 50 and a["sum"] == b["sum"], f"{mode}: reduced motion leaves a still frame")
    backdrop_ignores_pointer(page, stats, f"{mode}: reduced motion")
    page.emulate_media(reduced_motion="no-preference")

    # An open menu holds the background still: the blobs pause where they are, then resume.
    open_settings(page)
    page.wait_for_timeout(200)
    first = page.evaluate(BLOB_STATES)
    page.wait_for_timeout(400)
    second = page.evaluate(BLOB_STATES)
    check(len(first) == 4 and all(state == "paused" for state, _ in first) and first == second,
          f"{mode}: the blobs stop drifting behind an open menu ({first[0]})")
    close_menu(page)
    page.wait_for_timeout(200)
    first = page.evaluate(BLOB_STATES)
    page.wait_for_timeout(400)
    second = page.evaluate(BLOB_STATES)
    check(all(state == "running" for state, _ in first) and first != second, f"{mode}: the blobs drift again once the menu closes")

    # Particles: Subtle is fainter than Bold.
    peaks = {}
    for level in ("subtle", "bold"):
        open_settings(page)
        page.get_by_label("Particles", exact=True).select_option(level)
        close_menu(page)
        page.mouse.move(2, 400)
        page.wait_for_timeout(400)
        peaks[level] = stats()["max"]
    check(peaks["subtle"] < peaks["bold"], f"{mode}: Subtle draws fainter than Bold ({peaks})")

    # Calm preserves the canvas positions and interface motion in every theme.
    open_settings(page)
    particles.select_option("normal")
    animations.select_option("calm")
    hint_id = animations.get_attribute("aria-describedby")
    check(hint_id, f"{mode}: Animations has an accessible hint")
    hint = page.locator(f"#{hint_id}")
    check("follows the pointer" in hint.inner_text(), f"{mode}: the Animations hint describes Calm")
    close_menu(page)
    theme_guard = page.add_style_tag(content="""
        html[data-theme='aurora'] .backdrop .blob-1 { animation: backdrop-drift-1 48s infinite alternate; }
    """)
    for theme in ("default", "aurora", "northrop"):
        open_settings(page)
        page.get_by_label("Theme", exact=True).select_option(theme)
        close_menu(page)
        check_calm_backdrop(page, stats, point, f"{mode}: Calm in {theme}")
    theme_guard.evaluate("el => el.remove()")

    open_settings(page)
    page.get_by_label("Theme", exact=True).select_option("default")
    close_menu(page)
    check_calm_interface(page, f"{mode}: Calm with Constellations")
    device_note = "Your device's 'reduce motion' setting is on"
    page.emulate_media(reduced_motion="reduce")
    expect(hint).to_contain_text(device_note)
    close_menu(page)
    page.wait_for_timeout(200)
    backdrop_ignores_pointer(page, stats, f"{mode}: Calm with device reduced motion")
    page.emulate_media(reduced_motion="no-preference")

    open_settings(page)
    background.select_option("none")
    none_note = "Calm only differs from Full with the Constellations background."
    expect(hint).to_contain_text(none_note)
    close_menu(page)
    check_calm_interface(page, f"{mode}: Calm with Background None")
    page.emulate_media(reduced_motion="reduce")
    expect(hint).to_contain_text(device_note)
    expect(hint).to_contain_text(none_note)
    check(page.locator(".home-hub").first.evaluate(
        "el => parseFloat(getComputedStyle(el).transitionDuration) < 0.001"
    ), f"{mode}: the device can reduce interface transitions in Calm")
    page.emulate_media(reduced_motion="no-preference")
    expect(hint).not_to_contain_text(device_note)
    background.select_option("constellations")
    expect(hint).not_to_contain_text(none_note)
    close_menu(page)

    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.evaluate("""() => window.animationLevel === 'calm' &&
        localStorage.getItem('orbit:animations') === 'calm' &&
        document.documentElement.dataset.motion === 'calm'"""), f"{mode}: Calm survives a reload")
    for level in ("calm", "off"):
        peaks = {}
        for strength in ("subtle", "bold"):
            open_settings(page)
            animations.select_option(level)
            particles.select_option(strength)
            close_menu(page)
            leave_backdrop(page)
            peaks[strength] = stats()["max"]
        check(peaks["subtle"] < peaks["bold"], f"{mode}: Particles changes brightness in {level} ({peaks})")
    open_settings(page)
    animations.select_option("full")
    particles.select_option("normal")
    close_menu(page)

    # The choice survives a reload; None restores today's look; an unknown value means None.
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.evaluate("document.documentElement.dataset.background") == "constellations" and page.locator(".backdrop").count() == 1,
          f"{mode}: Constellations survives a reload")
    open_settings(page)
    page.get_by_label("Background", exact=True).select_option("none")
    close_menu(page)
    check(page.locator(".backdrop").count() == 0 and grid() != "none", f"{mode}: None removes the backdrop and brings back the dot grid")
    page.evaluate("localStorage.setItem('orbit:background', 'starfield')")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.evaluate("document.documentElement.dataset.background") == "none", f"{mode}: an unknown value means None")

    # Aurora and Northrop have distinct dark palettes across Orbit.
    open_settings(page)
    page.get_by_label("Theme", exact=True).select_option("aurora")
    close_menu(page)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    bg = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--page-bg').trim()")
    check(page.evaluate("document.documentElement.dataset.theme") == "aurora" and bg.replace(" ", "") == "oklch(0.1550.03295)",
          f"{mode}: the Aurora theme is applied and saved ({bg})")
    open_settings(page)
    page.get_by_label("Background", exact=True).select_option("northrop-production")
    close_menu(page)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    check(page.evaluate("document.documentElement.dataset.background === 'northrop-production'")
          and page.locator(".backdrop").count() == 0,
          f"{mode}: the production background persists as a still image")
    print(f"PASS F41 backdrop ({mode})")


def f43_settings_layout(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    page.locator("#settings-trigger").click()
    content = page.locator("#menu-content")
    expected = {
        "Look": ["Theme", "Font", "Font size", "Background", "Particles", "Animations"],
        "Galaxy": ["Galaxy view", "Always show moons", "Show favorites and recent", "Show site icons"],
        "Editing": ["Edit buttons on hover", "Button tips", "Confirm before deleting", "Backup reminders"],
        "Workspaces and team": ["Workspaces", "Team map"],
        "Remote Desktop": ["Remote Desktop", "Windows setup required"],
    }
    headings = content.locator(":scope > section.settings-group > h4").all_text_contents()
    problems = []
    if headings != list(expected):
        problems.append(f"section headings are {headings}")
    for title, rows in expected.items():
        section = content.get_by_role("region", name=title, exact=True)
        if section.count() != 1 or not section.evaluate("""el =>
            el.firstElementChild.matches('h4') && el.firstElementChild.id === el.getAttribute('aria-labelledby')
        """):
            problems.append(f"{title} needs a region named by its heading")
            continue
        titles = section.locator(".setting-copy > strong, .team-settings > strong, .rdp-setup > strong").all_text_contents()
        if titles != rows:
            problems.append(f"{title} contains {titles}")
    if not content.evaluate("""el => {
        const follows = (a, b) => Boolean(a && b && (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING));
        const team = el.querySelector('.team-settings:not(.workspace-settings)');
        return follows(team, el.querySelector('[aria-label="Remote Desktop launch"]')) &&
               follows(team, el.querySelector('.rdp-setup'));
    }"""):
        problems.append("the Remote Desktop control and setup box must follow Team map")
    check(not problems, f"{mode}: Settings layout: {', '.join(problems)}")
    check(content.evaluate("""el => {
        const [title, edit, source, firstGroup] = el.children;
        return title.textContent === 'Settings' && edit.querySelector('.editor-open')?.textContent === 'Edit links' &&
               source.textContent.startsWith('Active link map:') && firstGroup.matches('.settings-group');
    }"""), f"{mode}: Edit links and the active map precede the groups")

    look = content.get_by_role("region", name="Look")
    check(content.evaluate("""el => {
        const edit = el.querySelector('.editor-open');
        const theme = el.querySelector('[aria-label="Theme"]').closest('.setting-row');
        const rect = node => node.getBoundingClientRect();
        const a = rect(edit), b = rect(theme);
        const help = [...el.querySelectorAll('.settings-help')];
        const label = row => getComputedStyle(row.querySelector('strong'));
        return a.left === b.left && a.right === b.right && a.height >= 40 && a.height < b.height &&
               rect(edit.querySelector(".icon-pencil")).left > rect(edit.querySelector("strong")).right &&
               rect(help[0]).bottom <= a.top && rect(help[0]).right === rect(help[2]).right &&
               help.every(link => rect(link).width === 26 && rect(link).height === 26 &&
                   rect(link.querySelector('.icon')).width === 17 && rect(link.querySelector('.icon')).height === 17) &&
               ['fontFamily', 'fontSize', 'fontWeight', 'color'].every(key => label(edit)[key] === label(theme)[key]);
    }"""), f"{mode}: Edit links matches Theme and the help icons share one size")
    edit_button = content.get_by_role("button", name="Edit links", exact=True)
    edit_button.locator(".icon-pencil").click()
    back = page.get_by_role("button", name="Back", exact=True)
    check(back.evaluate("el => el === el.parentElement.lastElementChild && el.offsetLeft > el.previousElementSibling.offsetLeft"),
          f"{mode}: Back follows the Edit links heading on the right")
    back.click()
    expect(edit_button).to_be_focused()
    font = look.get_by_label("Font", exact=True)
    size = look.get_by_label("Font size", exact=True)
    font.select_option("classic")
    page.evaluate("document.fonts.ready")
    for scale in ("small", "standard", "large", "extra"):
        size.select_option(scale)
        check(look.locator("select:visible").evaluate_all("""controls => controls.every(control => {
            const row = control.closest('.setting-row');
            const style = getComputedStyle(control);
            const box = control.getBoundingClientRect();
            return style.fontSize === getComputedStyle(row.querySelector('strong')).fontSize &&
                   style.fontWeight === '400' && box.height >= 40 &&
                   (box.left >= row.querySelector('.setting-copy').getBoundingClientRect().right ||
                    box.top >= row.querySelector('.setting-copy').getBoundingClientRect().bottom) &&
                   box.right <= row.getBoundingClientRect().right;
        })"""), f"{mode}: dropdown sizes and labels fit at {scale}")
    size.select_option("standard")
    font.select_option("inter")
    particles = look.get_by_label("Particles", exact=True)
    check(particles.is_hidden(), f"{mode}: Particles starts hidden")
    look.get_by_label("Background", exact=True).select_option("constellations")
    check(particles.is_visible(), f"{mode}: Constellations reveals Particles")
    look.get_by_label("Background", exact=True).select_option("none")
    check(particles.is_hidden(), f"{mode}: None hides Particles again")
    look.get_by_label("Theme", exact=True).select_option("aurora")
    check(page.locator("html").get_attribute("data-theme") == "aurora", f"{mode}: Theme still applies")
    galaxy = content.get_by_role("region", name="Galaxy", exact=True)
    check(galaxy.locator(".setting-row").filter(has_text="Show favorites and recent").evaluate(
        "el => el.nextElementSibling.querySelector('button')?.textContent === 'Clear recent links'"
    ), f"{mode}: Clear recent links follows Show favorites and recent")
    rdp = content.get_by_role("region", name="Remote Desktop", exact=True)
    rdp.get_by_label("Remote Desktop launch").select_option("client")
    check(rdp.locator(".rdp-setup").is_visible(), f"{mode}: the setup box appears for the client")
    rdp.scroll_into_view_if_needed()
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    page.keyboard.type("Open Settings")
    page.keyboard.press("Enter")
    check(look.is_visible() and page.locator(".menu-sheet").evaluate("el => el.scrollTop") == 0,
          f"{mode}: the palette reopens Settings at the top")
    print(f"PASS F43 Settings layout ({mode})")


# ---- F44 Page icon ---------------------------------------------------------------

def f44_page_icon(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    href = page.evaluate("document.querySelector('link[rel=icon]')?.getAttribute('href') ?? null")
    check(bool(href) and href.startswith("data:image/svg+xml,"),
          f"{mode}: the page has its own icon, inside index.html ({href and href[:40]})")
    # Headless browsers don't fetch tab icons, so load it as an image to prove the SVG is valid.
    size = page.evaluate("""href => new Promise(done => { const image = new Image();
      image.onload = () => done([image.naturalWidth, image.naturalHeight]); image.onerror = () => done(null);
      image.src = href; })""", href)
    check(size is not None and size[0] > 0 and size[1] > 0, f"{mode}: the icon draws ({size})")
    print(f"PASS F44 Page icon ({mode})")


# ---- F45 Help guide --------------------------------------------------------------

HELP_LINKS = {"Edit links": "settings-edit-links", "the active link map": "settings-active-map",
              "Look": "settings-look", "Galaxy": "settings-galaxy", "Editing": "settings-editing",
              "Workspaces and team": "settings-workspaces-and-team", "Remote Desktop": "settings-remote-desktop"}


def f45_help_guide(ctx):
    """help.html is the Help guide; Settings links each group to its section, opened in a new tab."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    guide_url = ctx.url.split("#")[0].rsplit("/", 1)[0] + "/help.html"
    page.locator("#settings-trigger").click()
    links = page.locator(".menu-content a.settings-help")
    found = {a.get_attribute("aria-label"): (a.get_attribute("href"), a.get_attribute("target"), a.get_attribute("rel"))
             for a in links.all()}
    expected = {f"Help for {title}": (f"help.html#{slug}", "_blank", "noopener") for title, slug in HELP_LINKS.items()}
    check(found == expected, f"{mode}: Settings has a ? link to the guide for each part ({found})")

    # Every id the app links to exists in the guide.
    guide = page.context.new_page()
    guide.goto(guide_url, wait_until="load")
    ids = set(guide.evaluate("[...document.querySelectorAll('[id]')].map(el => el.id)"))
    missing = [slug for slug in HELP_LINKS.values() if slug not in ids]
    check(not missing, f"{mode}: the guide has every linked section ({missing})")
    check(guide.locator(".back-link").get_attribute("href") == "index.html", f"{mode}: Back to Orbit returns to index.html")
    guide.keyboard.press("Tab")
    check(guide.evaluate("document.activeElement.classList.contains('skip-link')"), f"{mode}: the first Tab stop skips to the guide")
    guide.set_viewport_size({"width": 375, "height": 800})
    check(guide.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{mode}: the guide fits a 375 px screen")
    guide.close()

    # A ? link opens its section in a new tab, scrolled into view.
    with page.expect_popup() as popup_info:
        page.locator('.settings-group a[aria-label="Help for Look"]').click()
    popup = popup_info.value
    popup.wait_for_load_state("load")
    # The guide jumps again once its fonts have loaded and the text has reflowed.
    popup.evaluate("document.fonts.ready.then(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))))")
    top = popup.evaluate("document.getElementById('settings-look').getBoundingClientRect().top")
    check(popup.url.endswith("help.html#settings-look") and 0 <= top < popup.evaluate("innerHeight"),
          f"{mode}: the Look link opens its section ({popup.url}, top {top})")
    popup.close()

    # The Help tab and the command palette lead to the guide.
    page.locator('[data-menu-panel="Help"]').click()
    check(page.locator("#menu-content a.help-guide-link").get_attribute("href") == "help.html", f"{mode}: the Help tab links to the guide")
    page.locator("#menu-close").click()
    page.keyboard.press("Control+k")
    page.keyboard.type("Help")
    with page.expect_popup() as popup_info:
        page.keyboard.press("Enter")
    popup = popup_info.value
    popup.wait_for_load_state("load")
    check(popup.url.endswith("/help.html"), f"{mode}: the palette's Help command opens the guide ({popup.url})")
    popup.close()

    # The guide follows the theme saved in Orbit.
    page.evaluate("localStorage.setItem('orbit:theme', 'aurora')")
    guide = page.context.new_page()
    guide.goto(guide_url, wait_until="load")
    theme = guide.evaluate("document.documentElement.dataset.theme || 'default'")
    guide.close()
    page.evaluate("localStorage.removeItem('orbit:theme')")
    check(theme == "aurora", f"{mode}: the guide follows the saved theme ({theme})")
    print(f"PASS F45 Help guide ({mode})")


# ---- F46 Planet reveal ------------------------------------------------------------

def f46_planet_reveal(ctx):
    """Hovering a sun fans its planets out as one burst, without a planet catching the hover on the way."""
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    # The sun with the most planets.
    counts = page.locator(".home-orbit").evaluate_all("os => os.map(o => o.querySelectorAll('.home-planet-cluster').length)")
    orbit = page.locator(".home-orbit").nth(counts.index(max(counts)))
    delays = orbit.locator(".home-planet-cluster").evaluate_all(
        "cs => cs.map(c => getComputedStyle(c).getPropertyValue('--delay').trim())")
    check(len(delays) >= 3 and delays == [f"{i * 20}ms" for i in range(len(delays))],
          f"{mode}: Galaxy planets leave the sun 20 ms apart ({delays})")
    glow = orbit.locator(".home-satellite").first.evaluate(
        "el => [getComputedStyle(el).transitionProperty, getComputedStyle(el).transitionDuration]")
    check("box-shadow" in glow[0] and "0.15s" in glow[1], f"{mode}: the hover glow fades in ({glow})")

    # Rest the pointer on the sun, come in from two sides, and keep moving a little, as a hand
    # does: no planet may count as hovered while the planets fly out under it.
    hub = orbit.locator(".home-hub").bounding_box()
    cx, cy = hub["x"] + hub["width"] / 2, hub["y"] + hub["height"] / 2
    flashes = []
    for dx, dy in ((-1, 0), (0, 1)):
        page.mouse.move(2, 2)
        page.wait_for_timeout(500)
        sx, sy = cx + dx * 60, cy + dy * 60
        page.mouse.move(sx, sy)
        orbit.evaluate("""o => { const cl = [...o.querySelectorAll('.home-planet-cluster')];
          window.__flash = 0; const t0 = performance.now();
          (function tick() { if (cl.some(c => c.matches(':hover'))) window.__flash++;
            if (performance.now() - t0 < 600) requestAnimationFrame(tick); })(); }""")
        for i in range(20):
            f = i / 19 * .7
            page.mouse.move(sx + (cx - sx) * f, sy + (cy - sy) * f + i % 2)
            page.wait_for_timeout(16)
        page.wait_for_timeout(400)
        flashes.append(page.evaluate("window.__flash"))
    check(flashes == [0, 0], f"{mode}: no planet catches the hover while flying out ({flashes} frames)")

    # Once out, a planet takes the pointer as usual.
    planet = orbit.locator(".home-satellite").first.bounding_box()
    page.mouse.move(planet["x"] + planet["width"] / 2, planet["y"] + planet["height"] / 2)
    page.wait_for_timeout(250)
    check(orbit.locator(".home-planet-cluster").first.evaluate("c => c.matches(':hover')"), f"{mode}: a revealed planet takes the pointer")
    page.mouse.move(2, 2)

    # Animations Off: the glow switches at once, like every other transition.
    page.evaluate("localStorage.setItem('orbit:animations', 'false')")
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    off = page.locator(".home-satellite").first.evaluate("el => getComputedStyle(el).transitionDuration")
    page.evaluate("localStorage.removeItem('orbit:animations')")
    check(set(off.replace(" ", "").split(",")) <= {"0s"}, f"{mode}: with Animations Off the glow has no fade ({off})")
    print(f"PASS F46 Planet reveal ({mode})")


# ---- F47 SSH links ---------------------------------------------------------------

def f47_ssh_links(ctx):
    page, mode = ctx.page, ctx.mode
    fresh(ctx)
    prefix = "orbit-ssh://connect/v1/"
    uri = prefix + "YnVpbGQuZXhhbXBsZS50ZXN0fERldnwyMjIy"
    key = 'ssh:["build.example.test","Dev",2222]'
    page.evaluate("""key => {
        const groups = OrbitTest.groups();
        const sun = groups.find(group => group.id === 'alpha');
        sun.links.unshift({
            name: 'Build SSH', type: 'ssh', host: 'build.example.test', username: 'Dev', port: 2222,
            favorite: true, tags: ['ops'], note: 'Build access',
            moons: [{ name: 'Deploy SSH', type: 'ssh', host: 'build-lab' }]
        });
        OrbitTest.saveMap(groups, { routines: [{name: 'Legacy SSH', links: [{key, name: 'Build SSH'}]}] });
    }""", key)
    page.reload(wait_until="load")
    page.locator(".home-hub").first.wait_for()
    page.evaluate("""() => {
        window.__orbitSshHandoffs = [];
        window.__sshRecentWrites = 0;
        const write = Storage.prototype.setItem;
        Storage.prototype.setItem = function(key, value) {
            if (key.startsWith('orbit:recent')) window.__sshRecentWrites++;
            return write.call(this, key, value);
        };
    }""")
    favorite = page.locator(".quick-row").filter(has_text="Favorites").get_by_role("button", name="Connect to Build SSH with SSH")
    favorite.click()
    recent = page.locator(".quick-row").filter(has_text="Recent").get_by_role("button", name="Connect to Build SSH with SSH")
    recent.press("Enter")
    check(search(page, "build.example.test") == ["Build SSH"], f"{mode}: SSH host is indexed")
    search(page, "Dev")
    page.locator(".find-item").filter(has_text="Build SSH").click()
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    page.locator(".palette-input").fill("Build SSH")
    page.keyboard.press("Enter")
    check(page.evaluate("window.__orbitSshHandoffs") == [uri] * 4, f"{mode}: Favorites, Recent, search, and palette each hand off exactly once")
    check(page.evaluate("window.__sshRecentWrites") == 4, f"{mode}: each handoff writes Recent once")

    page.locator(".routine-chip").filter(has_text="Legacy SSH").click()
    expect(page.locator("#open-all-notice")).to_contain_text("1 SSH link left out")
    page.locator("#view-toggle").click()
    page.locator(".list-link").filter(has_text="Deploy SSH").click()
    check(page.evaluate("window.__orbitSshHandoffs").pop() == prefix + "YnVpbGQtbGFifHw", f"{mode}: List hands off a host-only moon")
    page.locator("#edit-toggle").click()
    page.locator(".list-link").filter(has_text="Build SSH").click()
    expect(page.get_by_label("SSH host", exact=True)).to_have_value("build.example.test")
    check(len(page.evaluate("window.__orbitSshHandoffs")) == 5, f"{mode}: Edit mode requests no launcher")
    page.get_by_label("SSH host", exact=True).fill("192.0.2.40")
    page.get_by_label("SSH port (optional)", exact=True).fill("2200")
    expect(page.get_by_label("SSH command", exact=True)).to_have_value("ssh -l Dev -p 2200 192.0.2.40")
    page.evaluate("""Object.defineProperty(navigator, 'clipboard', {
        configurable: true, value: {writeText: async () => { throw Error('blocked'); }}
    })""")
    page.get_by_role("button", name="Copy SSH command").click()
    expect(page.get_by_role("status").filter(has_text="blocked clipboard access")).to_be_visible()
    preview = page.get_by_label("SSH command", exact=True)
    check(preview.evaluate("el => el.selectionEnd - el.selectionStart === el.value.length"),
          f"{mode}: the blocked clipboard leaves the command selected")
    page.get_by_label("SSH port (optional)", exact=True).fill("65536")
    expect(preview).to_have_value("")
    expect(page.get_by_role("button", name="Copy SSH command")).to_be_disabled()
    page.get_by_label("SSH port (optional)", exact=True).fill("2200")
    kind = page.get_by_label("Kind", exact=True)
    kind.select_option("web")
    page.get_by_label("Destination URL").fill("https://example.test/")
    kind.select_option("rdp")
    page.get_by_label("Computer name or IP address").fill("rdp-lab")
    kind.select_option("ssh")
    expect(preview).to_have_value("ssh -l Dev -p 2200 192.0.2.40")
    kind.select_option("group")
    DISMISS_NEXT.add(page)
    page.get_by_role("button", name="Save planet").click()
    original = next(group for group in json.loads(saved_map(page))["groups"] if group["id"] == "alpha")["links"][0]
    check(original["host"] == "build.example.test", f"{mode}: cancelling Group conversion leaves the saved link intact")
    kind.select_option("ssh")
    page.get_by_role("button", name="Save planet").click()
    page.reload(wait_until="load")
    # Server mode loads the map after the load event; wait until a view is drawn.
    page.locator(".home-hub, .detail-heading, .galaxy-list").first.wait_for()
    check(page.evaluate("""() => {
        const planet = OrbitTest.groups().find(g => g.id === 'alpha').links[0];
        return planet.type === 'ssh' && planet.host === '192.0.2.40' && planet.port === 2200 &&
            planet.username === 'Dev' && planet.favorite && planet.note === 'Build access' &&
            planet.tags.includes('ops') && planet.moons[0].host === 'build-lab' && !('url' in planet);
    }"""), f"{mode}: saved SSH fields and moons survive reload")
    exported = page.evaluate("OrbitTest.captureDownload(OrbitTest.actions.exportMap)")
    check("192.0.2.40" in json.dumps(exported), f"{mode}: the whole-map export includes SSH")
    # Preserve a now-missing imported SSH routine reference through an editor save.
    page.locator(".routine-chip").filter(has_text="Legacy SSH").click()
    expect(page.locator("#open-all-notice")).to_contain_text("1 SSH link left out")
    open_editor(page)
    page.get_by_role("button", name="Routines", exact=True).click()
    page.locator(".routine-row").filter(has_text="Legacy SSH").get_by_role("button", name="Edit", exact=True).click()
    expect(page.locator(".routine-choice").filter(has_text="Build SSH")).to_have_count(0)
    page.get_by_role("button", name="Save routine").click()
    check(json.loads(saved_map(page))["routines"][0]["links"][0]["key"] == key,
          f"{mode}: saving the routine keeps the inert SSH reference")
    close_menu(page)

    # Exercise the map views and the SSH-only and mixed Open all paths.
    planet_uri = prefix + "MTkyLjAuMi40MHxEZXZ8MjIwMA"
    moon_uri = prefix + "YnVpbGQtbGFifHw"
    page.evaluate("""() => {
        const groups = OrbitTest.groups();
        const sun = groups.find(g => g.id === 'alpha');
        sun.links.push(...Array.from({length: 5}, (_, i) => ({name: 'Overflow filler ' + i,
          url: 'https://overflow.example.test/' + i})));
        sun.links.push({name: 'Overflow SSH', type: 'ssh', host: 'build-lab'});
        sun.links.push({name: 'Batch Group', type: 'group', moons: [
          {name: 'Batch site', url: 'https://batch.example.test/'},
          {name: 'Batch RDP', type: 'rdp', host: 'batch-host'},
          {name: 'Batch SSH', type: 'ssh', host: 'batch-host'}
        ]});
        sun.links[1].moons.push({name: 'Lunar SSH', type: 'ssh', host: 'build-lab'});
        OrbitTest.saveMap(groups);
        window.__orbitSshHandoffs = [];
        window.__sshWebTabs = [];
        window.open = url => { window.__sshWebTabs.push(url); return {}; };
        location.hash = 'group/alpha';
    }""")
    page.locator(".detail-satellite").filter(has_text="Build SSH").click()
    page.locator(".detail-satellite").filter(has_text="Build SSH").hover()
    page.locator(".moon-link").filter(has_text="Deploy SSH").click()
    page.locator(".more-link").filter(has_text="Overflow SSH").click()
    check(page.evaluate("window.__orbitSshHandoffs") == [planet_uri, moon_uri, moon_uri],
          f"{mode}: System planet, moon and overflow each request the correct SSH URI")
    page.locator(".open-all-row button").filter(has_text="Build SSH").click()
    expect(page.locator("#open-all-notice")).to_contain_text("2 SSH links left out")
    page.locator(".detail-satellite").filter(has_text="Build SSH").click(modifiers=["Shift"])
    expect(page.locator("#open-all-notice")).to_contain_text("2 SSH links left out")
    check(page.evaluate("window.__sshWebTabs") == [], f"{mode}: SSH-only batches open no tabs")
    page.locator(".open-all-row button").filter(has_text="Batch Group").click()
    expect(page.locator("#open-all-notice")).to_contain_text("1 Remote Desktop link left out. 1 SSH link left out.")
    check(page.evaluate("window.__sshWebTabs") == ["https://batch.example.test/"] and
          len(page.evaluate("window.__orbitSshHandoffs")) == 3, f"{mode}: mixed batch opens only the website")

    page.locator(".back-link").click()
    open_editor(page)
    for index, web in enumerate((True, False)):
        pack = {"format": "orbit-pack-v1", "name": f"SSH Pack {index}", "routine": {"name": f"Pack {index}"},
                "links": [{"name": f"Pack SSH {index}", "type": "ssh", "host": f"pack{index}.example.test", "port": 2222}]}
        if web:
            pack["links"].append({"name": "Pack site", "url": "https://pack.example.test/"})
        page.get_by_role("button", name="Link pack", exact=True).click()
        page.get_by_label("Pack text").fill(json.dumps(pack))
        page.get_by_role("button", name="Review pasted pack").click()
        expect(page.get_by_text(f"Pack SSH {index} → pack{index}.example.test:2222", exact=True)).to_be_visible()
        expect(page.get_by_label("Also add the routine")).to_have_count(int(web))
        page.get_by_role("button", name="Add to my map").click()
    saved = json.loads(saved_map(page))
    check([routine["name"] for routine in saved["routines"]] == ["Legacy SSH", "Pack 0"] and
          saved["routines"][1]["links"] == [{"name": "Pack site", "key": "https://pack.example.test"}] and
          sum(planet["name"].startswith("Pack SSH") for sun in saved["groups"] for planet in sun["links"]) == 2,
          f"{mode}: both packs import their SSH links and the mixed routine includes only the website")

    close_menu(page)
    install_team_fixture(ctx, {"groups": [{"id": "ops", "name": "Ops", "links": [
        {"name": "Team SSH", "type": "ssh", "host": "build-lab"}
    ]}]})
    page.reload(wait_until="load")
    page.evaluate("window.__orbitSshHandoffs = []")
    notice = page.locator("#team-updates")
    notice.get_by_role("button", name="Show what’s new").click()
    notice.locator(".team-update-link").filter(has_text="Team SSH").click()
    check(page.evaluate("window.__orbitSshHandoffs") == [moon_uri], f"{mode}: the team notice requests the SSH handoff")
    open_editor(page)
    tree(page, "editor-tree-planet", "Team SSH").click()
    expect(page.get_by_text("SSH: build-lab", exact=True)).to_be_visible()
    page.get_by_role("button", name="Copy planet to my map").click()
    expect(page.get_by_label("SSH host", exact=True)).to_have_value("build-lab")

    tree(page, "editor-tree-sun", "Beta").click()
    page.get_by_role("button", name="Add planet", exact=True).click()
    page.get_by_label("Planet name", exact=True).fill("New SSH")
    page.get_by_label("Kind", exact=True).select_option("ssh")
    page.get_by_label("SSH host", exact=True).fill("192.0.2.25")
    page.get_by_role("button", name="Add planet", exact=True).click()
    page.get_by_role("button", name="Add moon", exact=True).click()
    page.get_by_label("Moon name", exact=True).fill("New SSH Moon")
    page.get_by_label("Destination type", exact=True).select_option("ssh")
    page.get_by_label("SSH host", exact=True).fill("new-lab")
    page.get_by_label("SSH username (optional)", exact=True).fill("Ops_User")
    page.get_by_role("button", name="Add moon", exact=True).click()
    planet = next(sun for sun in json.loads(saved_map(page))["groups"] if sun["id"] == "beta")["links"][-1]
    check(planet["host"] == "192.0.2.25" and planet["moons"] == [
        {"name": "New SSH Moon", "type": "ssh", "host": "new-lab", "username": "Ops_User"}
    ], f"{mode}: both Add forms save the requested SSH destination")
    tree(page, "editor-tree-planet", "New SSH").click()
    conversions = [
        ("web", "Destination URL", "https://converted.example.test/"),
        ("rdp", "Computer name or IP address", "converted-rdp"),
        ("ssh", "SSH host", "converted-ssh"),
        ("group", None, None),
    ]
    for kind, label, value in conversions:
        page.get_by_label("Kind", exact=True).select_option(kind)
        if label:
            page.get_by_label(label).fill(value)
        page.get_by_role("button", name="Save planet", exact=True).click()
        converted = next(sun for sun in json.loads(saved_map(page))["groups"] if sun["id"] == "beta")["links"][-1]
        check(converted.get("type", "web") == kind and converted["moons"] == planet["moons"] and
              converted.get("host") == (value if kind in ("rdp", "ssh") else None) and
              converted.get("url") == (value if kind == "web" else None),
              f"{mode}: saving conversion to {kind} keeps moons and only the active destination fields")

    close_menu(page)
    add_workspace(page, "SSH Copy", "A copy of this workspace")
    copied = page.evaluate("OrbitTest.groups().find(sun => sun.id === 'alpha').links[0]")
    check(copied["host"] == "192.0.2.40" and copied["username"] == "Dev" and copied["port"] == 2200,
          f"{mode}: workspace copy preserves SSH fields")
    page.locator("#workspace-switch").select_option("main")
    if page.locator(".galaxy-list").count():
        page.locator("#view-toggle").click()
    page.evaluate("window.__orbitSshHandoffs = []")
    orbit = page.locator(".home-orbit").filter(has_text="Alpha")
    orbit.locator(".home-hub").hover()
    page.wait_for_timeout(450)
    orbit.locator(".home-satellite").filter(has_text="Build SSH").click()
    check(page.evaluate("window.__orbitSshHandoffs") == [planet_uri], f"{mode}: Galaxy orbit matches the System handoff")

    open_settings(page)
    page.get_by_label("Show site icons", exact=True).check()
    close_menu(page)
    icon_filter = page.evaluate("""() => OrbitTest.groups().find(sun => sun.id === 'alpha').links.slice(0, 2)
        .map(link => OrbitTest.helpers.siteIcon(link)?.getAttribute('src') ?? null)""")
    check(icon_filter == [None, f"{ctx.target}/favicon.ico"], f"{mode}: site icons apply only to websites")
    open_editor(page)
    page.get_by_role("button", name="Find duplicates", exact=True).click()
    expect(page.locator(".duplicate-group").filter(has_text="build-lab")).to_be_visible()
    close_menu(page)
    if ctx.server_mode:
        requested = []
        def capture_link_check(route):
            urls = route.request.post_data_json["urls"]
            requested.extend(urls)
            route.fulfill(json={url: {"ok": True} for url in urls})
        page.route("**/api/check-links", capture_link_check)
        open_editor(page)
        page.get_by_role("button", name="Check links", exact=True).click()
        page.get_by_role("button", name="Start check", exact=True).click()
        expect(page.locator(".link-check-status")).to_contain_text("Checked")
        check(requested and all(url.startswith(("http://", "https://")) for url in requested),
              f"{mode}: only website URLs reach link checking")

    print(f"PASS F47 SSH links ({mode})")


CHECKS = (f01_recent_favorites, f02_open_all, f03_search, f04_palette, f06_bulk_rdp, f07_tags, f08_link_check,
          f08_link_check_identity, f09_history, f09_history_removal_undo, f09_stale_workspace, f09_delayed_import,
          f10_duplicates, f11_merge_import, f12_team, f13_bookmarks, f14_icons, f15_list,
          f16_open_all_favorites, f17_routines, f18_arrival, f19_notes, f20_variables, f20_placeholder_focus, f21_quick_add,
          f22_workspaces, f22_system_routes, f23_link_packs, f24_backups, f24_constructor_backup, f25_team_updates, f25_team_update_identity,
          f26_presets, f26_team_presets,
          f26_oversized_preset, f27_reset_workspace, f28_offers_per_workspace, f29_sun_picker, f30_group_planets, f30_workspace_pins,
          f31_edit_links_layout, f32_button_tips, f33_edit_from_map, f34_remove_map_items, f34_moon_undo_identity,
          f35_item_editor_toolbar, f36_sun_row_actions, f37_child_row_actions,
          f38_lucide_icons, f39_level_change, f40_fonts, f41_backdrop, f43_settings_layout, f44_page_icon, f45_help_guide, f46_planet_reveal, f47_ssh_links, f48_export_filenames, f49_editor_tree_scroll, f50_add_anywhere)


def run_checks(make_ctx, only):
    for check_fn in CHECKS:
        if not only or only in check_fn.__name__:
            check_fn(make_ctx())


# Pages whose next confirm() should be answered Cancel; every other dialog is accepted.
DISMISS_NEXT = set()


def answer_dialog(page, dialog):
    if page in DISMISS_NEXT:
        DISMISS_NEXT.discard(page)
        dialog.dismiss()
    else:
        dialog.accept()


def prepare_page(page):
    page.on("dialog", lambda dialog: answer_dialog(page, dialog))
    # Example sites answer with a page, and have no favicon.
    page.context.route("https://*.example.test/**", lambda route: route.fulfill(
        status=404, body="") if route.request.url.endswith("/favicon.ico")
        else route.fulfill(status=200, content_type="text/html", body="<title>Example</title>"))


def write_data(directory, target):
    directory = Path(directory)
    data = make_map(target)
    (directory / "links.json").write_text(json.dumps(data))
    (directory / "links-data.js").write_text("window.ORBIT_DATA = " + json.dumps(data) + ";\n")
    (directory / "team.json").write_text(json.dumps(TEAM))
    (directory / "team-data.js").write_text("window.ORBIT_TEAM_DATA = " + json.dumps(TEAM) + ";\n")


def start_target_site():
    """A tiny site with good pages under /ok and nothing at /missing."""
    site = Path(tempfile.mkdtemp())
    (site / "ok").mkdir()
    (site / "ok" / "index.html").write_text("<title>OK</title>")
    (site / "ok" / "guide.html").write_text("<title>Guide</title>")
    (site / "sample").write_text("Works at the exact file URL")
    (site / "favicon.ico").write_bytes(PNG)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(site)))
    Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


class QuietOrbit(serve.OrbitHandler):
    def log_message(self, _format, *_args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="Run only the checks whose function name contains this text")
    parser.add_argument("--cdp", help="Connect to a running browser at this DevTools address")
    parser.add_argument("--url", help="With --cdp: the Orbit page to test")
    parser.add_argument("--server-mode", action="store_true", help="With --cdp: the URL is served by serve.py")
    parser.add_argument("--target", help="The test site the map's web links use (for --cdp and --write-fixture)")
    parser.add_argument("--write-fixture", metavar="DIR", help="Only write the map and team data into DIR and exit")
    parser.add_argument("--serve", metavar="DIR", help="Serve DIR with serve.py's handler (and --team) on --port and wait")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.write_fixture:
        # The whole fixture, test bundle included, so a remote browser tests what the local runs test.
        write_data(write_fixture(Path(args.write_fixture), make_map(args.target)), args.target)
        return
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    if args.serve:
        QuietOrbit.team_path = str(Path(args.serve) / "team.json")
        server = ThreadingHTTPServer(("127.0.0.1", args.port), partial(QuietOrbit, directory=args.serve))
        print(f"serving {args.serve} on {server.server_port}", flush=True)
        server.serve_forever()
    with sync_playwright() as playwright:
        if args.cdp:
            browser = playwright.chromium.connect_over_cdp(args.cdp)
            context = browser.contexts[0]
            print(f"Browser: {browser.version}")
            pages = []

            def make_remote():
                while pages:
                    pages.pop().close()
                page = context.new_page()
                page.set_viewport_size(VIEW)
                prepare_page(page)
                pages.append(page)
                return Ctx(page, args.url, "remote-server" if args.server_mode else "remote-file",
                           args.target, args.server_mode)
            try:
                run_checks(make_remote, args.only)
            finally:
                for page in pages:
                    page.close()
            print("PASS features")
            return
        target_server, target = start_target_site()
        with tempfile.TemporaryDirectory() as directory:
            fixture = write_fixture(directory, make_map(target))
            write_data(fixture, target)
            QuietOrbit.team_path = str(fixture / "team.json")
            server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietOrbit, directory=str(fixture)))
            Thread(target=server.serve_forever, daemon=True).start()
            browser = playwright.chromium.launch(executable_path="/usr/bin/chromium", headless=True,
                                                 args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                for mode, url in (("file", (fixture / "index.html").as_uri()),
                                  ("server", f"http://localhost:{server.server_port}/index.html")):
                    context = browser.new_context(viewport=VIEW)

                    def make_local(context=context, mode=mode, url=url):
                        for old in context.pages:
                            old.close()
                        page = context.new_page()
                        prepare_page(page)
                        return Ctx(page, url, mode, target, mode == "server")
                    try:
                        run_checks(make_local, args.only)
                    finally:
                        context.close()
            finally:
                browser.close()
                server.shutdown()
                target_server.shutdown()
    print("PASS features")


if __name__ == "__main__":
    main()
