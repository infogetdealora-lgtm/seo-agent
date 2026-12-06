# OpenAEO → Zuhoor: AEO audit layer (plan, local only)

Source: https://github.com/wespreadjam/openaeo — MIT, no API keys, no paid tools.
Two parts: a skill (`skills/openaeo/SKILL.md`, 13 steps) and a knowledge base (`knowledge/`).
Three helper scripts: `site_check.py`, `score_answers.py`, `jam_handoff.py`.

What we take: the method (question set, scoring, accuracy check, competitor comparison) and the
scoring logic. What we leave: `jam_handoff.py` (their referral funnel) and the plugin packaging.
Their method is one manual pass; Zuhoor's job is to run it on a schedule, keep history and put
the numbers in the client report — which is exactly what OpenAEO says it does not do.

## 1. What already exists in Zuhoor (reuse, do not rebuild)

| Need | Already there |
|---|---|
| AI bot list + robots tokens | `app/core/ai_bots.py` (15 bots, UA patterns) |
| robots.txt per bot, RFC 9309 longest match | `app/core/geo/crawlers.py` |
| llms.txt generation and coverage | `app/core/geo/llms_txt.py` |
| Page fetch + title/canonical/word count | `app/core/crawler/fetch.py`, `app/core/crawler/extract.py` |
| AEO/GEO score with reasons | `app/core/geo/aeo_score.py` |
| Report category slot | `app/core/reports/categories.py` |
| Bot parity / llms coverage / canonical chains / nosnippet | Phase 2 items 2.1–2.4 (planned) |

So the *site* half of OpenAEO's audit is already ours. The missing half is the **answer** half:
what AI actually says when a buyer asks, and whether it recommends us.

## 2. What gets built new

| # | Module | What it does | Ported from |
|---|---|---|---|
| A | `app/core/aeo/prompts.py` | Builds 20–30 buyer questions in AR + EN, split by persona / "best X" / "alternatives to" / "X vs Y" / price / how-to. Branded questions excluded from the score, kept for the accuracy check. | SKILL Step 1 + `knowledge/method` prompt worksheet |
| B | `app/core/aeo/answers.py` | Sends each question to the model providers we already pay for, from a clean context (no site text), 3 samples for the top questions. Stores the raw answer verbatim with model + date. | SKILL Step 2 (we do not scrape ChatGPT/Perplexity; we ask the same models through our own providers) |
| C | `app/core/aeo/score.py` | Per answer: mentioned / cited / actually recommended (three different booleans), position in the answer, share of voice against the competitors the answers name, "nobody recommended" questions, and confusable brands (theirs `confusable_terms`). | `score_answers.py` |
| D | `app/core/aeo/accuracy.py` | Takes the claims AI makes about us (price, plans, features) and checks them against our live site; traces a wrong claim to the page it came from. | SKILL Step 4 |
| E | `app/db/models.py` + migration `0006_aeo` | `AeoQuestion`, `AeoAnswer`, `AeoScore`, `AeoClaim` — one row per question per run so reruns compare. Rollback drops the four tables. | new |
| F | `app/web/routes_aeo.py` + `templates/aeo.html` | The screen: score, the three rates, share of voice, the questions where we lose, and the fix list with evidence. | new |
| G | `app/core/aeo/fixes.py` | Ranked fix list; each fix points at its evidence (answer id + sentence, or a site check id). | SKILL Step 8 |

Not built: `jam_handoff.py`, plugin marketplace files, their HTML report.

## 3. Files this touches

- New: `app/core/aeo/{__init__,prompts,answers,score,accuracy,fixes}.py`,
  `app/web/routes_aeo.py`, `app/web/templates/aeo.html`,
  `migrations/versions/0006_aeo.py`,
  `tests/test_aeo_{prompts,score,accuracy,fixes}.py`.
- Edited: `app/db/models.py` (4 models), `app/config.py` (question count, samples, per-run answer cap, model budget), `app/web/templates/base.html` (nav entry), `app/locales/{ar,en}.json` (~40 strings), `app/core/reports/categories.py` (new category), `app/main.py` (router).

## 4. Numbers we measure before and after

Every number below gets a named source (answer id + model + date, or check id) and a test that
fails when a number appears without one.

| Metric | Definition | Before (baseline, measured once) | After |
|---|---|---|---|
| Mention rate | answers naming us ÷ answers that name any brand | measured at kickoff, expected 0 for a new brand | per run |
| Citation rate | answers linking one of our URLs ÷ total answers | 0 (we do not appear) | per run |
| Recommendation rate | answers that put us in the "use this" set ÷ total | 0 | per run |
| Average position | mean rank inside the answer when we appear | n/a until we appear | per run |
| Share of voice | our mentions ÷ (our mentions + competitors' mentions) | baseline vs the 3 competitors the answers already name | per run |
| Accuracy | claims about us that match the live site ÷ claims made | n/a (no claims yet) | per run |
| Site half | robots verdicts, llms.txt coverage %, canonical health, bot parity — already produced by Phase 2 | current live numbers from Phase 2 | after each deploy |

Baseline run is part of the work: one pass, saved, so the first "after" has something to compare
against. Reruns use the same question ids, so a moved number is a real move.

## 5. Order and dependencies

1. E (models + migration) → 2. A (questions) → 3. B (answers) → 4. C (score) → 5. F (screen) →
6. D (accuracy) → 7. G (fix list). Phase 2 items 2.1–2.4 land independently and feed the report.

Blocked on nothing external except the model budget: answers cost money per run. The cap
(`AEO_MAX_ANSWERS_PER_RUN`, default 30 questions × 1 sample, 3 samples for the top 5) keeps a run
inside the current AI budget; a run over the cap stops with a line in the log, same rule as item 89.

## 6. Risks

- **Noise.** One answer is not a measurement: 3 samples on the top questions, and the screen shows
  the spread, not a single number.
- **Different engines, different answers.** We measure the models we can call, and say which model
  produced each answer. We never present a ChatGPT answer as a Google AI Overview.
- **Their method assumes a brand people already ask about.** For a new brand the first honest
  baseline may be "0 mentions in 30 answers" — that is a result, not a failure.
- **Attribution.** MIT: keep the notice in a `NOTICE` line in the module docstring.

## 7. Acceptance

- A run produces 20–30 questions, answers, scores and a fix list, all in AR + EN.
- Every number on the screen carries its source, enforced by a test.
- A rerun after shipping compares against the previous run by question id.
- No deploy until the full suite is green and Dr. Ahmed approves the preview (standing rule).
