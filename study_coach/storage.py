"""Saves each course and the student's progress as a JSON file in data/."""

import json
import uuid
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _path(course_id: str) -> Path:
    return DATA_DIR / f"{course_id}.json"


def create_course(subject: str, text: str, source_file: str) -> dict:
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
    save(course)
    return course


def load(course_id: str) -> dict:
    path = _path(course_id)
    if not path.exists():
        raise ValueError(f"No course with id '{course_id}'. Use list_courses to see your courses.")
    return json.loads(path.read_text(encoding="utf-8"))


def save(course: dict) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    _path(course["id"]).write_text(json.dumps(course, indent=2, ensure_ascii=False), encoding="utf-8")


def list_all() -> list[dict]:
    if not DATA_DIR.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(DATA_DIR.glob("*.json"))]
