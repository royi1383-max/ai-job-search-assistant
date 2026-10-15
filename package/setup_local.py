"""One-time setup, run by Install.bat: private Python environment, shortcuts, first start."""
import os
import shutil
import subprocess
import sys

SRC = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("JOBAI_INSTALL_DIR") or os.path.join(os.path.expanduser("~"), "JobAI-Search")
if os.environ.get("JOBAI_SKIP_SHORTCUTS"):
    ROOT = SRC                                            # test runs install in place
VENV = os.path.join(ROOT, ".venv")
NO_WINDOW, DETACHED = 0x08000000, 0x00000008

SHORTCUT_PS = """
$ws = New-Object -ComObject WScript.Shell
$pyw = '__PYW__'
$launcher = '__ROOT__\\launcher.py'
function Make($path, $arguments) {
  $s = $ws.CreateShortcut($path)
  $s.TargetPath = $pyw
  $s.Arguments = $arguments
  $s.WorkingDirectory = '__ROOT__'
  $s.WindowStyle = 7
  $s.Save()
}
$desktop = [Environment]::GetFolderPath('Desktop')
$startup = [Environment]::GetFolderPath('Startup')
Make (Join-Path $desktop '__NAME__.lnk') ('"' + $launcher + '" --open')
Make (Join-Path $startup 'JobAI-Search.lnk') ('"' + $launcher + '"')
"""


def copy_app() -> None:
    """Install into a short permanent folder, so deleting Downloads or a long path cannot break it.
    Re-running updates the code and keeps the user's own data (profile, results, marks)."""
    if os.path.normcase(SRC) == os.path.normcase(ROOT):
        return
    print("מעתיק את האפליקציה אל " + ROOT)
    for base, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if d not in (".venv", "__pycache__", "logs")]
        rel = os.path.relpath(base, SRC)
        os.makedirs(os.path.join(ROOT, rel), exist_ok=True)
        for f in files:
            dst = os.path.join(ROOT, rel, f)
            if rel.split(os.sep)[0] == "data" and os.path.exists(dst):
                continue
            shutil.copy2(os.path.join(base, f), dst)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Hebrew in any console
    except Exception:
        pass
    if sys.version_info < (3, 10):
        print("נדרש Python 3.10 ומעלה. Python 3.10+ is required.")
        return 1
    copy_app()
    if not os.path.exists(os.path.join(VENV, "Scripts", "python.exe")):
        print("יוצר סביבה פרטית...")
        subprocess.check_call([sys.executable, "-m", "venv", VENV])
    py = os.path.join(VENV, "Scripts", "python.exe")
    pyw = os.path.join(VENV, "Scripts", "pythonw.exe")
    print("מתקין חבילות (כמה דקות, רק בפעם הראשונה)...")
    subprocess.check_call([py, "-m", "pip", "install", "--disable-pip-version-check", "-r",
                           os.path.join(ROOT, "requirements.txt")])

    if os.environ.get("JOBAI_SKIP_SHORTCUTS"):            # used when testing the installer
        print("skipping shortcuts")
    else:
        make_shortcuts(pyw)
    return launch(pyw)


def make_shortcuts(pyw: str) -> None:
    script = (SHORTCUT_PS.replace("__PYW__", pyw).replace("__ROOT__", ROOT).replace("__NAME__", "חיפוש עבודה"))
    ps1 = os.path.join(ROOT, "make_shortcuts.ps1")
    with open(ps1, "w", encoding="utf-8-sig") as f:      # BOM so PowerShell 5 reads Hebrew correctly
        f.write(script)
    subprocess.check_call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1])
    os.remove(ps1)


def launch(pyw: str) -> int:
    print("מפעיל את האפליקציה...")
    subprocess.Popen([pyw, os.path.join(ROOT, "launcher.py")] + ([] if os.environ.get("JOBAI_SKIP_SHORTCUTS") else ["--open"]), cwd=ROOT,
                     creationflags=NO_WINDOW | DETACHED, close_fds=True)
    print()
    print("מוכן! נוצר קיצור 'חיפוש עבודה' בשולחן העבודה.")
    print("האפליקציה תעלה לבד בכל הפעלה של המחשב. החיפוש הראשון לוקח כ-5 דקות.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
