"""Study Coach - an MCP server that helps students prepare for exams.

Flow:  upload course -> placement quiz (5 questions) -> lesson 1 (simple) -> test 1 (30 questions)
       -> lesson 2 (detailed) -> test 2 (30 questions) -> lesson 3 (every detail, optional)
       -> correct the professor's past exams and generate 3 new ones.

The server doesn't call an AI model itself. The AI app connected to it (e.g. Claude Desktop) writes the
lessons and questions. The server stores the course, enforces the order of the steps, and grades quizzes.

Two ways to run it (see study_coach/settings.py):
- local (default): started by Claude Desktop/Code on the student's computer, talks over stdio.
- hosted (STUDY_COACH_HOSTED=1): online over HTTP, every student logs in with GitHub and gets their own data.
"""

import functools
import re
import unicodedata
from pathlib import Path

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from study_coach import pedagogy, quiz, settings, storage, videos
from study_coach.files import limit_text, read_document


def _create_server() -> MCPServer:
    if not settings.HOSTED:
        return MCPServer("study-coach")

    # Hosted: our server is the OAuth "authorization server"; the login itself is done by GitHub.
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions

    from study_coach.github_auth import CALLBACK_PATH, CONSENT_PATH, GitHubOAuthProvider

    if not (settings.PUBLIC_URL and settings.GITHUB_CLIENT_ID and settings.GITHUB_CLIENT_SECRET):
        raise SystemExit("Hosted mode needs PUBLIC_URL, GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET (see README).")
    provider = GitHubOAuthProvider(
        db_path=settings.DATA_DIR / "auth.sqlite3",
        public_url=settings.PUBLIC_URL,
        client_id=settings.GITHUB_CLIENT_ID,
        client_secret=settings.GITHUB_CLIENT_SECRET,
    )
    server = MCPServer(
        "study-coach",
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=settings.PUBLIC_URL,
            resource_server_url=f"{settings.PUBLIC_URL}/mcp",
            validate_token_resource=False,
            client_registration_options=ClientRegistrationOptions(enabled=True),  # lets claude.ai register itself
            revocation_options=RevocationOptions(enabled=True),
        ),
    )
    server.custom_route(CONSENT_PATH, methods=["GET", "POST"])(provider.handle_consent)
    server.custom_route(CALLBACK_PATH, methods=["GET"])(provider.handle_callback)
    return server


mcp = _create_server()


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    """Fly.io checks this to know the server is alive."""
    return PlainTextResponse("ok")

SHEETS_DIR = Path(__file__).resolve().parent / "study_sheets"


