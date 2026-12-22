"""All configuration in one place, read from environment variables.

Local mode (default): Claude Desktop/Code starts server.py on the student's computer (stdio).
Hosted mode (STUDY_COACH_HOSTED=1): one server online, students connect by URL and log in with GitHub.
"""

import os
from pathlib import Path

HOSTED = os.environ.get("STUDY_COACH_HOSTED") == "1"

# Where courses and progress are saved (a Fly.io volume in hosted mode)
DATA_DIR = Path(os.environ.get("STUDY_COACH_DATA") or Path(__file__).resolve().parent.parent / "data")

# Hosted mode only
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")  # required, e.g. https://my-app.fly.dev
PORT = int(os.environ.get("PORT", "8080"))
GITHUB_CLIENT_ID = os.environ.get("GITHUB_CLIENT_ID", "")
GITHUB_CLIENT_SECRET = os.environ.get("GITHUB_CLIENT_SECRET", "")
