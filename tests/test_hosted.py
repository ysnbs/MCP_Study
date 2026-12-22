"""Hosted mode: each GitHub user has their own private courses, and the AI sends text instead of file paths."""

import pytest
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError

import server
from study_coach import settings, storage

COURSE = "Photosynthesis turns light into chemical energy."


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    """Pretend we run online. Returns a function to switch the logged-in user."""
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(server, "SHEETS_DIR", tmp_path / "sheets")
    monkeypatch.setattr(settings, "HOSTED", True)
    monkeypatch.setattr(server.videos, "search_videos", lambda topic, lesson: [])

    def login_as(subject):
        token = None if subject is None else AccessToken(token="t", client_id="claude", scopes=[], subject=subject)
        monkeypatch.setattr(server, "get_access_token", lambda: token)

    login_as("gh-1")
    return login_as


def _course_id(result: str) -> str:
    return result.split("course_id = ")[1].split("\n")[0]


def test_users_cannot_see_each_other(hosted):
    alice_course = _course_id(server.upload_course("Biology", course_text=COURSE))
    hosted("gh-2")  # Bob logs in
    assert "No courses yet" in server.list_courses()
    with pytest.raises(ToolError, match="No course"):
        server.get_progress(alice_course)
    hosted("gh-1")  # back to Alice
    assert alice_course in server.list_courses()


def test_not_logged_in_is_refused(hosted):
    hosted(None)
    with pytest.raises(ToolError, match="not logged in"):
        server.list_courses()


def test_hosted_needs_text_not_a_path(hosted, tmp_path):
    course_file = tmp_path / "course.txt"
    course_file.write_text(COURSE, encoding="utf-8")
    with pytest.raises(ToolError, match="can't open files"):
        server.upload_course("Biology", file_path=str(course_file))
    with pytest.raises(ToolError, match="Send the course text"):
        server.upload_course("Biology")
    assert "PLACEMENT QUIZ" in server.upload_course("Biology", course_text=COURSE)


def test_long_text_is_cut(hosted):
    result = server.upload_course("Biology", course_text="x" * 100_000)
    assert "text cut" in result


def test_course_id_cannot_escape_the_user_folder(hosted):
    for bad in ("../gh-2/abcd1234", "..", "ABCDEFGH", ""):
        with pytest.raises(ToolError, match="No course"):
            server.get_progress(bad)


def test_delete_my_course(hosted):
    course_id = _course_id(server.upload_course("Biology", course_text=COURSE))
    hosted("gh-2")
    with pytest.raises(ToolError):
        server.delete_my_course(course_id)  # Bob can't delete Alice's course
    hosted("gh-1")
    assert "deleted" in server.delete_my_course(course_id)
    assert "No courses yet" in server.list_courses()


def test_course_limit_per_user(hosted, monkeypatch):
    monkeypatch.setattr(storage, "MAX_COURSES_PER_USER", 2)
    server.upload_course("A", course_text=COURSE)
    server.upload_course("B", course_text=COURSE)
    with pytest.raises(ToolError, match="delete_my_course"):
        server.upload_course("C", course_text=COURSE)


def test_study_sheet_is_given_to_the_student_not_saved_on_server(hosted, tmp_path):
    course_id = _course_id(server.upload_course("Biology", course_text=COURSE))
    result = server.save_study_sheet(course_id, "Summary", "...")
    assert "download" in result
    assert not (tmp_path / "sheets").exists()


def test_local_mode_also_accepts_text(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path / "data")
    assert "course_id" in server.upload_course("Biology", course_text=COURSE)
    assert list((tmp_path / "data").glob("*.json"))  # local courses stay directly in data/
