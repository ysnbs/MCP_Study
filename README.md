# Study Coach: an MCP server for exam preparation

**Study Coach** is an [MCP](https://modelcontextprotocol.io) server that turns an AI assistant (Claude Desktop, Claude Code or any MCP client) into a personal exam coach. You give it a course, and it takes you all the way from "I don't know anything" to correcting your professor's past exams.

It runs two ways:
- **Online:** students add one URL to Claude as a connector and log in with GitHub. There's nothing to install, and every student gets their own private progress.
- **Locally:** Claude Desktop or Claude Code starts it on your own computer.

I built it as a learning project, to understand how MCP servers work by making one that is actually useful, then hosting it for other people.

---

## What it does

```
Upload course ─► Placement quiz (5 questions) ─► Level: beginner / intermediate / advanced
                     │ (student skips it? → the coach asks their level)
                     ▼
   Lesson 1: simple words + real YouTube videos & free resources
                     ▼
   Test 1: 30 questions ── fail → re-explain weak points → retest
                     ▼ pass (≥ 70%)
   Lesson 2: more details, worked examples, common mistakes + more resources
                     ▼
   Test 2: 30 questions
                     ▼ pass
   The coach asks: "Exams now, or lesson 3 first?"
          │ lesson 3 first                          │ exams now
          ▼                                         │
   Lesson 3: every detail + knowledge beyond the course
          ▼                                         │
   Test 3 (optional, the student chooses):          │
   30 questions on the course's demonstrations      │
   and details                                      │
          ▼                                         ▼
   Past exams: upload the professor's exams → full correction + 3 new exams with corrections
```

- **Reads your files:** PDF, Word (.docx), TXT and Markdown. Scanned PDFs are read with OCR, French accents included. Online, Claude reads the attached file itself and sends the text.
- **Finds real videos:** each lesson comes with YouTube videos that match the topic (title, channel, duration, link), plus free resources like Khan Academy, Wikipedia, OpenStax and MIT OCW.
- **Grades fairly:** the score is computed by plain Python, not by the AI.
- **Enforces the order:** lesson 2 stays locked until test 1 is passed, and so on.
- **Remembers progress:** you can stop and come back later; progress is saved for each course.
- **Exam practice:** corrects a past exam and writes 3 new exams in the same style, with corrections.

---

## Architecture

The key design choice: **the server never calls an AI model itself.** The AI app the student is already talking to writes the lessons and the questions. The server handles everything an AI is bad at, or should not be trusted with: files, memory, rules and grading.

```
┌──────────────┐   chat   ┌─────────────────────────┐   MCP (stdio, JSON-RPC)   ┌──────────────────┐
│   Student    │ ◄──────► │  AI app (Claude Desktop) │ ◄───────────────────────► │    server.py     │
└──────────────┘          │  writes lessons,         │   12 tools + 1 prompt     │  tools & rules   │
                          │  questions, corrections  │                           └────────┬─────────┘
                          └─────────────────────────┘                                    │
                       ┌──────────────┬───────────────┬──────────────┬───────────────────┤
                       ▼              ▼               ▼              ▼                   ▼
                   files.py       quiz.py       pedagogy.py      videos.py          storage.py
                 PDF/DOCX/OCR   check & grade   teaching style   YouTube search    JSON in data/
```

| Who | Is responsible for |
|---|---|
| **The AI** | Explaining, writing the quiz questions, correcting exams, talking to the student |
| **The server** | Reading files, saving progress, locking steps, grading, finding videos, giving the AI its teaching instructions |

**Why split it this way?**
- **No API key or cost:** the server uses the AI the student already has.
- **Reliable grading:** the AI stores the answer key with `create_quiz` when it writes the questions, and only sees it again at grading time. Grading is plain code, so the AI can't be "nice" and change a score.
- **Rules the AI can't skip:** if the AI tries to open lesson 2 too early, the server refuses with a clear message ("Lesson 2 unlocks after you pass test 1"), and the AI passes that on to the student.

### Two ways to run it

The same `server.py` runs in both modes. The `STUDY_COACH_HOSTED=1` setting switches to online mode.

| | Local | Online (hosted) |
|---|---|---|
| Started by | Claude Desktop / Claude Code, on your computer | Fly.io, always reachable at one URL |
| Talks over | stdio | HTTP (MCP "streamable HTTP") |
| Who is the user | you | the GitHub account you log in with |
| Course files | read from a path on your disk (OCR for scans) | Claude reads the attachment and sends the text |
| Progress saved in | `data/*.json` | `/data/users/<github-id>/*.json` on a Fly volume |

```
                     1. add connector URL                 ┌───────────── Fly.io machine ──────────────┐
┌─────────┐   chat   ┌───────────┐   HTTPS + bearer token │ server.py (MCP over HTTP)                 │
│ Student │ ◄──────► │ claude.ai │ ◄────────────────────► │   ├─ github_auth.py: OAuth server         │
└────┬────┘          └───────────┘                        │   │    (consent page, codes, tokens)     │
     │ 2. "Allow" + log in with GitHub                    │   ├─ same tools & rules as locally        │
     └──────────────► github.com ───── who you are ─────► │   └─ /data volume: auth.sqlite3, users/   │
                                                          └───────────────────────────────────────────┘
```

**How the login works.** Our server is the OAuth "authorization server" that Claude talks to. The MCP SDK provides the OAuth endpoints, the PKCE checks and the token check on every request. `github_auth.py` adds the rest:
1. Claude registers itself and opens `/authorize`.
2. The student sees a consent page ("Claude wants to use Study Coach… you'll be sent back to claude.ai") and clicks **Allow**.
3. GitHub checks who they are, and the server issues its own short-lived access tokens with the student's GitHub id inside.

Every tool then reads that id, so a student can only ever see their own courses.

### Tools

| Tool | Purpose |
|---|---|
| `upload_course` | Start a study plan from the course text (or a file path when local) |
| `create_quiz` / `grade_quiz` | Placement quiz (5 questions), test 1, test 2 and optional test 3 (30 questions each) |
| `set_student_level` | Used when the student doesn't take the placement quiz |
| `start_lesson` / `finish_lesson` | Teach lesson 1, 2 or 3, then move to the test |
| `find_learning_resources` | Real YouTube videos and free links on any topic |
| `correct_exam` | Correct a past exam and generate 3 new ones |
| `save_study_sheet` | Save summaries and exams as Markdown files |
| `get_progress` / `list_courses` | See where you are |
| `delete_my_course` | Delete a course and its progress for good |

There is also a `study_coach` **prompt** that starts the whole session in one click.

### Project structure

```
MCP_Study/
├── server.py              # The MCP server: the 12 tools, the prompt, the study flow rules, local/online start
├── study_coach/           # The logic, kept out of server.py so it is easy to test
│   ├── settings.py        # All configuration, read from environment variables (local vs hosted)
│   ├── github_auth.py     # Online login: OAuth server with a consent page, delegating to GitHub
│   ├── storage.py         # Saves each course and its progress as JSON, one folder per user online
│   ├── files.py           # Reads PDF / DOCX / TXT / MD files, with OCR for scanned PDFs
│   ├── quiz.py            # Checks quiz questions, grades answers, finds the level from the placement quiz
│   ├── pedagogy.py        # Teaching instructions for each lesson and level + free resource links
│   └── videos.py          # Real YouTube search with yt-dlp (no API key)
├── tests/
│   ├── test_flow.py       # Grading, step locking and a full student journey
│   ├── test_files.py      # .docx, text encodings, normal PDFs and real OCR on a scanned PDF
│   ├── test_videos.py     # Video search (mocked + one real search)
│   ├── test_hosted.py     # Online mode: users can't see each other, text instead of file paths
│   └── test_github_auth.py # Login: consent, forged links refused, single-use codes, token rotation
├── requirements.txt       # Dependencies for local use, all installed with pip
├── requirements-hosted.txt # Smaller set for the online server (no OCR)
├── Dockerfile             # The online server's image
├── fly.toml               # Fly.io settings: 512 MB machine, /data volume, sleeps when idle
├── pytest.ini             # Test settings and the "network" / "slow" markers
├── data/                  # Created at runtime: student progress (not committed)
└── study_sheets/          # Created at runtime: saved summaries and exams (not committed)
```

---

## Tech stack

| Tool | Used for |
|---|---|
| **Python 3.13** | The whole project |
| **[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 2.x** (`MCPServer`) | Defining tools and prompts, talking to the AI app over stdio |
| **Pydantic** | Describing the shape of a quiz question, so the AI sends valid data |
| **pypdf** | Reading text from normal PDFs |
| **python-docx** | Reading Word files (paragraphs and tables) |
| **RapidOCR** + **onnxruntime** + **pypdfium2** | OCR for scanned PDFs: turn each page into an image, then read the text. The models ship with pip, so there's nothing else to install. |
| **yt-dlp** | Searching YouTube without an API key (it never downloads videos) |
| **OAuth 2.1** (SDK's auth server + GitHub login) | Online login: dynamic client registration, PKCE, short-lived tokens, a consent page |
| **SQLite** (Python standard library) | Online logins: registered apps, codes and tokens, stored as SHA-256 hashes |
| **Docker** + **Fly.io** | Packaging and hosting the online server (sleeps when idle, wakes in about a second) |
| **pytest** | 70 tests, including a full student journey, real OCR, a real YouTube search and the whole login flow |

Locally there's no database, no API key and no system program to install: `pip install` is enough.

---

## How to use it

### Online

1. In Claude, open **Settings → Connectors → Add custom connector**. Paste the server URL: **`https://study-coach-mcp-7k3q.fly.dev/mcp`** (the live server), or your own if you deploy one.
2. Click **Connect**, click **Allow** on the Study Coach page, and log in with GitHub.
3. In a chat, attach your course (PDF, Word, even photos of pages) and say *"Help me study this course"*.

**Privacy:** the online server stores the following on its disk:
- your course text and your quiz progress, linked to your GitHub id
- your login tokens, stored only as hashes

It never asks for access to your repositories, only your public profile. Ask Claude to *"delete my course"* (the `delete_my_course` tool) to remove a course for good.

### Locally

#### 1. Install

```bash
git clone https://github.com/ysnbs/MCP_Study.git
cd MCP_Study
python -m venv .venv
.venv\Scripts\activate          # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

#### 2. Run the tests

```bash
pytest                                  # all 70 tests
pytest -m "not network and not slow"    # quick run: no internet, no OCR
```

#### 3. Connect it to an AI app

**Claude Desktop:** add this to `claude_desktop_config.json` (Settings → Developer → Edit Config), with your own paths:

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

**Claude Code:**

```bash
claude mcp add study-coach -- C:\path\to\MCP_Study\.venv\Scripts\python.exe C:\path\to\MCP_Study\server.py
```

#### 4. Study

Restart the app, pick the **study_coach** prompt, or simply say:

> *Help me study my course at C:\Courses\chapter3.pdf*

A typical session:

1. The AI calls `upload_course`, and the server reads the file and creates a study plan.
2. The AI writes 5 placement questions and calls `create_quiz`. You answer, and `grade_quiz` sets your level.
3. `start_lesson(1)` gives the AI the teaching style for your level and real videos to include. The AI teaches you.
4. When you say you're done, `finish_lesson(1)` opens test 1 (30 questions). Score at least 70% to unlock lesson 2.
5. Same for lesson 2 and test 2. Once you pass test 2, the AI asks you to choose: **go to the exams now, or take lesson 3 first**.
6. After lesson 3, the AI asks if you want **test 3**. It only uses the uploaded course: its demonstrations (proofs, derivations, why each step works) and its precise details. You can say no, and failing it blocks nothing. You can retake it or go straight to exams.
7. Give it a past exam: `correct_exam` reads it, and the AI corrects it and writes 3 new exams. `save_study_sheet` saves them as Markdown files in `study_sheets/`.

---

## Deploy your own online server (Fly.io)

What you need:
- a Fly.io account and the `fly` command (`fly auth login`)
- a GitHub account

Fly's free plan includes $5 of usage a month once a card is added. This server needs about $0.15 a month for the disk, plus about $0.004 for each hour it's awake. It sleeps when nobody uses it.

1. **Pick a name** and put it in `fly.toml` (`app = "..."`). Then create the app and its disk:
   ```bash
   fly apps create <app-name>
   fly volumes create study_data --size 1 --region fra
   ```
2. **Create a GitHub OAuth App** (GitHub → Settings → Developer settings → OAuth Apps → New):
   - Homepage URL: `https://<app-name>.fly.dev`
   - Authorization callback URL: `https://<app-name>.fly.dev/github/callback`
   - Copy the Client ID and generate a Client secret.
3. **Give the server its settings** (they are stored encrypted by Fly, never in the code):
   ```bash
   fly secrets set PUBLIC_URL=https://<app-name>.fly.dev GITHUB_CLIENT_ID=<id> GITHUB_CLIENT_SECRET=<secret>
   ```
4. **Deploy and check:**
   ```bash
   fly deploy
   curl https://<app-name>.fly.dev/health      # -> ok
   ```
5. Add `https://<app-name>.fly.dev/mcp` as a custom connector in Claude (see [Online](#online)).

**Scaling:**
- A bigger machine is one command: `fly scale memory 1024`.
- Several machines would first need the data moved from the single disk to a shared database. The server already runs in "stateless HTTP" mode to make that easy later.

---

## What I learned

**MCP itself**
- How an MCP server exposes **tools** (functions the AI can call) and **prompts** (ready-made instructions), and how the AI decides which tool to call from its name, docstring and parameter types.
- How the **stdio transport** works: the AI app starts the server as a child process and talks JSON-RPC over stdin/stdout. That means **nothing else may print to stdout**. One stray `print` from a library breaks the connection, so yt-dlp gets a silent logger and OCR output is sent to stderr.
- **Error handling:** in the 2.x SDK, an ordinary Python exception reaches the AI only as a generic error, and its message is hidden. To let the AI explain *why* a step was refused, I wrapped every tool in a small `study_tool` decorator that turns my `ValueError`s into `ToolError`s, whose message the AI does see.
- Reading the SDK's source when the docs were behind: version 2.x renamed `FastMCP` to `MCPServer`.

**Putting it online**
- Going from stdio to HTTP. A local server has one trusted user; an online one must know *who* is calling on every request and keep each student's data apart.
- How OAuth works for MCP: dynamic client registration, PKCE, and the protected-resource metadata that lets Claude find the login page by itself.
- **A real security bug, caught in code review:** the first version sent students straight to GitHub. Because anyone can register a client, an attacker could have sent a student a login link that silently handed the attacker the student's token. The fix is a consent page plus a browser cookie that the GitHub callback checks. There's a test for the attack.
- Small details that matter online:
  - Tokens are stored only as hashes.
  - Codes really are single-use, even if two requests arrive at once.
  - Course ids are checked so that `../` can't reach another student's folder.
  - The server refuses to start if a setting is missing.
- Packaging with Docker (a 285 MB image using about 80 MB of memory) and hosting on Fly.io with a volume and auto-sleep.

**Designing with an AI in the loop**
- Deciding what the AI should do (language, explanations) and what code should do (state, rules, grading). Code is the "referee" the AI can't argue with.
- Writing teaching instructions (`pedagogy.py`) that change how the AI explains depending on the lesson and the student's level.

**Python skills**
- Reading documents in different formats, detecting scanned PDF pages and running OCR on them.
- Text encodings: Windows files can be UTF-16 or cp1252, not only UTF-8.
- Turning accented titles into safe file names (`Examen corrigé 1` → `examen-corrige-1.md`) with `unicodedata`.
- Graceful fallbacks: if YouTube search breaks, the lesson still gets search links instead of crashing.

**Testing**
- Using pytest fixtures and `monkeypatch` to isolate data folders and mock the network.
- Separating slow and network tests with markers, so the quick test run stays fast.
- Testing end to end: driving the real server over stdio from an MCP client, as an AI app would, and online over HTTP. The online test covers the real consent page, two logged-in students and the Docker container.
- Bugs the tests and the code review caught: an answer key like `"AB"` was accepted because `"AB" in "ABCD"` is a substring check, quizzes could be created before the level was known, and accented letters vanished from file names.

---

## Limits and ideas for later

- Video search mixes English keywords with the course subject, so it sometimes returns a video in another language.
- OCR takes about 2 seconds per page, so it stops after 30 scanned pages.
- Online, everything runs on one machine with one disk, which is fine for a class but not for thousands of students. The next step would be Postgres.
- YouTube may block searches from cloud servers. Lessons then fall back to search links.
- Ideas: spaced-repetition flashcards built from wrong answers, video language filtering, a small web dashboard of progress.
