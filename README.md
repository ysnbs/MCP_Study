# Study Coach – an MCP server for exam preparation

An [MCP](https://modelcontextprotocol.io) server that turns an AI assistant (Claude Desktop, or any MCP client) into a personal exam coach. You give it your course, and it takes you from "I don't know anything" to correcting your professor's past exams.

## How it works

```
Upload course ─► Placement quiz (5 questions) ─► Level: beginner / intermediate / advanced
                     │ (student skips it? → the coach asks their level)
                     ▼
   Lesson 1: simple words, no complicated details + real YouTube videos & free resources
                     ▼
   Test 1: 30 questions ── fail → re-explain weak points → retest
                     ▼ pass (≥ 70%)
   Lesson 2: more details, worked examples, common mistakes + more resources
                     ▼
   Test 2: 30 questions
                     ▼ pass
   Lesson 3 (optional): every detail + knowledge beyond the course
                     ▼
   Past exams: upload the professor's exams → full correction + 3 new exams with corrections
```

### Design choice
The server **doesn't call an AI model itself**. The connected AI writes the lessons and questions. The server handles:
- **Reading files**: PDF, Word (.docx), TXT and Markdown courses and exams. Scanned PDFs are read with OCR.
- **State**: progress is saved per course in `data/`, so a student can stop and come back later
- **Rules**: a lesson stays locked until the previous test is passed
- **Grading**: the AI stores the answer key with `create_quiz` and only sees it again at grading time. Grading itself is plain code, so it's reliable.
- **Teaching style**: separate instructions for each lesson, adapted to the student's level
- **Real videos**: searches YouTube for videos that match the lesson (title, channel, duration, link)
- **Free resources**: Khan Academy, Wikipedia, OpenStax, MIT OCW, Google Scholar

No API keys, no database and no system programs to install: everything comes from `pip`.

## Tools

| Tool | Purpose |
|---|---|
| `upload_course` | Load a course file and start a study plan |
| `create_quiz` / `grade_quiz` | Placement quiz (5 questions), test 1 and test 2 (30 questions each) |
| `set_student_level` | Used when the student doesn't take the placement quiz |
| `start_lesson` / `finish_lesson` | Teach lesson 1, 2 or 3, then move to the test |
| `find_learning_resources` | Real YouTube videos + free links on any topic |
| `correct_exam` | Correct a past exam and generate 3 new ones |
| `save_study_sheet` | Save summaries and exams as Markdown files |
| `get_progress` / `list_courses` | See where you are |

There is also a `study_coach` **prompt** that starts the whole session in one click.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
pytest                          # run all the tests
pytest -m "not network and not slow"   # quick run: no internet, no OCR
```

### Connect to Claude Desktop
Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config), using your own paths:

```json
{
  "mcpServers": {
    "study-coach": {
      "command": "C:\\path\\to\\MCP_Study\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\MCP_Study\\server.py"]
    }
  }
}
```

Restart Claude Desktop, pick the **study_coach** prompt (or just say *"help me study my course at C:\...\chapter3.pdf"*), and follow along.

### Connect to Claude Code
```bash
claude mcp add study-coach -- C:\path\to\MCP_Study\.venv\Scripts\python.exe C:\path\to\MCP_Study\server.py
```

## Project structure

```
server.py              # MCP tools and the study flow
study_coach/
  storage.py           # saves courses and progress as JSON
  files.py             # reads PDF / DOCX / TXT / MD files, OCR for scanned PDFs
  quiz.py              # quiz checks, grading, level detection
  pedagogy.py          # teaching instructions for each lesson + resource links
  videos.py            # real YouTube search (yt-dlp, no API key)
tests/
  test_flow.py         # grading and the full student journey
  test_files.py        # .docx, normal PDFs and real OCR on a scanned PDF (French accents)
  test_videos.py       # video search (mocked + one real search)
```

## How the two "hard" features work

**Real video search, no API key.** `videos.py` uses [yt-dlp](https://github.com/yt-dlp/yt-dlp) to read YouTube's search results page (it never downloads anything). It skips Shorts and live streams. If YouTube changes its site and the search breaks, the lesson still gets search links instead of crashing; `pip install -U yt-dlp` usually fixes it.

**Scanned PDFs (OCR).** `files.py` reads the text of each PDF page. A page with almost no text is probably a scan, so it is turned into an image with pypdfium2 and read by [RapidOCR](https://github.com/RapidAI/RapidOCR). The OCR models ship with the pip package, so there's no Tesseract to install, and it reads French accents (é, è, à, ç). OCR takes ~2 s per page, so it stops after 30 scanned pages.

**Keeping stdout clean.** An MCP server over stdio uses stdout for the protocol, so one stray `print` from a library breaks the connection. yt-dlp gets a silent logger and OCR output is sent to stderr; the tests check that stdout stays empty.

## Ideas for later
- Spaced-repetition flashcards built from wrong answers
