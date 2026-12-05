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
    d.appendChild(document.createTextNode(text));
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
                                    : 'اسأل عن مشروعك: المشاكل، تبدأ بإيه، وتعمل إيه الأسبوع ده.';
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
          proj.textContent = lang === 'en' ? 'No project yet' : 'لسه مفيش مشروع';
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
    /* The server caps the provider at 20s; the drawer gives it 25s and then
       says so in words instead of spinning forever. */
    var ctl = window.AbortController ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctl) ctl.abort(); }, 25000);
    fetch('/chat/send', {
      signal: ctl ? ctl.signal : undefined,
      method: 'POST', credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'x-csrf-token': tok ? tok.value : ''
      },
      body: JSON.stringify({ message: text, history: history.slice(-10), lang: lang })
    })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        wait.remove();
        if (j && j.ok) {
          add('bot', T.bot, j.reply);
          history.push({ role: 'assistant', content: j.reply });
          save();
        } else if (j && j.code === 'no_project') {
          add('err', T.bot, j.message || T.noProject);
          link((j.cta && j.cta.label) || T.noProjectCta, (j.cta && j.cta.href) || '/');
        } else if (j && j.code === 'no_key') {
          add('err', T.bot, T.noKey);
          link(T.noKeyCta, '/settings/ai');
        } else {
          add('err', T.bot, (j && j.message) || T.err);
        }
      })
      .catch(function (e) {
        wait.remove();
        add('err', T.bot, (e && e.name === 'AbortError') ? T.timeout : T.err);
      })
      .then(function () { clearTimeout(timer); send.disabled = false; input.focus(); });
  });
})();
