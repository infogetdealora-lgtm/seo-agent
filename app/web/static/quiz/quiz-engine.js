/* Zuhoor SEO quiz — engine
   Works in the browser and in Node.
   Rules:
   - one session draws SESSION_SIZE questions from the bank, no repeats inside a session
   - options are shuffled on every render, and the correct answer is remapped after the shuffle
   - scoring reads the remapped index, so a shuffled correct option still counts as correct
*/
(function (root) {
  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function shuffle(list, rnd) {
    var a = list.slice();
    for (var i = a.length - 1; i > 0; i--) {
      var j = Math.floor(rnd() * (i + 1));
      var t = a[i]; a[i] = a[j]; a[j] = t;
    }
    return a;
  }

  // one text per question inside a session: two questions with the same text
  // read as one repeated question, whatever their ids say (live, 2026-12-06)
  function promptKey(q, lang) {
    var src = (lang && q[lang] && q[lang].q) ? q[lang].q : (q.prompt || '');
    return String(src).replace(/\s+/g, ' ').trim().toLowerCase();
  }

  // one question per fact inside a session: the same fact twice reads like a repeat
  function pickSession(bank, size, rnd, avoid, lang) {
    var n = Math.min(size, bank.length);
    var skip = {};
    (avoid || []).forEach(function (k) { skip[k] = true; });
    var groups = {}, order = [];
    bank.forEach(function (q) {
      var key = q.fact || q.id;
      if (!groups[key]) { groups[key] = []; order.push(key); }
      groups[key].push(q);
    });
    // facts the last sessions already used go to the back of the queue
    var fresh = order.filter(function (k) { return !skip[k]; });
    var stale = order.filter(function (k) { return skip[k]; });
    order = shuffle(fresh, rnd).concat(shuffle(stale, rnd));
    var out = [], usedText = {};
    // first pass: one per fact
    for (var i = 0; i < order.length && out.length < n; i++) {
      var g = groups[order[i]];
      var pick = g[Math.floor(rnd() * g.length)];
      var key = promptKey(pick, lang);
      if (usedText[key]) continue;          // never show the same text twice
      usedText[key] = true;
      out.push(pick);
    }
    // only if the bank has fewer facts than the session size, allow a second variant
    var round = 2;
    while (out.length < n && round < 6) {
      var used = {};
      out.forEach(function (q) { used[q.id] = true; });
      var pool = bank.filter(function (q) { return !used[q.id]; });
      if (!pool.length) break;
      pool = shuffle(pool, rnd);
      for (var j = 0; j < pool.length && out.length < n; j++) {
        var k2 = promptKey(pool[j], lang);
        if (usedText[k2]) continue;
        usedText[k2] = true;
        out.push(pool[j]);
      }
      round++;
    }
    return shuffle(out, rnd);
  }

  function buildQuestion(q, lang, rnd, previousAnswerIndex) {
    var src = q[lang];
    var opts = src.o.map(function (text, i) {
      return { text: text, correct: i === src.a };
    });
    opts = shuffle(opts, rnd);
    // if this question was last shown with the answer in the same slot, draw again
    if (typeof previousAnswerIndex === 'number') {
      var at = opts.findIndex(function (o) { return o.correct; });
      if (at === previousAnswerIndex) {
        // rotate by one so the answer cannot land in the same slot twice in a row
        var shift = 1 + Math.floor(rnd() * (opts.length - 1));
        opts = opts.slice(shift).concat(opts.slice(0, shift));
      }
    }
    var answerIndex = -1;
    for (var i = 0; i < opts.length; i++) if (opts[i].correct) answerIndex = i;
    return {
      id: q.id,
      cat: q.cat,
      prompt: src.q,
      options: opts.map(function (o) { return o.text; }),
      answerIndex: answerIndex,
      why: src.why
    };
  }

  function buildSession(bank, lang, size, rnd, previous, avoidFacts) {
    rnd = rnd || Math.random;
    previous = previous || {};
    bank = prepare(bank, lang);
    return pickSession(bank.questions, size, rnd, avoidFacts, lang).map(function (q) {
      return buildQuestion(q, lang, rnd, previous[q.id]);
    });
  }

  // fact keys used by a session, so the next session can skip them
  function factsOf(session) {
    return session.map(function (q) { return q.fact || q.id; });
  }

  // last answer slot per question, so the next session can avoid repeating it
  function answerSlots(session) {
    var m = {};
    session.forEach(function (q) { m[q.id] = q.answerIndex; });
    return m;
  }

  // accept either shape: seed {id,ar:{...},en:{...}} or generated {id,lang,prompt,options,answerIndex,why}
  function prepare(bank, lang) {
    var src = bank.questions || [];
    var isSeed = src.length && src[0] && src[0].ar;
    var questions = src.map(function (q) {
      if (isSeed) return q;
      var o = { id: q.id, cat: q.cat, level: q.level };
      o[q.lang] = { q: q.prompt, o: q.options, a: q.answerIndex, why: q.why };
      return o;
    }).filter(function (q) { return !!q[lang]; });
    return { questions: questions, categories: bank.categories || {} };
  }

  function score(session, answers) {
    var right = 0;
    session.forEach(function (q, i) {
      if (answers[i] === q.answerIndex) right++;
    });
    return { right: right, total: session.length, pct: Math.round((right / session.length) * 100) };
  }

  function overlap(a, b) {
    var ids = {};
    a.forEach(function (q) { ids[q.id] = true; });
    var shared = b.filter(function (q) { return ids[q.id]; }).map(function (q) { return q.id; });
    return { shared: shared, count: shared.length };
  }

  var api = {
    mulberry32: mulberry32,
    shuffle: shuffle,
    pickSession: pickSession,
    promptKey: promptKey,
    buildQuestion: buildQuestion,
    buildSession: buildSession,
    score: score,
    answerSlots: answerSlots,
    prepare: prepare,
    factsOf: factsOf,
    overlap: overlap
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.QuizEngine = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
