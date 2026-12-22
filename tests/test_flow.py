import pytest
from mcp.server.mcpserver.exceptions import ToolError

import server
from study_coach import quiz, storage


def make_questions(n):
    return [server.Question(question=f"Q{i}", options=["a", "b", "c", "d"], answer="A") for i in range(n)]


@pytest.fixture
def course_id(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(server, "SHEETS_DIR", tmp_path / "sheets")
    # No real network in these tests: pretend YouTube returned one video.
    fake_video = {"title": "Intro", "channel": "Prof", "duration": "5:00", "url": "https://www.youtube.com/watch?v=x"}
    monkeypatch.setattr(server.videos, "search_videos", lambda topic, lesson: [fake_video])
    course_file = tmp_path / "course.txt"
    course_file.write_text("Photosynthesis turns light into chemical energy.", encoding="utf-8")
    exam_file = tmp_path / "exam.txt"
    exam_file.write_text("Exercise 1: explain photosynthesis.", encoding="utf-8")
    result = server.upload_course("Biology", file_path=str(course_file))
    return result.split("course_id = ")[1].split("\n")[0]


def test_grade_counts_correct_wrong_and_skipped():
    qs = [{"question": "q", "options": ["a", "b", "c", "d"], "answer": "B"}] * 3
    result = quiz.grade(qs, ["b", "A", "?"])
    assert (result["correct"], result["skipped"], len(result["corrections"])) == (1, 1, 2)


def test_placement_levels():
    assert quiz.level_from_placement({"correct": 5, "skipped": 0}) == "advanced"
    assert quiz.level_from_placement({"correct": 1, "skipped": 1}) == "beginner"
    assert quiz.level_from_placement({"correct": 0, "skipped": 4}) is None  # ask the student instead


def test_quiz_needs_right_number_of_questions(course_id):
    with pytest.raises(ToolError):
        server.create_quiz(course_id, "quiz_1", make_questions(10))


def test_lesson_2_locked_until_quiz_1_passed(course_id):
    server.set_student_level(course_id, "beginner")
    with pytest.raises(ToolError):
        server.start_lesson(course_id, 2)


def test_full_journey(course_id, tmp_path):
    # Placement: student skips everything -> must ask their level
    server.create_quiz(course_id, "placement", make_questions(5))
    assert "set_student_level" in server.grade_quiz(course_id, ["?"] * 5)
    server.set_student_level(course_id, "intermediate")

    # Lesson 1 + failing then passing test 1
    assert "LESSON 1" in server.start_lesson(course_id, 1)
    server.create_quiz(course_id, "quiz_1", make_questions(30))
    assert "Not passed" in server.grade_quiz(course_id, ["B"] * 30)
    server.create_quiz(course_id, "quiz_1", make_questions(30))
    assert "PASSED" in server.grade_quiz(course_id, ["A"] * 30)

    # Lesson 2 + test 2, then lesson 3 and exams are unlocked
    assert "LESSON 2" in server.start_lesson(course_id, 2)
    server.create_quiz(course_id, "quiz_2", make_questions(30))
    assert "PASSED" in server.grade_quiz(course_id, ["A"] * 25 + ["C"] * 5)  # 83%
    assert "LESSON 3" in server.start_lesson(course_id, 3)
    assert "PROFESSOR'S EXAM" in server.correct_exam(course_id, str(tmp_path / "exam.txt"))
    assert "Saved to" in server.save_study_sheet(course_id, "Exam 1 correction", "...")
    progress = server.get_progress(course_id)
    assert "- placement: 0%\n" in progress and "quiz_2: 83% (passed)" in progress


def test_lesson_includes_videos_and_links(course_id):
    server.set_student_level(course_id, "beginner")
    lesson = server.start_lesson(course_id, 1)
    assert "Intro (Prof, 5:00): https://www.youtube.com/watch?v=x" in lesson
    assert "Khan Academy" in lesson


def test_resources_fall_back_to_links_when_video_search_fails(monkeypatch):
    monkeypatch.setattr(server.videos, "search_videos", lambda topic, lesson: [])
    text = server.find_learning_resources("derivatives", 2)
    assert "video search unavailable" in text
    assert "youtube.com/results?search_query=derivatives" in text


@pytest.mark.parametrize("bad_answer", ["", "AB", "E", "ABCD"])
def test_answer_key_must_be_one_letter(bad_answer):
    questions = [{"question": "q", "options": ["a", "b", "c", "d"], "answer": "A"}] * 4
    questions.append({"question": "q", "options": ["a", "b", "c", "d"], "answer": bad_answer})
    with pytest.raises(ValueError):
        quiz.validate_questions("placement", questions)


def test_answer_key_is_cleaned():
    questions = [{"question": "q", "options": ["a", "b", "c", "d"], "answer": " b"} for _ in range(5)]
    quiz.validate_questions("placement", questions)
    assert questions[0]["answer"] == "B"


def test_tests_locked_until_level_is_known(course_id):
    with pytest.raises(ToolError, match="level first"):
        server.create_quiz(course_id, "quiz_1", make_questions(30))


def test_error_message_reaches_the_ai(course_id):
    # The SDK hides the text of ordinary errors; ours must arrive as a ToolError with its message.
    with pytest.raises(ToolError, match="Lesson 2 unlocks after"):
        server.set_student_level(course_id, "beginner")
        server.start_lesson(course_id, 2)


def test_study_sheet_names_keep_accented_letters(course_id):
    path = server.save_study_sheet(course_id, "Examen corrigé 1", "...")
    assert path.endswith("examen-corrige-1.md")


def _reach_lesson_3(course_id):
    server.set_student_level(course_id, "advanced")
    for kind in ("quiz_1", "quiz_2"):
        server.create_quiz(course_id, kind, make_questions(30))
        server.grade_quiz(course_id, ["A"] * 30)


def test_quiz_3_locked_until_quiz_2_passed(course_id):
    server.set_student_level(course_id, "advanced")
    with pytest.raises(ToolError, match="Test 3 unlocks"):
        server.create_quiz(course_id, "quiz_3", make_questions(30))


def test_quiz_3_is_optional_and_on_course_details(course_id, tmp_path):
    _reach_lesson_3(course_id)
    offer = server.finish_lesson(course_id, 3)
    assert "OPTIONAL" in offer and "demonstrations" in offer and "ONLY on the uploaded course" in offer
    assert "correct_exam" in offer  # the student can say no and go to exams
    # Skipping test 3 does not block exam practice
    assert "PROFESSOR'S EXAM" in server.correct_exam(course_id, str(tmp_path / "exam.txt"))


def test_failing_quiz_3_blocks_nothing(course_id, tmp_path):
    _reach_lesson_3(course_id)
    server.create_quiz(course_id, "quiz_3", make_questions(30))
    result = server.grade_quiz(course_id, ["B"] * 30)
    assert "optional" in result and "finish_lesson" in result
    assert storage.load(storage.LOCAL_USER, course_id)["quiz_3_passed"] is False
    assert "PROFESSOR'S EXAM" in server.correct_exam(course_id, str(tmp_path / "exam.txt"))
    # Retake and pass
    server.create_quiz(course_id, "quiz_3", make_questions(30))
    assert "PASSED" in server.grade_quiz(course_id, ["A"] * 30)
    assert storage.load(storage.LOCAL_USER, course_id)["quiz_3_passed"] is True
    assert "quiz_3: 100% (passed)" in server.get_progress(course_id)


def test_old_course_files_without_quiz_3_still_work(course_id):
    _reach_lesson_3(course_id)
    course = storage.load(storage.LOCAL_USER, course_id)
    del course["quiz_3_passed"]  # saved before test 3 existed
    storage.save(storage.LOCAL_USER, course)
    server.create_quiz(course_id, "quiz_3", make_questions(30))
    assert "PASSED" in server.grade_quiz(course_id, ["A"] * 30)


def test_after_quiz_2_student_chooses_exams_or_lesson_3(course_id):
    server.set_student_level(course_id, "advanced")
    server.create_quiz(course_id, "quiz_1", make_questions(30))
    server.grade_quiz(course_id, ["A"] * 30)
    server.create_quiz(course_id, "quiz_2", make_questions(30))
    result = server.grade_quiz(course_id, ["A"] * 30)
    assert "ASK THEM TO CHOOSE" in result
    assert "correct_exam" in result and "start_lesson lesson=3" in result
