"""Check SSH map recovery through the v3.2.0 release bundle and the candidate ZIP."""
import io
import json
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from zipfile import ZIP_DEFLATED, ZipFile

from playwright.sync_api import expect, sync_playwright

from helpers import ROOT, QuietHandler, download_json, open_editor, saved_map, upload_json

sys.path.insert(0, str(ROOT))
import serve

class QuietOrbit(serve.OrbitHandler):
    def log_message(self, _format, *_args):
        pass


PRODUCT = (
    "index.html help.html styles.css css links.json links-data.js workspaces workspaces-data.js "
    "orbit.js serve.py sync.py windows README.md CHANGELOG.md docs/RDP_SIGNING.md "
    "docs/THIRD_PARTY_NOTICES.md fonts"
).split()
WINDOWS_FILES = ("Install-OrbitSsh.ps1", "OrbitSshLauncher.ps1", "Uninstall-OrbitSsh.ps1")
SSH = {"name": "Build SSH", "type": "ssh", "host": "192.0.2.40", "username": "Dev", "port": 2200, "moons": []}
MAP = {"groups": [{"id": "build", "name": "Build", "color": "#79d9f8", "links": [SSH]}]}
URI = "orbit-ssh://connect/v1/MTkyLjAuMi40MHxEZXZ8MjIwMA"


@contextmanager
def server(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as httpd:
        thread = Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}"
        finally:
            httpd.shutdown()
            thread.join()


def candidate_zip(directory):
    path = directory / "candidate.zip"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for entry in PRODUCT:
            source = ROOT / entry
            paths = source.rglob("*") if source.is_dir() else [source]
            for file in paths:
                if file.is_file():
                    archive.write(file, Path("candidate") / file.relative_to(ROOT))
    with ZipFile(path) as archive:
        assert all(f"candidate/windows/{name}" in archive.namelist() for name in WINDOWS_FILES)
        archive.extractall(directory)
    return directory / "candidate"


def recover_with_old_bundle(browser, base):
    for action in ("open", "save", "reset"):
        with browser.new_context() as context:
            page = context.new_page()
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(f"{base}/candidate/index.html")
            open_editor(page)
            upload_json(page, "Import a file", MAP)
            page.get_by_role("button", name="Replace my map", exact=True).click()
            original = saved_map(page)
            assert json.loads(original)["groups"][0]["links"][0] == SSH
            backup = download_json(page, "Whole map (JSON)")

            page.goto(f"{base}/old/index.html")
            expect(page.locator(".home-hub").first).to_be_visible()
            assert saved_map(page) == original
            assert not page.get_by_text("Build SSH", exact=True).count()
            if action == "open":
                continue

            open_editor(page)
            if action == "save":
                upload_json(page, "Import a file", {"groups": [{"name": "Old Orbit save", "links": []}]})
                page.get_by_role("button", name="Replace my map", exact=True).click()
            else:
                page.get_by_role("button", name="Reset to file data", exact=True).click()
            assert saved_map(page) != original
            assert page.evaluate("localStorage.getItem('orbit:map:v1:unreadable')") == original

            page.goto(f"{base}/candidate/index.html")
            open_editor(page)
            upload_json(page, "Import a file", backup)
            page.get_by_role("button", name="Replace my map", exact=True).click()
            assert json.loads(saved_map(page))["groups"][0]["links"][0] == SSH
    print("PASS SSH21/SSH22 v3.2.0 open, save, reset, and recovery")


