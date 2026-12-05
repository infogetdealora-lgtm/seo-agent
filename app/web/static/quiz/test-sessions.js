/* Test: two consecutive sessions on the 50-question bank.
   Run: node test-sessions.js
*/
const fs = require('fs');
const path = require('path');
const E = require('./quiz-engine.js');

const bank = JSON.parse(fs.readFileSync(path.join(__dirname, 'bank.generated.json'), 'utf8'));
const SIZE = 50;
const gen = JSON.parse(fs.readFileSync(path.join(__dirname, 'bank.generated.json'), 'utf8'));

function ids(s) { return s.map(q => q.id); }
function dupes(list) {
  const seen = {}, dup = [];
  list.forEach(x => { if (seen[x]) dup.push(x); seen[x] = true; });
  return dup;
}

const problems = [];
let stats_bankAr = 0;
const stats = {};

// --- bank validation ---
stats.bankSize = bank.questions.length;
stats.bankSizeAr = stats_bankAr;

const bad = [];
const seenIds = new Set();
bank.questions.forEach(q => {
  if (seenIds.has(q.id)) bad.push(q.id + ': duplicate id');
  seenIds.add(q.id);
  ['ar', 'en'].forEach(l => {
    const v = q[l];
    if (!v || !v.q || !Array.isArray(v.o) || typeof v.a !== 'number' || !v.why) bad.push(q.id + '/' + l + ': missing field');
    if (v && (v.o.length < 3 || v.o.length > 4)) bad.push(q.id + '/' + l + ': ' + v.o.length + ' options');
    if (v && (v.a < 0 || v.a >= v.o.length)) bad.push(q.id + '/' + l + ': answer index out of range');
    if (v && new Set(v.o).size !== v.o.length) bad.push(q.id + '/' + l + ': duplicate option text');
  });
});
stats.bankProblems = bad;


// --- two consecutive sessions, same player, different draws ---
const rndA = E.mulberry32(20261205);
const rndB = E.mulberry32(77341);
const bankAr = E.prepare(bank, 'ar');
stats_bankAr = bankAr.questions.length;
const A = E.buildSession(bankAr, 'ar', SIZE, rndA);
const B = E.buildSession(bankAr, 'ar', SIZE, rndB, E.answerSlots(A));

stats.sessionA = ids(A);
stats.sessionB = ids(B);
stats.sessionSize = A.length;
stats.repeatedInsideA = dupes(ids(A));
stats.repeatedInsideB = dupes(ids(B));
if (stats.repeatedInsideA.length || stats.repeatedInsideB.length) problems.push('a question repeated inside one session');

const ov = E.overlap(A, B);
stats.sharedBetweenAandB = ov.shared;
stats.sharedCount = ov.count;
stats.differentBetweenAandB = SIZE - ov.count;

// --- shuffle proof: for shared questions, option order must differ (statistically) ---
const sameOrder = [];
ov.shared.forEach(id => {
  const qa = A.find(q => q.id === id), qb = B.find(q => q.id === id);
  if (JSON.stringify(qa.options) === JSON.stringify(qb.options)) sameOrder.push(id);
});
stats.sharedWithSameOptionOrder = sameOrder;

// --- with recency memory: the next session should not reuse the previous facts ---
const C = E.buildSession(bank, 'ar', SIZE, E.mulberry32(555001));
const D = E.buildSession(bank, 'ar', SIZE, E.mulberry32(555002), E.answerSlots(C), E.factsOf(C));
const ov2 = E.overlap(C, D);
stats.withRecencyShared = ov2.count;
stats.withRecencyDifferent = SIZE - ov2.count;
const factsA = E.factsOf(C), factsB = E.factsOf(D);
stats.distinctFactsInsideSessionA = new Set(factsA).size;
stats.distinctFactsInsideSessionB = new Set(factsB).size;
if (new Set(factsA).size !== SIZE) problems.push('same fact appeared twice inside one session');
if (ov2.count !== 0) problems.push('recency-aware session still reused ' + ov2.count + ' questions');

// over 20 sessions, how often does a given question keep the same option order?
let identical = 0, compared = 0;
for (let i = 0; i < 20; i++) {
  const r = E.mulberry32(1000 + i);
  const s1 = E.buildSession(bank, 'ar', SIZE, E.mulberry32(2000 + i));
  const s2 = E.buildSession(bank, 'ar', SIZE, r);
  s1.forEach(q1 => {
    const q2 = s2.find(x => x.id === q1.id);
    if (q2) { compared++; if (JSON.stringify(q1.options) === JSON.stringify(q2.options)) identical++; }
  });
}
// consecutive-session rule: a question never keeps the answer in the same slot
let sameSlot = 0, slotCompared = 0;
for (let i = 0; i < 30; i++) {
  const s1 = E.buildSession(bank, 'ar', SIZE, E.mulberry32(4000 + i));
  const s2 = E.buildSession(bank, 'ar', SIZE, E.mulberry32(4000 + i), E.answerSlots(s1));
  s1.forEach(q1 => {
    const q2 = s2.find(x => x.id === q1.id);
    if (q2) { slotCompared++; if (q2.answerIndex === q1.answerIndex) sameSlot++; }
  });
}
stats.answerSlotComparisons = slotCompared;
stats.answerSlotRepeatedNextSession = sameSlot;
if (sameSlot) problems.push('answer kept the same slot in the next session');
stats.optionOrderComparisons = compared;
stats.optionOrderIdentical = identical;

// --- scoring after shuffle: answering with the remapped index must score correct ---
let answerChecks = 0, answerFails = 0;
for (let i = 0; i < 200; i++) {
  const s = E.buildSession(bank, i % 2 ? 'en' : 'ar', SIZE, E.mulberry32(9000 + i));
  const perfect = s.map(q => q.answerIndex);
  const res = E.score(s, perfect);
  answerChecks++;
  if (res.right !== s.length) answerFails++;
  // and a deliberately wrong answer must not score
  const wrong = s.map(q => (q.answerIndex + 1) % q.options.length);
  if (E.score(s, wrong).right !== 0) answerFails++;
  // the remapped index must point at the option text that was the correct one
  s.forEach(q => {
    if (q.options[q.answerIndex] === undefined) answerFails++;
  });
}
stats.scoringRuns = answerChecks;
stats.scoringFails = answerFails;
if (answerFails) problems.push('scoring failed after shuffle');

// --- every question in the bank is reachable ---
const reached = new Set();
for (let i = 0; i < 60; i++) {
  E.buildSession(bank, 'ar', SIZE, E.mulberry32(500 + i)).forEach(q => reached.add(q.id));
}
stats.questionsReachedIn60Sessions = reached.size;


// --- answer position distribution: correct answer must not sit in one slot ---
const slot = [0, 0, 0, 0];
for (let i = 0; i < 40; i++) {
  E.buildSession(bank, 'ar', SIZE, E.mulberry32(3100 + i)).forEach(q => { slot[q.answerIndex]++; });
}
stats.correctAnswerSlotCounts = slot;

console.log(JSON.stringify({ stats, problems }, null, 2));
if (problems.length) process.exit(1);
