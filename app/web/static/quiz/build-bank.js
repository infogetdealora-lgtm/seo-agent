/* Build the generated question bank from the knowledge base.
   Pipeline: facts -> template variants -> normalise -> fingerprint -> dedupe -> quality filter -> ndjson + index + stats
   Run: node build-bank.js
*/
const fs = require('fs');
const path = require('path');

const DIR = __dirname;
const seed = JSON.parse(fs.readFileSync(path.join(DIR, 'bank.json'), 'utf8'));

/* ---------- 1. knowledge base: one fact per seed question ---------- */
/* A fact = one true statement plus the false statements that belong with it.
   The seed question's own options give the distractors; the other options in the
   same question are exactly the ones a learner would confuse it with. */
function buildFacts() {
  const facts = [];
  seed.questions.forEach(q => {
    ['ar', 'en'].forEach(lang => {
      const correct = q[lang].o[q[lang].a];
      const wrongs = q[lang].o.filter((_, i) => i !== q[lang].a);
      if (wrongs.length < 2) return;
      facts.push({
        id: q.id + ':' + lang,
        qid: q.id,
        lang,
        cat: q.cat,
        level: q.level || 'beginner',
        statement: correct,
        wrongs,
        why: q[lang].why,
        question: q[lang].q,
        topic: seed.categories[q.cat][lang]
      });
    });
  });
  return facts;
}

/* ---------- 2. templates ---------- */
/* The prompt is the seed question itself, not the topic. A topic-only prompt
   ("which statement about crawl and indexing is correct?") made 128 questions
   share 24 texts, so one 50-question session showed the same text up to six
   times (live, 2026-12-06). Each template anchors on the seed's own question,
   so every question in the bank carries its own text. */
const TPL = {
  ar: [
    { id: 'pick', text: q => q, negative: false },
    { id: 'not',  text: q => `${q} — أي إجابة من هذه غير صحيحة؟`, negative: true }
  ],
  en: [
    { id: 'pick', text: q => q, negative: false },
    { id: 'not',  text: q => `${q} — which of these answers is not correct?`, negative: true }
  ]
};

/* ---------- 3. normalise + fingerprint ---------- */
function norm(s) {
  return String(s)
    .toLowerCase()
    .replace(/[\u064B-\u065F\u0670]/g, '')      // Arabic diacritics
    .replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه')
    .replace(/[^\p{L}\p{N}\s]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}
function fp(obj) {
  // question + its option set, order independent: two questions that ask the same
  // thing with the same choices are the same question
  const opts = obj.options.map(norm).sort().join('|');
  const crypto = require('crypto');
  return crypto.createHash('sha1').update(norm(obj.prompt) + '#' + opts).digest('hex').slice(0, 16);
}

/* ---------- 4. quality filter ---------- */
function qualityOk(item) {
  if (!item.prompt || item.prompt.length < 12) return false;
  if (item.options.length < 3 || item.options.length > 4) return false;
  if (new Set(item.options.map(norm)).size !== item.options.length) return false;   // duplicate options
  if (item.answerIndex < 0 || item.answerIndex >= item.options.length) return false;
  const answer = item.options[item.answerIndex];
  if (!answer || answer.length < 4) return false;
  // the correct answer must not be the longest option every time (a giveaway)
  const longest = item.options.reduce((a, b) => (b.length > a.length ? b : a));
  const strictlyLongest = answer === longest && item.options.filter(o => o.length === longest.length).length === 1;
  if (strictlyLongest) item.longestIsAnswer = true;
  // a giveaway: the right answer stands out by length alone
  if (strictlyLongest) {
    const next = item.options.filter(o => o !== answer).reduce((a, b) => (b.length > a.length ? b : a), '');
    if (answer.length - next.length > 20) { item.lengthGiveaway = true; return false; }
  }
  return true;
}

/* ---------- 5. build ---------- */
const facts = buildFacts();
const out = [];
const seen = new Map();
let generated = 0, droppedFingerprint = 0, droppedQuality = 0;
const perTemplate = {};

facts.forEach(f => {
  TPL[f.lang].forEach(tpl => {
    generated++;
    const prompt = tpl.text(f.question);
    let options, answerIndex;
    if (tpl.negative) {
      // "which is not correct": the answer is a false statement, the true one is a distractor
      options = [f.wrongs[0], f.statement].concat(f.wrongs.slice(1));
      answerIndex = 0;
    } else {
      options = [f.statement].concat(f.wrongs);
      answerIndex = 0;
    }
    const item = {
      id: f.qid + '-' + f.lang + '-' + tpl.id,
      fact: f.id,
      lang: f.lang,
      cat: f.cat,
      level: f.level,
      template: tpl.id,
      prompt,
      options,
      answerIndex,
      why: f.why
    };
    if (!qualityOk(item)) { droppedQuality++; return; }
    const h = fp(item);
    if (seen.has(h)) { droppedFingerprint++; return; }
    seen.set(h, item.id);
    perTemplate[tpl.id] = (perTemplate[tpl.id] || 0) + 1;
    out.push(item);
  });
});

/* ---------- 6. write ---------- */
const coreSeen = new Set();
out.forEach(o => coreSeen.add(o.fact + '|' + o.lang));
const coreUnique = coreSeen.size;

fs.writeFileSync(path.join(DIR, 'bank.generated.json'), JSON.stringify({ categories: seed.categories, questions: out }, null, 0));
fs.writeFileSync(path.join(DIR, 'bank.generated.ndjson'), out.map(o => JSON.stringify(o)).join('\n') + '\n');
fs.writeFileSync(path.join(DIR, 'bank.index.json'), JSON.stringify({
  builtAt: new Date().toISOString(),
  count: out.length,
  fingerprints: Object.fromEntries(seen)
}, null, 0));

const byLang = out.reduce((a, o) => (a[o.lang] = (a[o.lang] || 0) + 1, a), {});
const byCat = out.reduce((a, o) => (a[o.cat] = (a[o.cat] || 0) + 1, a), {});
const longestIsAnswer = out.filter(o => o.longestIsAnswer).length;

const stats = {
  seedQuestions: seed.questions.length,
  facts: facts.length,
  variantsAttempted: generated,
  droppedByQuality: droppedQuality,
  droppedByFingerprint: droppedFingerprint,
  uniqueQuestions: out.length,
  uniqueCoreQuestions: coreUnique,
  droppedByLengthGiveaway: out.filter(o => o.lengthGiveaway).length,
  byLang,
  byCategory: byCat,
  byTemplate: perTemplate,
  longestOptionIsAnswer: longestIsAnswer,
  longestOptionIsAnswerPct: Math.round((longestIsAnswer / out.length) * 1000) / 10,
  reach200k: {
    perFactUnique: Math.round((out.length / facts.length) * 100) / 100,
    factsNeededFor200k: Math.ceil(200000 / (out.length / facts.length))
  }
};
fs.writeFileSync(path.join(DIR, 'build-stats.json'), JSON.stringify(stats, null, 2));
console.log(JSON.stringify(stats, null, 2));
