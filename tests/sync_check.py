"""Data generation checks for links and bundled workspaces."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from helpers import ROOT, check

sys.path.insert(0, str(ROOT))
from sync import validate_ssh_fields


def run(directory, *args):
    return subprocess.run([sys.executable, "sync.py", *args], cwd=directory, text=True, capture_output=True)


def main():
    fixture = json.loads((ROOT / "tests/fixtures/ssh.json").read_text())
    for case in fixture["valid"]:
        validate_ssh_fields(case["input"], "Fixture")
    for fields in fixture["invalid"]:
        try:
            validate_ssh_fields(fields, "Fixture")
        except ValueError:
            continue
        raise AssertionError(f"Accepted invalid SSH fields: {fields}")
    with tempfile.TemporaryDirectory(prefix="orbit-sync-") as temp:
        root = Path(temp)
        shutil.copy2(ROOT / "sync.py", root / "sync.py")
        shutil.copy2(ROOT / "links.json", root / "links.json")
        (root / "workspaces").mkdir()
        shutil.copy2(ROOT / "workspaces/dev-toolbox.json", root / "workspaces/dev-toolbox.json")
        result = run(root)
        check(result.returncode == 0, f"sync.py writes valid maps: {result.stderr}")
        expected = json.loads((root / "workspaces/dev-toolbox.json").read_text())
        generated = (root / "workspaces-data.js").read_text().split("window.ORBIT_WORKSPACES = ", 1)[1]
        check(json.loads(generated.removesuffix(";\n")) == [{"id": "dev-toolbox", "name": expected["name"],
              "map": {key: value for key, value in expected.items() if key != "name"}}], "generated workspace data matches source")

        addresses = []
        for sun in expected["groups"]:
            for planet in sun["links"]:
                if planet.get("type") != "group":
                    addresses.append(planet["url"])
                addresses.extend(moon["url"] for moon in planet.get("moons", []))
        check(bool(addresses) and len(set(addresses)) == len(addresses), "default workspace destinations are nonempty and unique")

        (root / "workspaces/dev-toolbox.json").unlink()
        result = run(root)
        check(result.returncode == 0 and not (root / "workspaces-data.js").exists(), "empty workspace folder removes generated file")

        (root / "workspaces").mkdir(exist_ok=True)
        shutil.copy2(ROOT / "workspaces/dev-toolbox.json", root / "workspaces/main.json")
        result = run(root)
        check(result.returncode != 0 and "Invalid workspace id" in result.stderr, "reserved workspace ids are rejected")
        links_file = root / "links-data.js"
        previous_links = links_file.read_bytes()
        (root / "links.json").write_text(json.dumps({"groups": []}))
        result = run(root)
        check(result.returncode != 0 and links_file.read_bytes() == previous_links,
              "invalid workspace preserves the previous links bundle")
        (root / "workspaces/main.json").unlink()
        ssh = {"name": "SSH Workspace", "groups": [{"name": "Build", "links": [
            {"name": "Build server", "type": "ssh", **fixture["valid"][0]["saved"]}
        ]}]}
        (root / "workspaces/ssh-lab.json").write_text(json.dumps(ssh))
        (root / "team.json").write_text(json.dumps({"groups": ssh["groups"]}))
        result = run(root, "--team", str(root / "team.json"))
        check(result.returncode == 0, f"Sync generates workspace and team SSH data: {result.stderr}")
        previous_workspaces = (root / "workspaces-data.js").read_bytes()
        (root / "workspaces/ssh-lab.json").unlink()
        result = run(root, "--team", str(root / "missing-team.json"))
        check(result.returncode != 0 and (root / "workspaces-data.js").read_bytes() == previous_workspaces,
              "missing team input preserves the previous workspace bundle")
        for file, variable in [("workspaces-data.js", "ORBIT_WORKSPACES"), ("team-data.js", "ORBIT_TEAM_DATA")]:
            text = (root / file).read_text().split(f"window.{variable} = ", 1)[1]
            data = json.loads(text.removesuffix(";\n"))
            if variable == "ORBIT_WORKSPACES":
                data = data[0]["map"]
            check(data["groups"] == ssh["groups"], f"{file} preserves SSH fields")
    print("PASS sync workspace data and SSH fixtures")


if __name__ == "__main__":
    main()
