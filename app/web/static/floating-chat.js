/* Floating assistant (Ahmed, 2026-12-05).
   - The project is chosen by the server from the session. This file never
     sends a project id: a browser that edits the request only ever reaches
     its own account's project (or the "no project" message).
   - The conversation survives navigation through sessionStorage, scoped to
     the account and the project, so a reload or a page change keeps it and a
     second person on the same browser does not inherit it. */
(function () {
  var cfg = window.ZCHAT || {};
  var fab = document.getElementById('zchatFab');
  if (!fab) return;
  var panel = document.getElementById('zchatPanel'),
      back = document.getElementById('zchatBack'),
      log = document.getElementById('zchatLog'),
      chips = document.getElementById('zchatChips'),
      form = document.getElementById('zchatForm'),
      input = document.getElementById('zchatInput'),
      send = document.getElementById('zchatSend'),
      proj = document.getElementById('zchatProj'),
      closeBtn = document.getElementById('zchatClose'),
      T = cfg.text || {}, lang = cfg.lang === 'en' ? 'en' : 'ar';

  function h(s) { // stable short hash so two accounts never share a store
    var x = 5381, i;
    for (i = 0; i < s.length; i++) x = ((x << 5) + x + s.charCodeAt(i)) | 0;
    return (x >>> 0).toString(36);
  }
  var base = 'zchat:' + h(cfg.user || '') + ':';
  var store = null, pid = 'x', history = [];

  function read() {
    try { return JSON.parse(sessionStorage.getItem(store) || '[]'); } catch (e) { return []; }
  }
  function save() {
    try { sessionStorage.setItem(store, JSON.stringify(history.slice(-30))); } catch (e) {}
  }

  function add(cls, who, text) {
    var empty = log.querySelector('.zchat-empty');
    if (empty) empty.remove();
    var d = document.createElement('div');
    d.className = 'zchat-msg ' + cls;
    var s = document.createElement('small');
    s.textContent = who;
    d.appendChild(s);
    if (cls.indexOf('bot') >= 0 && cls.indexOf('err') < 0 && cls.indexOf('wait') < 0 && window.zuhoorMd) {
      var md = document.createElement('div');
      md.className = 'chat-md';
      md.innerHTML = window.zuhoorMd(text);
      d.appendChild(md);
    } else {
      d.appendChild(document.createTextNode(text));
    }
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
    return d;
  }

  function link(label, href) {
    var d = document.createElement('div');
    d.className = 'zchat-msg bot';
    var a = document.createElement('a');
    a.href = href;
    a.textContent = label;
    d.appendChild(a);
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
  }

  function render() {
    log.textContent = '';
    chips.hidden = history.length > 0;   // starters, not a permanent menu
    if (!history.length) {
      var p = document.createElement('p');
      p.className = 'zchat-empty';
      p.textContent = lang === 'en' ? 'Ask about your project: issues, what to fix first, what to do this week.'
                                    : 'اسأل عن مشروعك: المشاكل، من أين تبدأ، وما تفعله هذا الأسبوع.';
      log.appendChild(p);
    } else {
      history.forEach(function (m) {
        add(m.role === 'user' ? 'me' : 'bot', m.role === 'user' ? T.you : T.bot, m.content);
      });
    }
  }

  function showChips(list) {
    chips.textContent = '';
    if (!list || !list.length) { chips.hidden = true; return; }
    list.forEach(function (s) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'zchat-chip';
      b.textContent = s.label;
      b.title = s.prompt;
      b.addEventListener('click', function () {
        input.value = s.prompt;
        input.focus();
        form.requestSubmit();
      });
      chips.appendChild(b);
    });
    chips.hidden = false;
  }

  var loaded = false, loading = false;
  function loadContext() {
    if (loaded || loading) return;
    loading = true;
    fetch('/chat/context', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        loaded = true;
        if (!j || !j.ok) return;
        if (j.project) {
          pid = String(j.project.id);
          store = base + pid;
          proj.textContent = j.project.name + (j.scan ? ' · ' + j.scan.pages + (lang === 'en' ? ' pages' : ' صفحة') : '');
          history = read();
          render();
        } else {
          store = base + 'none';
          proj.textContent = lang === 'en' ? 'No project yet' : 'لا يوجد مشروع بعد';
          history = [];
          render();
          if (j.message) add('err', T.bot, j.message);
          link(T.noProjectCta, '/');
        }
        if (j.has_key === false) {
          add('err', T.bot, T.noKey);
          link(T.noKeyCta, '/settings/ai');
        }
        showChips(j.suggestions);
      })
      .catch(function () {})
      .then(function () { loading = false; });
  }

  function open() {
    panel.hidden = false;
    back.hidden = false;
    fab.setAttribute('aria-expanded', 'true');
    document.body.classList.add('zchat-open');
    loadContext();
    setTimeout(function () { try { input.focus(); } catch (e) {} }, 40);
  }
  function close() {
    panel.hidden = true;
    back.hidden = true;
    fab.setAttribute('aria-expanded', 'false');
    document.body.classList.remove('zchat-open');
    fab.focus();
  }
  fab.addEventListener('click', function () {
    if (panel.hidden) open(); else close();
  });
  closeBtn.addEventListener('click', close);
  back.addEventListener('click', close);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !panel.hidden) close();
  });

  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  input.addEventListener('input', function () {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 120) + 'px';
  });

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var text = (input.value || '').trim();
    if (!text) return;
    add('me', T.you, text);
    chips.hidden = true;
    history.push({ role: 'user', content: text });
    save();
    input.value = '';
    input.style.height = 'auto';
    send.disabled = true;
    var wait = add('bot zchat-wait', T.bot, T.think);
    var tok = form.querySelector('input[name=csrf_token]');
    var head = {
      'Content-Type': 'application/json',
      'x-csrf-token': tok ? tok.value : ''
    };
    var body = JSON.stringify({ message: text, history: history.slice(-10), lang: lang });
    var ctl = window.AbortController ? new AbortController() : null;
    var node = null, got = false, finished = false;

    function paint(t) {
      got = true;
      if (!node) { wait.remove(); node = add('bot', T.bot, ''); }
      node.lastChild.nodeValue = (node.lastChild.nodeValue || '') + t;
      log.scrollTop = log.scrollHeight;
    }
    function done(reply) {
      if (finished) return;
      finished = true;
      wait.remove();
      var out = (reply || '').trim();
      if (!out) { add('err', T.bot, T.err); return; }
      if (node) node.lastChild.nodeValue = out;
      else add('bot', T.bot, out);
      history.push({ role: 'assistant', content: out });
      save();
      log.scrollTop = log.scrollHeight;
    }
    function fail(msg) {
      if (finished) return;
      finished = true;
      wait.remove();
      add('err', T.bot, msg || T.err);
    }
    function end() {
      clearTimeout(timer);
      send.disabled = false;
      input.focus();
    }
    /* Stream first. The answer used to arrive whole or not at all, so a
       detailed question sat on «Thinking...» and then said it took too long,
       with zero tokens (Fathi: sent 17:31:08, failed 17:31:43 on dec660c2).
       This timer now covers only the wait for the FIRST token; once text is
       arriving the answer is never cut. */
    var timer = setTimeout(function () { if (!got && ctl) ctl.abort(); }, 20000);

    /* A JSON answer is what the server sends when it cannot stream at all
       (no key, no project, a refused message). Read it as JSON, never as
       frames: a JSON body read as a stream looks like an empty answer. */
    function handleJson(j) {
      if (j && j.ok) { done(j.reply); return; }
      if (j && j.code === 'no_project') {
        fail(j.message || T.noProject);
        link((j.cta && j.cta.label) || T.noProjectCta, (j.cta && j.cta.href) || '/');
        return;
      }
      if (j && j.code === 'no_key') { fail(T.noKey); link(T.noKeyCta, '/settings/ai'); return; }
      fail((j && j.message) || T.err);
    }
    function whole() {  /* a browser without streams: the old whole-answer call */
      return fetch('/chat/send', {
        method: 'POST', credentials: 'same-origin', headers: head, body: body
      })
        .then(function (r) { return r.json(); })
        .then(handleJson);
    }

    fetch('/chat/stream', {
      signal: ctl ? ctl.signal : undefined,
      method: 'POST', credentials: 'same-origin', headers: head, body: body
    })
      .then(function (r) {
        var ct = (r.headers.get('content-type') || '');
        if (!r.ok || ct.indexOf('text/event-stream') < 0) {
          return r.json().then(handleJson).catch(function () { fail(T.err); });
        }
        if (!r.body || !r.body.getReader) return whole();
        var reader = r.body.getReader(), dec = new TextDecoder(), buf = '';
        function line(raw) {
          var s = raw.replace(/^data: ?/, '');
          if (!s || s === '[DONE]') return;
          var j;
          try { j = JSON.parse(s); } catch (err) { return; }
          if (j.error) { fail(j.error); return; }
          if (j.done) { done(j.reply); return; }
          if (j.t) paint(j.t);
        }
        function pump() {
          return reader.read().then(function (res) {
            if (res.done) {
              if (!finished) {
                if (node) done(node.lastChild.nodeValue);
                else fail(T.timeout);
              }
              return;
            }
            buf += dec.decode(res.value, { stream: true });
            var parts = buf.split('\n\n');
            buf = parts.pop();
            parts.forEach(line);
            return pump();
          });
        }
        return pump();
      })
      .catch(function (e) {
        fail(e && e.name === 'AbortError' ? T.timeout : T.err);
      })
      .then(end);
  });
})();

/* the bubble steps aside while the page scrolls down and comes back when the
   scroll stops, so it never sits on a line of text (Ahmed, 2026-12-11).
   Same behaviour the "؟" launcher already has. */
(function () {
  var b = document.getElementById('zchatFab');
  if (!b) return;
  var y = window.scrollY, timer = 0;
  window.addEventListener('scroll', function () {
    if (b.getAttribute('aria-expanded') === 'true') return; /* the drawer is open */
    var n = window.scrollY, d = n - y;
    y = n;
    clearTimeout(timer);
    if (d > 6 && n > 120) { b.classList.add('zchat-away'); return; }
    if (d < -6) { b.classList.remove('zchat-away'); return; }
    timer = setTimeout(function () { b.classList.remove('zchat-away'); }, 380);
  }, { passive: true });
})();
