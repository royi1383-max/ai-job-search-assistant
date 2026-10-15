"""Starts the job-search server hidden, keeps it alive, refreshes the results
every REFRESH_EVERY_H hours and (with --open) opens the browser.

Run with pythonw so no console window appears. Safe to start more than once.
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("JOBAI_PORT", "8743"))
URL = f"http://localhost:{PORT}"
REFRESH_EVERY_H = 6
RETRY_MIN = 30
NO_WINDOW = 0x08000000
LOGS = os.path.join(ROOT, "logs")


def log(msg: str) -> None:
    try:
        os.makedirs(LOGS, exist_ok=True)
        with open(os.path.join(LOGS, "launcher.log"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def python_exe() -> str:
    exe = sys.executable
    if os.path.basename(exe).lower() == "pythonw.exe":
        exe = os.path.join(os.path.dirname(exe), "python.exe")
    return exe


def wait_for_port(seconds: int) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if port_open(PORT):
            return True
        time.sleep(1)
    return False


def results_age_h():
    try:
        with open(os.path.join(ROOT, "data", "last_results.json"), encoding="utf-8") as f:
            ts = json.load(f)["ts"]
        return (datetime.now() - datetime.fromisoformat(ts)).total_seconds() / 3600
    except Exception:
        return None


def refresh_loop() -> None:
    time.sleep(20)
    last_try = 0.0
    while True:
        try:
            age = results_age_h()
            if (age is None or age >= REFRESH_EVERY_H) and time.time() - last_try > RETRY_MIN * 60:
                last_try = time.time()
                log("refresh: start")
                os.makedirs(LOGS, exist_ok=True)
                with open(os.path.join(LOGS, "refresh.log"), "a", encoding="utf-8") as out:
                    r = subprocess.run([python_exe(), "-m", "tools.refresh_once"], cwd=ROOT, stdout=out, stderr=out,
                                       timeout=45 * 60, creationflags=NO_WINDOW)
                log(f"refresh: done rc={r.returncode}")
        except Exception as e:  # keep the loop alive no matter what
            log(f"refresh: error {e!r}")
        time.sleep(600)


def start_server() -> subprocess.Popen:
    os.makedirs(LOGS, exist_ok=True)
    out = open(os.path.join(LOGS, "server.log"), "a", encoding="utf-8")
    env = {**os.environ, "JOBAI_EXTERNAL_REFRESH": "1", "PYTHONUTF8": "1"}
    return subprocess.Popen(
        [python_exe(), "-m", "streamlit", "run", "app.py", "--server.port", str(PORT), "--server.address", "127.0.0.1",
         "--server.headless", "true", "--browser.gatherUsageStats", "false"],
        cwd=ROOT, stdout=out, stderr=out, env=env, creationflags=NO_WINDOW)


def main() -> None:
    os.chdir(ROOT)
    want_browser = "--open" in sys.argv
    if port_open(PORT):                       # already running
        if want_browser:
            webbrowser.open(URL)
        return
    guard = socket.socket()
    try:
        guard.bind(("127.0.0.1", PORT + 1))   # one launcher at a time
    except OSError:
        if want_browser and wait_for_port(90):
            webbrowser.open(URL)
        return
    threading.Thread(target=refresh_loop, daemon=True).start()
    opened = False
    while True:
        proc = start_server()
        log(f"server started pid={proc.pid}")
        if want_browser and not opened and wait_for_port(120):
            webbrowser.open(URL)
            opened = True
        code = proc.wait()
        log(f"server exited code={code}; restarting")
        time.sleep(5)


if __name__ == "__main__":
    main()
