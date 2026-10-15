"""Build a ready-to-send install package for one person.

    python -m tools.make_package --profile data/profiles/nofar.json --out dist/JobAI-Search.zip

The zip holds the app code, shared company lists, that person's profile and wide
default settings, and a double-click installer. Nothing of the sender's own data
(profile, feedback, results, browser logins) is included.
"""
import argparse
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = "JobAI-Search"

CODE_FILES = ["app.py", "config.py", "requirements.txt"]
CODE_DIRS = ["modules", "tools"]
SHARED_DATA = ["linkedin_company_ids.json", "discovered_boards.json", "career_urls.json"]   # company lists, no personal data
PACKAGE_FILES = ["launcher.py", "setup_local.py", "Install.bat", "Connect-HireMe.bat", "README-HE.txt"]
TOOLS_SKIP = {"make_package.py", "make_html.py", "job_board_template.html", "publish_board.py"}


def _add_text(z: zipfile.ZipFile, name: str, text: str, crlf: bool = False, bom: bool = False) -> None:
    text = text.replace("\r\n", "\n")
    if crlf:
        text = text.replace("\n", "\r\n")
    z.writestr(f"{TOP}/{name}", (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))


def build(profile_path: str, out_path: str) -> None:
    profile = json.load(open(profile_path, encoding="utf-8"))
    import config
    ui = profile.get("ui_defaults") or {}
    settings = {"categories": ui.get("categories") or list(config.ROLE_CATEGORIES), "exp_level": "All Levels",
                "sources": None, "custom_role": ""}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in CODE_FILES:
            z.write(os.path.join(ROOT, f), f"{TOP}/{f}")
        for d in CODE_DIRS:
            for base, dirs, files in os.walk(os.path.join(ROOT, d)):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for f in files:
                    if f.endswith((".pyc", ".log")) or (d == "tools" and f in TOOLS_SKIP):
                        continue
                    full = os.path.join(base, f)
                    z.write(full, f"{TOP}/" + os.path.relpath(full, ROOT).replace(os.sep, "/"))
        for f in SHARED_DATA:
            p = os.path.join(ROOT, "data", f)
            if os.path.exists(p):
                z.write(p, f"{TOP}/data/{f}")
        _add_text(z, "data/profile.json", json.dumps(profile, ensure_ascii=False, indent=1))
        _add_text(z, "data/search_settings.json", json.dumps(settings, ensure_ascii=False))
        for f in PACKAGE_FILES:
            text = open(os.path.join(ROOT, "package", f), encoding="utf-8").read()
            _add_text(z, f, text, crlf=f.endswith(".bat"), bom=f.endswith(".txt"))
    print(f"wrote {out_path}: {os.path.getsize(out_path) // 1024} KB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    sys.path.insert(0, ROOT)
    build(a.profile, a.out)
