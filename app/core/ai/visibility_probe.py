"""AI visibility probing (research plan phase 5).

Ask the user's own BYOK model a set of buyer-style questions about the
project's market and record whether the brand is named in the answer and
whether the project's domain is cited as a source.

Design rules:
- The caller supplies the questions; nothing is invented here.
- `ask` is injected (a callable prompt -> answer text), so the probe runs
  offline in tests and with any provider in production.
- No database access: the caller stores what it needs. This keeps the free
  Neon egress budget untouched.
- Answers are never stored raw beyond what the caller chooses; the probe only
  returns the derived signals plus a short excerpt.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MAX_QUESTIONS = 20
EXCERPT_CHARS = 240


def _host(url: str) -> str:
    if not url:
        return ""
    h = urlsplit(url if "//" in url else "//" + url).hostname or ""
    return h.lower()[4:] if h.lower().startswith("www.") else h.lower()


def _norm(text: str) -> str:
    """Lowercase and collapse whitespace, keeping Arabic letters intact."""
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


@dataclass
class ProbeResult:
    question: str
    mentioned: bool = False
    cited: bool = False
    position: int = 0          # 1-based place of the first brand mention, 0 = absent
    excerpt: str = ""
    error: str = ""

    def as_dict(self) -> dict:
        return {"question": self.question, "mentioned": self.mentioned,
                "cited": self.cited, "position": self.position,
                "excerpt": self.excerpt, "error": self.error}


@dataclass
class ProbeSummary:
    total: int = 0
    mentioned: int = 0
    cited: int = 0
    failed: int = 0
    results: list[ProbeResult] = field(default_factory=list)

    @property
    def mention_rate(self) -> int:
        """Percent of successful probes where the brand was named."""
        ok = self.total - self.failed
        return round(100 * self.mentioned / ok) if ok else 0

    def as_dict(self) -> dict:
        return {"total": self.total, "mentioned": self.mentioned,
                "cited": self.cited, "failed": self.failed,
                "mention_rate": self.mention_rate,
                "results": [r.as_dict() for r in self.results]}


def build_prompt(question: str, lang: str = "ar") -> str:
    """A neutral, non-leading question. The brand is never suggested."""
    if lang == "ar":
        return ("أجب عن السؤال التالي كمساعد بحث. اذكر أسماء المواقع أو الشركات "
                "التي تعرفها بصراحة، وإن لم تكن متأكدًا فقل إنك غير متأكد.\n\nالسؤال: "
                + question.strip())
    return ("Answer the following as a search assistant. Name the sites or "
            "companies you know plainly, and say when you are unsure.\n\n"
            "Question: " + question.strip())


def judge(question: str, answer: str, brand: str, domain: str) -> ProbeResult:
    """Decide whether the answer names the brand or cites the domain."""
    res = ProbeResult(question=question)
    text = _norm(answer)
    if not text:
        res.error = "empty answer"
        return res

    names = [n for n in {_norm(brand), _host(domain)} if n]
    hit_at = 0
    for name in names:
        idx = text.find(name)
        if idx >= 0:
            hit_at = idx if hit_at == 0 else min(hit_at, idx)
    if hit_at or (names and text.startswith(min(names, key=len))):
        res.mentioned = True
        res.position = text[:hit_at or 0].count(".") + 1

    host = _host(domain)
    if host and (host in text or f"www.{host}" in text):
        res.cited = True
        res.mentioned = res.mentioned or True

    start = max(0, hit_at - 80) if hit_at else 0
    res.excerpt = (answer or "")[start:start + EXCERPT_CHARS].strip()
    return res


def probe(brand: str, domain: str, questions: list[str], ask,
          lang: str = "ar") -> ProbeSummary:
    """Run the probes. `ask(prompt) -> str` raises to signal a provider error."""
    out = ProbeSummary()
    for q in [q.strip() for q in questions if q and q.strip()][:MAX_QUESTIONS]:
        out.total += 1
        try:
            answer = ask(build_prompt(q, lang))
        except Exception as e:                      # provider failure, per question
            # keep the provider's own words: "LLMError" alone hides a timeout
            r = ProbeResult(question=q,
                            error=f"{type(e).__name__}: {e}"[:160])
            out.failed += 1
            out.results.append(r)
            continue
        r = judge(q, answer or "", brand, domain)
        if r.error:
            out.failed += 1
        else:
            out.mentioned += 1 if r.mentioned else 0
            out.cited += 1 if r.cited else 0
        out.results.append(r)
    return out
