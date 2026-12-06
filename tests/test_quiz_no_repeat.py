"""The quiz never shows the same question text twice in one session.

Live 2026-12-06: a 50-question session showed 20 different texts on a 1280
window (22 on a 390 one) and one text came up five times, because every
generated prompt named only the topic. These tests hold the bank and the draw
to one text per question and one question per text inside a session.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUIZ = ROOT / "app" / "web" / "static" / "quiz"
BANK = QUIZ / "bank.generated.json"


def _bank():
    return json.loads(BANK.read_text(encoding="utf-8"))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def test_every_question_carries_its_own_text():
    bank = _bank()
    for lang in ("ar", "en"):
        rows = [q for q in bank["questions"] if q["lang"] == lang]
        texts = [_norm(q["prompt"]) for q in rows]
        assert len(texts) == len(set(texts)), f"{lang}: two questions share a prompt"


def test_a_prompt_is_never_only_the_topic():
    bank = _bank()
    topics = {c[lang] for c in bank["categories"].values() for lang in ("ar", "en")}
    for q in bank["questions"]:
        assert _norm(q["prompt"]) not in {_norm(t) for t in topics}, q["id"]
        assert len(q["prompt"]) >= 12, q["id"]


def test_no_repeat_inside_a_session():
    bank = _bank()
    for lang in ("ar", "en"):
        rows = [q for q in bank["questions"] if q["lang"] == lang]
        by_fact = {}
        for q in rows:
            by_fact.setdefault(q["fact"], []).append(q)
        # one per fact, which is what the engine's first pass does
        drawn = [v[0] for v in by_fact.values()]
        texts = [_norm(q["prompt"]) for q in drawn]
        assert len(texts) == len(set(texts))


def test_the_engine_never_repeats_a_prompt(tmp_path):
    """Run the real engine in node: 50 draws, every one with 50 texts."""
    script = """
const E = require('%s/quiz-engine.js');
const bank = require('%s/bank.generated.json');
const out = {};
for (const lang of ['ar','en']) {
  const seen = new Set();
  for (let i = 0; i < 50; i++) {
    const s = E.buildSession(bank, lang, 50, E.mulberry32(7000 + i));
    const t = s.map(q => q.prompt.trim().toLowerCase());
    out[lang] = out[lang] || {sizes: [], distinct: [], maxRepeat: 0};
    out[lang].sizes.push(s.length);
    out[lang].distinct.push(new Set(t).size);
    const c = {}; t.forEach(x => c[x] = (c[x] || 0) + 1);
    out[lang].maxRepeat = Math.max(out[lang].maxRepeat, ...Object.values(c));
  }
}
console.log(JSON.stringify(out));
""" % (QUIZ, QUIZ)
    res = subprocess.run(["node", "-e", script],
                         capture_output=True, text=True, cwd=str(QUIZ))
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    for lang in ("ar", "en"):
        assert out[lang]["maxRepeat"] == 1, out[lang]
        for size, distinct in zip(out[lang]["sizes"], out[lang]["distinct"]):
            assert size == 50, f"{lang}: session of {size}"
            assert distinct == 50, f"{lang}: only {distinct} texts in a session"


def test_a_short_bank_says_its_real_size(tmp_path):
    """Fewer texts than 50: the session runs at what it has, never repeats."""
    script = """
const E = require('%s/quiz-engine.js');
const qs = [];
for (let i = 0; i < 12; i++) {
  qs.push({id: 'x' + i, fact: 'f' + i, lang: 'ar', cat: 'crawl', level: 'beginner',
           prompt: 'سؤال رقم ' + i + ' عن حاجة مختلفة خالص؟',
           options: ['أ', 'ب', 'ج'], answerIndex: 0, why: 'شرح'});
}
const s = E.buildSession({questions: qs, categories: {}}, 'ar', 50, E.mulberry32(3));
const texts = s.map(q => q.prompt);
console.log(JSON.stringify({len: s.length, distinct: new Set(texts).size}));
""" % QUIZ
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, cwd=str(QUIZ))
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["len"] == 12 and out["distinct"] == 12
