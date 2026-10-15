"""Run the saved search once and store the result (used by launcher.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from modules import auto_refresh  # noqa: E402

if __name__ == "__main__":
    print("jobs:", auto_refresh.refresh_now())