def check_extracted_link(browser, url):
    with browser.new_context() as context:
        page = context.new_page()
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(url)
        assert page.evaluate("typeof window.OrbitTest") == "undefined"
        open_editor(page)
        upload_json(page, "Import a file", MAP)
        page.get_by_role("button", name="Replace my map", exact=True).click()
        page.locator("#menu-close").click()
        page.locator("#view-toggle").click()
        link = page.locator(".list-link").filter(has_text="Build SSH")
        cdp = context.new_cdp_session(page)
        cdp.send("Page.enable")
        requests = []
        cdp.on("Page.frameRequestedNavigation", lambda event: requests.append(event["url"]))
        link.click()
        page.wait_for_timeout(250)
        assert requests == [URI], requests
        assert page.url == url and len(context.pages) == 1
        page.locator("#edit-toggle").click()
        link.click()
        command = "ssh -l Dev -p 2200 192.0.2.40"
        expect(page.get_by_label("SSH command", exact=True)).to_have_value(command)
        page.evaluate("""Object.defineProperty(navigator, 'clipboard', {value: {
            writeText: async text => { window.copiedCommand = text; }
        }})""")
        page.get_by_role("button", name="Copy SSH command").click()
        assert page.evaluate("window.copiedCommand") == command
        print(f"PASS SSH23 candidate ZIP SSH handoff and copy ({url.split(':', 1)[0]})")


def check_generated_sources(browser, directory):
    workspaces = directory / "workspaces"
    workspaces.mkdir(exist_ok=True)
    workspace_file = workspaces / "ssh-fixture.json"
    workspace_file.write_text(json.dumps({"name": "SSH Workspace", **MAP}))
    team_file = directory / "fixture-team.json"
    team_file.write_text(json.dumps(MAP))
    subprocess.run([sys.executable, "sync.py", "--team", str(team_file)], cwd=directory,
                   check=True, capture_output=True)
    # Leave different data in the served files to distinguish precedence.
    changed = {"groups": [{**MAP["groups"][0], "links": [
        {**SSH, "host": "192.0.2.41", "port": 2201}
    ]}]}
    workspace_file.write_text(json.dumps({"name": "SSH Workspace", **changed}))
    team_file.write_text(json.dumps(changed))

    def exercise(url, expected):
        with browser.new_context() as context:
            page = context.new_page()
            page.goto(url)
            page.locator("#workspace-switch").select_option("ssh-fixture")
            open_editor(page)
            team = page.locator(".editor-tree-planet").filter(has_text="Build SSH").first
            team.click()
            expect(page.get_by_text(f"SSH: Dev@{expected}", exact=True)).to_be_visible()
            page.locator(".editor-tree-planet").filter(has_text="Build SSH").last.click()
            expect(page.get_by_label("SSH command", exact=True)).to_have_value(
                f"ssh -l Dev -p {expected.split(':')[1]} {expected.split(':')[0]}")

    exercise((directory / "index.html").as_uri(), "192.0.2.40:2200")
    class ServingTeam(QuietOrbit):
        team_path = team_file

    with server(partial(ServingTeam, directory=str(directory))) as base:
        exercise(f"{base}/index.html", "192.0.2.41:2201")
    workspace_file.unlink()
    with server(partial(QuietOrbit, directory=str(directory))) as base:
        exercise(f"{base}/index.html", "192.0.2.40:2200")
    print("PASS SSH07 generated, served, and fallback workspace and team data")


def main():
    with tempfile.TemporaryDirectory(prefix="orbit-ssh-release-") as temp, sync_playwright() as playwright:
        directory = Path(temp)
        old_zip = subprocess.check_output(["git", "archive", "--format=zip", "v3.2.0", "--", *PRODUCT], cwd=ROOT)
        with ZipFile(io.BytesIO(old_zip)) as archive:
            archive.extractall(directory / "old")
        candidate = candidate_zip(directory)
        browser = playwright.chromium.launch()
        with server(partial(QuietHandler, directory=str(directory))) as base:
            recover_with_old_bundle(browser, base)
        check_extracted_link(browser, (candidate / "index.html").as_uri())
        with server(partial(QuietOrbit, directory=str(candidate))) as base:
            check_extracted_link(browser, f"{base}/index.html")
        check_generated_sources(browser, candidate)
        browser.close()


if __name__ == "__main__":
    main()
