"""Collect AI answers for the AEO question set.

Method ported from OpenAEO (https://github.com/wespreadjam/openaeo), MIT licence,
Copyright (c) 2026 Jam / wespreadjam contributors.

Two differences from their skill, both on purpose:
- they ask from a clean folder and hand you a paste pack for each engine; we
  call the model providers Zuhoor already pays for, so a run can repeat;
- every answer is stored verbatim with the model that produced it. We never
  present a ChatGPT answer as a Google AI Overview, and the screen says which
  model each number came from.

`collect()` takes the asker as an argument, so the whole loop is testable with
no network and no key.
"""
from __future__ import annotations

DEFAULT_SAMPLES = 1
TOP_SAMPLES = 3
TOP_QUESTIONS = 5


def clean_system_prompt(locale: str) -> str:
    """The system prompt a clean-folder answer needs.

    It must not describe our product: an answer that repeats our own words
    measures our prompt, not what the engine knows.
    """
    if locale == "ar":
        return ("أجب عن سؤال المستخدم كما تجيب على أي سؤال شراء. اذكر أسماء "
                "المنتجات التي تعرفها بالاسم، ولا تفترض منتجًا بعينه.")
    return ("Answer the user's question the way you would answer any buying "
            "question. Name the products you know by name. Do not assume a "
            "particular product.")


def collect(questions: list[dict], ask, samples: int = DEFAULT_SAMPLES,
            top_samples: int = TOP_SAMPLES, top_n: int = TOP_QUESTIONS,
            max_answers: int = 30) -> dict:
    """Ask every question and return the answers plus what the run cost.

    `ask(question_text, system, sample_index) -> str` is the only I/O. The
    first `top_n` questions get `top_samples` samples so the screen can show
    the spread instead of one answer pretending to be the truth.

    Stops at `max_answers` and says so in the returned `stopped` field, the
    same rule the audit follows when it hits its ceiling: stop in order, keep
    what you measured, and say why.
    """
    answers: list[dict] = []
    stopped = ""
    for i, q in enumerate(questions):
        n = top_samples if i < top_n else samples
        for s in range(max(1, n)):
            if len(answers) >= max_answers:
                stopped = f"max_answers={max_answers} reached at question {i + 1}/{len(questions)}"
                break
            text = ask(q["text"], clean_system_prompt(q.get("locale", "ar")), s)
            answers.append({
                "question_id": q["id"],
                "question": q["text"],
                "kind": q["kind"],
                "branded": bool(q.get("branded")),
                "sample": s,
                "text": (text or "").strip(),
                "empty": not (text or "").strip(),
            })
        if stopped:
            break
    return {
        "answers": answers,
        "questions": len(questions),
        "answered": len(answers),
        "empty": sum(1 for a in answers if a["empty"]),
        "stopped": stopped,
    }
