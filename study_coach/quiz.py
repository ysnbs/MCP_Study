"""Quiz checking and grading. Pure functions, so they are easy to test."""

LETTERS = "ABCD"
PASS_MARK = 0.7  # 70% to pass a test

QUIZ_SIZES = {"placement": 5, "quiz_1": 30, "quiz_2": 30, "quiz_3": 30}  # quiz_3 is optional


def validate_questions(kind: str, questions: list[dict]) -> None:
    if kind not in QUIZ_SIZES:
        raise ValueError(f"kind must be one of {list(QUIZ_SIZES)}")
    expected = QUIZ_SIZES[kind]
    if len(questions) != expected:
        raise ValueError(f"A '{kind}' quiz needs exactly {expected} questions, got {len(questions)}.")
    for i, q in enumerate(questions, start=1):
        if not q.get("question"):
            raise ValueError(f"Question {i} has no text.")
        if len(q.get("options", [])) != 4:
            raise ValueError(f"Question {i} must have exactly 4 options.")
        answer = str(q.get("answer", "")).strip().upper()
        if len(answer) != 1 or answer not in LETTERS:
            raise ValueError(f"Question {i}: answer must be exactly one letter: A, B, C or D.")
        q["answer"] = answer  # store it clean, e.g. " b" -> "B"


def format_for_student(questions: list[dict]) -> str:
    """The quiz as the student sees it: no answers."""
    lines = []
    for i, q in enumerate(questions, start=1):
        lines.append(f"**{i}. {q['question']}**")
        for letter, option in zip(LETTERS, q["options"]):
            lines.append(f"   {letter}) {option}")
        lines.append("")
    return "\n".join(lines)


def grade(questions: list[dict], answers: list[str]) -> dict:
    """Compares answers to the key. An empty answer or '?' counts as skipped."""
    if len(answers) != len(questions):
        raise ValueError(f"Expected {len(questions)} answers, got {len(answers)}. Use '?' for a skipped question.")

    correct, skipped, corrections = 0, 0, []
    for i, (q, given) in enumerate(zip(questions, answers), start=1):
        given = (given or "").strip().upper()[:1]
        right = q["answer"].upper()
        if given in ("", "?"):
            skipped += 1
            status = "skipped"
        elif given == right:
            correct += 1
            status = "correct"
        else:
            status = "wrong"
        if status != "correct":
            corrections.append({
                "number": i,
                "question": q["question"],
                "your_answer": given or "-",
                "right_answer": f"{right}) {q['options'][LETTERS.index(right)]}",
                "explanation": q.get("explanation", ""),
            })

    total = len(questions)
    return {
        "correct": correct,
        "skipped": skipped,
        "total": total,
        "percent": round(100 * correct / total),
        "passed": correct / total >= PASS_MARK,
        "corrections": corrections,
    }


def level_from_placement(result: dict) -> str | None:
    """Turns the 5-question placement result into a level.
    Returns None if the student skipped most questions: then we ask them directly."""
    if result["skipped"] >= 3:
        return None
    if result["correct"] <= 2:
        return "beginner"
    if result["correct"] <= 4:
        return "intermediate"
    return "advanced"
