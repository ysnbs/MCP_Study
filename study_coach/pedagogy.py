"""Teaching instructions for each stage, plus links to free learning resources."""

from urllib.parse import quote_plus

LESSON_STYLE = {
    1: (
        "LESSON 1 - THE BIG PICTURE.\n"
        "- Explain the course in simple, everyday words. Define every technical term the first time it appears.\n"
        "- Leave out complicated details, edge cases and long proofs.\n"
        "- Split it into short sections. Each one has: the idea in one sentence, a concrete example or analogy, "
        "and a 2-3 line summary.\n"
        "- After each section, ask one quick question to check the student understood.\n"
        "- End with a 'key points to remember' list."
    ),
    2: (
        "LESSON 2 - GOING DEEPER.\n"
        "- The student already knows the basics (they passed test 1). Now add the details skipped in lesson 1: "
        "definitions, formulas, methods, and the reasons behind them.\n"
        "- Show worked examples step by step, like an exam answer.\n"
        "- Point out the classic mistakes students make on this topic.\n"
        "- End with a structured summary sheet the student could revise from."
    ),
    3: (
        "LESSON 3 - EVERY DETAIL (optional).\n"
        "- Cover everything in the course, including small details, special cases and proofs.\n"
        "- You MAY add useful knowledge that is not in the course (related theorems, history, real-world uses, "
        "links to other subjects). Always mark it clearly as '[Beyond the course]'.\n"
        "- Include harder exam-style exercises with full solutions."
    ),
}

LEVEL_ADAPTATION = {
    "beginner": "The student is a BEGINNER: go slowly, use many examples, and never assume prior knowledge.",
    "intermediate": "The student is INTERMEDIATE: a normal pace is fine. Briefly recap the basics, then focus on understanding.",
    "advanced": "The student is ADVANCED: keep a faster pace and spend more time on tricky points than on the basics.",
}

QUIZ_INSTRUCTIONS = (
    "Write exactly {n} multiple-choice questions based ONLY on what was taught in lesson {lesson}. "
    "Each one has 4 options and a single right answer. Mix easy, medium and hard questions, and cover the "
    "whole course, not just the beginning. Give each question a short 'explanation' of the right answer. "
    "Then call create_quiz with kind='{kind}'. Do NOT show the answers to the student."
)

QUIZ_3_OFFER = (
    "Lesson 3 finished. Test 3 is OPTIONAL: ask the student if they want to take it.\n"
    "- If YES: write exactly {n} multiple-choice questions based ONLY on the uploaded course text "
    "(not on the '[Beyond the course]' parts). Focus on the course's demonstrations (proofs, derivations, "
    "worked steps: e.g. 'what justifies this step?', 'what comes next?', 'which hypothesis is used here?') "
    "and on its precise details (exact definitions, conditions, special cases, formulas, numbers). "
    "Each question has 4 options and a single right answer, plus a short 'explanation'. "
    "Then call create_quiz with kind='quiz_3'. Do NOT show the answers to the student.\n"
    "- If NO: go straight to exam practice. Ask for the professor's past exams and call correct_exam."
)

EXAM_INSTRUCTIONS = (
    "This is a real exam from the student's professor.\n"
    "1. CORRECT IT: solve every question step by step, with the method and the final answer, "
    "the way a good student would write it on exam day. Mention how the professor probably grades each part.\n"
    "2. ANALYSE IT: list the topics, question types and difficulty level the professor likes to use.\n"
    "3. GENERATE 3 NEW EXAMS in the same style, length and difficulty, each followed by its full correction.\n"
    "Offer to save each exam with save_study_sheet so the student keeps a copy."
)


def resource_links(topic: str, lesson: int) -> list[dict]:
    """Free resources: search links that open on the right results. No API key needed."""
    flavour = {1: "explained simply", 2: "tutorial with examples", 3: "full lecture advanced"}[lesson]
    q = quote_plus(f"{topic} {flavour}")
    plain = quote_plus(topic)
    links = [
        {"name": "YouTube videos", "url": f"https://www.youtube.com/results?search_query={q}"},
        {"name": "Khan Academy", "url": f"https://www.khanacademy.org/search?page_search_query={plain}"},
        {"name": "Wikipedia", "url": f"https://en.wikipedia.org/w/index.php?search={plain}"},
    ]
    if lesson >= 2:
        links += [
            {"name": "OpenStax free textbooks", "url": f"https://openstax.org/search?q={plain}"},
            {"name": "MIT OpenCourseWare", "url": f"https://ocw.mit.edu/search/?q={plain}"},
        ]
    if lesson == 3:
        links.append({"name": "Google Scholar (papers)", "url": f"https://scholar.google.com/scholar?q={plain}"})
    return links
