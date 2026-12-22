"""Saves each course and the student's progress as a JSON file.

Local mode: one student, files in data/.
Hosted mode: one folder per logged-in user, data/users/<user_id>/, so nobody sees someone else's courses.
"""

import json
import re
import uuid
from pathlib import Path

from . import settings

DATA_DIR = settings.DATA_DIR
LOCAL_USER = "local"
MAX_COURSES_PER_USER = 50  # protects the hosted server's disk


def _user_dir(user_id: str) -> Path:
    if user_id == LOCAL_USER:
        return DATA_DIR  # same place as before, so existing local courses keep working
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", user_id)[:64]
    return DATA_DIR / "users" / safe


def _path(user_id: str, course_id: str) -> Path:
    # A course id is 8 hex characters. Checking it also stops tricks like "../other-user/abc".
    if not re.fullmatch(r"[0-9a-f]{8}", course_id or ""):
        raise ValueError(f"No course with id '{course_id}'. Use list_courses to see your courses.")
    return _user_dir(user_id) / f"{course_id}.json"


def create_course(user_id: str, subject: str, text: str, source_file: str) -> dict:
    if len(list_all(user_id)) >= MAX_COURSES_PER_USER:
        raise ValueError(f"You already have {MAX_COURSES_PER_USER} courses. Delete one with delete_my_course first.")
    course = {
        "id": uuid.uuid4().hex[:8],
        "subject": subject,
        "source_file": source_file,
        "text": text,
        "student_level": None,  # "beginner" | "intermediate" | "advanced"
        "quiz_1_passed": False,
        "quiz_2_passed": False,
        "quiz_3_passed": False,  # optional test after lesson 3
        "pending_quiz": None,  # the quiz the student is answering right now
        "history": [],  # every graded quiz
    }
    save(user_id, course)
    return course


def load(user_id: str, course_id: str) -> dict:
    path = _path(user_id, course_id)
    if not path.exists():
        raise ValueError(f"No course with id '{course_id}'. Use list_courses to see your courses.")
    return json.loads(path.read_text(encoding="utf-8"))


def save(user_id: str, course: dict) -> None:
    path = _path(user_id, course["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(course, indent=2, ensure_ascii=False), encoding="utf-8")


def list_all(user_id: str) -> list[dict]:
    folder = _user_dir(user_id)
    if not folder.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def delete(user_id: str, course_id: str) -> None:
    path = _path(user_id, course_id)
    if not path.exists():
        raise ValueError(f"No course with id '{course_id}'. Use list_courses to see your courses.")
    path.unlink()