def study_tool(fn):
    """Register fn as an MCP tool.
    Our code raises ValueError with a helpful message (e.g. "Lesson 2 unlocks after...").
    The MCP SDK hides the text of ordinary errors from the AI, so we turn them into ToolError,
    whose message the AI does see."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as error:
            raise ToolError(str(error)) from error

    return mcp.tool()(wrapper)


class Question(BaseModel):
    question: str
    options: list[str] = Field(description="Exactly 4 options, in order A, B, C, D")
    answer: str = Field(description="The right letter: A, B, C or D")
    explanation: str = Field(default="", description="Why this answer is right (shown after grading)")


# ---------- Who is calling ----------

def _user() -> str:
    """Local mode has one student. Hosted mode: the GitHub account from the login token (e.g. 'gh-12345')."""
    if not settings.HOSTED:
        return storage.LOCAL_USER
    token = get_access_token()
    if token is None or not token.subject:
        raise ValueError("You are not logged in. Reconnect the Study Coach connector and log in with GitHub.")
    return token.subject


def _get_text(file_path: str, text: str, what: str) -> tuple[str, str]:
    """The course/exam text, either sent by the AI (text) or read from a file on this computer (file_path).
    Returns (text, source)."""
    if text.strip():
        return limit_text(text), "sent by the AI"
    if not file_path:
        raise ValueError(f"Send the {what} text: read the file the student gave you and pass its full text.")
    if settings.HOSTED:
        raise ValueError(
            f"This Study Coach runs online, so it can't open files on the student's computer. "
            f"Read the {what} file yourself (PDF, Word, photo...) and send its full text instead of file_path."
        )
    return read_document(file_path), file_path


# ---------- 1. Upload the course ----------

@study_tool
def upload_course(subject: str, file_path: str = "", course_text: str = "") -> str:
    """Start a study plan for a course. subject is a short name like 'Linear algebra - chapter 3'.
    Send the course with course_text: the full text of the file the student attached (read it yourself,
    including scanned pages). On a local install you can give file_path instead (absolute path to a
    .pdf, .docx, .txt or .md file; scanned PDFs are read with OCR)."""
    text, source = _get_text(file_path, course_text, "course")
    course = storage.create_course(_user(), subject, text, source)
    return (
        f"Course saved. course_id = {course['id']}\n\n"
        "NEXT STEP - PLACEMENT QUIZ: write 5 multiple-choice questions on this course, from easy to hard, "
        "to find the student's level. Call create_quiz with kind='placement'. "
        "Tell the student they can answer '?' if they don't know.\n\n"
        f"=== COURSE TEXT ===\n{text}"
    )


@study_tool
def list_courses() -> str:
    """List all uploaded courses and their progress."""
    courses = storage.list_all(_user())
    if not courses:
        return "No courses yet. Ask the student for a course file and call upload_course."
    return "\n".join(f"- {c['id']}: {c['subject']} -> {_progress_line(c)}" for c in courses)


# ---------- 2. Quizzes (placement, test 1, test 2) ----------

@study_tool
def create_quiz(course_id: str, kind: str, questions: list[Question]) -> str:
    """Save a quiz and get the version to show the student (without answers).
    kind: 'placement' (5 questions), 'quiz_1' (30 questions, after lesson 1), 'quiz_2' (30 questions, after lesson 2)
    or 'quiz_3' (30 questions, optional, after lesson 3: the course's demonstrations and details)."""
    course = storage.load(_user(), course_id)
    data = [q.model_dump() for q in questions]
    quiz.validate_questions(kind, data)

    if kind != "placement" and not course["student_level"]:
        raise ValueError("Find the student's level first (placement quiz or set_student_level).")
    if kind == "quiz_2" and not course["quiz_1_passed"]:
        raise ValueError("The student must pass quiz_1 before taking quiz_2.")
    if kind == "quiz_3" and not course["quiz_2_passed"]:
        raise ValueError("Test 3 unlocks with lesson 3, after the student passes quiz_2.")

    course["pending_quiz"] = {"kind": kind, "questions": data}
    storage.save(_user(), course)
    return (
        "Show the student this quiz exactly as written. Ask them to answer with letters "
        "(e.g. '1A 2C 3?'), then call grade_quiz.\n\n" + quiz.format_for_student(data)
    )


@study_tool
def grade_quiz(course_id: str, answers: list[str]) -> str:
    """Grade the student's answers to the current quiz. answers is one letter per question, in order;
    use '?' for a question the student skipped."""
    course = storage.load(_user(), course_id)
    pending = course["pending_quiz"]
    if not pending:
        raise ValueError("There is no quiz waiting for answers. Create one with create_quiz first.")

    kind = pending["kind"]
    result = quiz.grade(pending["questions"], answers)
    course["pending_quiz"] = None
    course["history"].append({"kind": kind, "percent": result["percent"], "passed": result["passed"]})

    summary = f"Score: {result['correct']}/{result['total']} ({result['percent']}%), skipped: {result['skipped']}."
    corrections = _format_corrections(result["corrections"])

    if kind == "placement":
        level = quiz.level_from_placement(result)
        if level is None:
            next_step = (
                "The student skipped most questions, so the result isn't reliable. Ask them: "
                "'What is your level in this subject: beginner, intermediate or advanced?' "
                "and call set_student_level with their answer."
            )
        else:
            course["student_level"] = level
            next_step = f"Student level set to '{level}'. Next: call start_lesson with lesson=1."
        storage.save(_user(), course)
        return f"{summary}\n{next_step}\n\n{corrections}"

    if kind == "quiz_3":
        course["quiz_3_passed"] = course.get("quiz_3_passed", False) or result["passed"]
        storage.save(_user(), course)
        if result["passed"]:
            next_step = "PASSED! The student masters every detail of the course. Next: exam practice -> correct_exam."
        else:
            next_step = (
                f"Not passed ({int(quiz.PASS_MARK * 100)}% needed), but test 3 is optional and blocks nothing. "
                "Re-explain the points below, then ask the student: retake test 3 (call finish_lesson with "
                "lesson=3) or go to exam practice (correct_exam)?"
            )
        return f"{summary}\n{next_step}\n\n{corrections}"

    lesson = 1 if kind == "quiz_1" else 2
    if result["passed"]:
        course[f"quiz_{lesson}_passed"] = True
        if lesson == 1:
            next_step = "PASSED! Congratulate the student. Next: call start_lesson with lesson=2."
        else:
            next_step = (
                "PASSED! Congratulate the student, then ASK THEM TO CHOOSE (wait for their answer, "
                "don't pick for them):\n"
                "'Do you want to go to the exams now, or first take lesson 3 with every detail of the course?'\n"
                "- Exams now: ask for the professor's past exams -> correct_exam\n"
                "- Lesson 3 first: every detail of the course, plus extra knowledge, then an optional test 3 "
                "-> start_lesson lesson=3"
            )
    else:
        next_step = (
            f"Not passed yet (you need {int(quiz.PASS_MARK * 100)}%). Re-explain the points below simply, "
            f"then call finish_lesson with lesson={lesson} to get a new test."
        )
    storage.save(_user(), course)
    return f"{summary}\n{next_step}\n\n{corrections}"


@study_tool
def set_student_level(course_id: str, level: str) -> str:
    """Set the student's level yourself, when they didn't answer the placement quiz.
    level: 'beginner', 'intermediate' or 'advanced'."""
    level = level.strip().lower()
    if level not in pedagogy.LEVEL_ADAPTATION:
        raise ValueError("level must be 'beginner', 'intermediate' or 'advanced'.")
    course = storage.load(_user(), course_id)
    course["student_level"] = level
    storage.save(_user(), course)
    return f"Level set to '{level}'. Next: call start_lesson with lesson=1."


# ---------- 3. Lessons ----------

@study_tool
def start_lesson(course_id: str, lesson: int) -> str:
    """Get everything needed to teach lesson 1 (simple), 2 (detailed) or 3 (every detail, optional):
    teaching instructions, the course text and free resources."""
    course = storage.load(_user(), course_id)
    _check_lesson_unlocked(course, lesson)

    return (
        f"{pedagogy.LESSON_STYLE[lesson]}\n\n"
        f"{pedagogy.LEVEL_ADAPTATION[course['student_level']]}\n\n"
        "At the end of the lesson, share the best of these free resources (pick the videos that fit the course "
        "and the student's level). For a specific topic of the course, call find_learning_resources.\n"
        f"{_resources_text(course['subject'], lesson)}\n\n"
        f"When the student says they have finished, call finish_lesson with lesson={lesson}.\n\n"
        f"=== COURSE TEXT ===\n{course['text']}"
    )


@study_tool
def finish_lesson(course_id: str, lesson: int) -> str:
    """Call this when the student says they have finished a lesson. Returns what to do next (usually a test)."""
    course = storage.load(_user(), course_id)
    _check_lesson_unlocked(course, lesson)

    if lesson == 3:
        return pedagogy.QUIZ_3_OFFER.format(n=quiz.QUIZ_SIZES["quiz_3"])
    kind = f"quiz_{lesson}"
    return pedagogy.QUIZ_INSTRUCTIONS.format(n=quiz.QUIZ_SIZES[kind], lesson=lesson, kind=kind)


@study_tool
def find_learning_resources(topic: str, lesson: int = 1) -> str:
    """Real YouTube videos plus free resource links (courses, textbooks) on a specific topic.
    lesson 1 = beginner-friendly, 2 = tutorials, 3 = advanced."""
    if lesson not in (1, 2, 3):
        raise ValueError("lesson must be 1, 2 or 3.")
    return _resources_text(topic, lesson)


# ---------- 4. Past exams ----------

@study_tool
def correct_exam(course_id: str, file_path: str = "", exam_text: str = "") -> str:
    """Correct one of the professor's past exams and generate 3 new exams. Only available after the student passes quiz_2.
    Send the exam with exam_text: the full text of the file the student attached (read it yourself).
    On a local install you can give file_path instead (.pdf, .docx, .txt or .md; scanned PDFs are read with OCR)."""
    course = storage.load(_user(), course_id)
    if not course["quiz_2_passed"]:
        raise ValueError("Exam practice unlocks after the student passes quiz_2.")
    exam_text, _ = _get_text(file_path, exam_text, "exam")
    return (
        f"{pedagogy.EXAM_INSTRUCTIONS}\n\n"
        f"=== PROFESSOR'S EXAM ===\n{exam_text}\n\n"
        f"=== COURSE TEXT (for reference) ===\n{course['text']}"
    )


@study_tool
def save_study_sheet(course_id: str, title: str, content: str) -> str:
    """Save a lesson summary, a corrected exam or a generated exam as a Markdown file the student can keep."""
    course = storage.load(_user(), course_id)
    if settings.HOSTED:
        # Online, a file saved on the server would be useless to the student: they need it on their side.
        return (
            "This Study Coach runs online, so it can't save files on the student's computer. "
            f"Give the student '{title}' as a document or Markdown file they can download, with this content."
        )
    folder = SHEETS_DIR / _slug(course["subject"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_slug(title)}.md"
    path.write_text(f"# {title}\n\n{content}", encoding="utf-8")
    return f"Saved to {path}"


@study_tool
def delete_my_course(course_id: str) -> str:
    """Delete a course and all its progress for good. Only when the student clearly asks for it."""
    storage.delete(_user(), course_id)
    return f"Course {course_id} and its progress were deleted."


# ---------- Progress ----------

@study_tool
def get_progress(course_id: str) -> str:
    """Show where the student is in the study plan and their quiz scores."""
    course = storage.load(_user(), course_id)
    scores = "\n".join(
        f"- {h['kind']}: {h['percent']}%" + _pass_label(h) for h in course["history"]
    ) or "- no quizzes yet"
    return f"{course['subject']}\nLevel: {course['student_level'] or 'unknown'}\nStatus: {_progress_line(course)}\nScores:\n{scores}"


# ---------- Prompt: lets the user start the whole flow in one click ----------

@mcp.prompt()
def study_coach() -> str:
    """Start a study session with the exam coach."""
    return (
        "You are a patient, encouraging exam coach. Follow this plan using the study-coach tools:\n"
        "1. Ask the student for their course (an attached file, or its path on a local install) and its subject, then call upload_course.\n"
        "2. Run the 5-question placement quiz (create_quiz kind='placement', then grade_quiz).\n"
        "3. Lesson 1 (start_lesson 1) -> when finished, test 1 (30 questions).\n"
        "4. If passed: lesson 2 -> test 2. If not passed: re-explain the weak points and retest.\n"
        "5. After test 2, ask the student: go to the exams now, or take lesson 3 first?\n"
        "   Lesson 3 has every detail, then an optional test 3 if the student wants it.\n"
        "6. Correct the professor's past exams and generate 3 new ones (correct_exam).\n"
        "Always follow the 'next step' the tools give you. Never reveal quiz answers before grading."
    )


# ---------- Helpers ----------

def _check_lesson_unlocked(course: dict, lesson: int) -> None:
    if lesson not in (1, 2, 3):
        raise ValueError("lesson must be 1, 2 or 3.")
    if not course["student_level"]:
        raise ValueError("Find the student's level first (placement quiz or set_student_level).")
    if lesson == 2 and not course["quiz_1_passed"]:
        raise ValueError("Lesson 2 unlocks after the student passes quiz_1.")
    if lesson == 3 and not course["quiz_2_passed"]:
        raise ValueError("Lesson 3 unlocks after the student passes quiz_2.")


def _pass_label(history_entry: dict) -> str:
    """The placement quiz only measures the level: it has no pass/fail."""
    if history_entry["kind"] == "placement":
        return ""
    return " (passed)" if history_entry["passed"] else " (not passed)"


def _resources_text(topic: str, lesson: int) -> str:
    """Real videos found on YouTube (if the search works) + search links on free learning sites."""
    found = videos.search_videos(topic, lesson)
    if found:
        video_lines = [f"- {v['title']} ({v['channel']}, {v['duration']}): {v['url']}" for v in found]
    else:
        video_lines = ["- (video search unavailable right now, use the YouTube link below)"]
    link_lines = [f"- {r['name']}: {r['url']}" for r in pedagogy.resource_links(topic, lesson)]
    return "Videos:\n" + "\n".join(video_lines) + "\n\nFree learning sites:\n" + "\n".join(link_lines)


def _progress_line(course: dict) -> str:
    if not course["student_level"]:
        return "placement quiz"
    if not course["quiz_1_passed"]:
        return "lesson 1 / test 1"
    if not course["quiz_2_passed"]:
        return "lesson 2 / test 2"
    return "lesson 3 (optional) / exam practice"


def _format_corrections(corrections: list[dict]) -> str:
    if not corrections:
        return "All answers correct!"
    lines = ["Corrections (explain each one kindly):"]
    for c in corrections:
        lines.append(
            f"- Q{c['number']}: {c['question']}\n  Student: {c['your_answer']} | Right: {c['right_answer']}"
            + (f"\n  Why: {c['explanation']}" if c["explanation"] else "")
        )
    return "\n".join(lines)


def _slug(text: str) -> str:
    """Safe file name: 'Examen corrigé 1' -> 'examen-corrige-1'."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()  # é -> e
    return re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:60] or "untitled"


if __name__ == "__main__":
    if settings.HOSTED:
        from mcp.server.transport_security import TransportSecuritySettings

        public_host = settings.PUBLIC_URL.split("://", 1)[-1]
        mcp.run(
            transport="streamable-http",
            host="0.0.0.0",
            port=settings.PORT,
            stateless_http=True,  # no session kept in memory: ready for more than one machine later
            transport_security=TransportSecuritySettings(allowed_hosts=[public_host, f"localhost:{settings.PORT}"]),
        )
    else:
        mcp.run()  # stdio, started by Claude Desktop / Claude Code
