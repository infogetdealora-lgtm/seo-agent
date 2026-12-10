/* Live crawl checklist (Ahmed, 2026-12-05; rewritten 2026-12-10).

   While a scan runs the screen shows every check by its name with its state,
   "page X of Y", a moving bar and a percentage, polled from
   /projects/<id>/status every 2.5 seconds. The page never reloads itself: the
   old version called location.reload() the moment the run ended, which is the
   refresh Ahmed kept having to do by hand, and it wiped the list under him.
   Nothing here clears a row it has already drawn: states move forward, the
   bar moves forward, the numbers change in place. */
(function () {
  var box = document.getElementById('crawl-live');
  if (!box) return;
  var pid = box.getAttribute('data-pid');
  var url = '/projects/' + pid + '/status';
  var ICON = {done: '\u2705', failed: '\u26a0\ufe0f', running: '\ud83d\udd04',
              pending: '\u23f3', skipped: '\u23ed\ufe0f',
              skipped_time: '\u23f1\ufe0f', skipped_visual: '\ud83d\udda5\ufe0f',
              waiting: '\ud83d\udd52'};
  var list = document.getElementById('cl-list');
  var pagesEl = document.getElementById('cl-pages');
  var pagesOfEl = document.getElementById('cl-pages-of');
  var phaseEl = document.getElementById('cl-phase');
  var sumEl = document.getElementById('cl-sum');
  var fillEl = document.getElementById('cl-fill');
  var barEl = document.getElementById('cl-bar');
  var stopped = false;
  var lastPct = -1;

  function L(k) { return box.getAttribute('data-l-' + k) || ''; }
  function fmt(s, o) {
    return (s || '').replace(/\{(\w+)\}/g, function (m, k) {
      return o[k] === undefined ? m : o[k];
    });
  }

  function paintPct(pct) {
    if (typeof pct !== 'number' || isNaN(pct)) return;
    pct = Math.max(0, Math.min(100, pct));
    if (pct < lastPct) pct = lastPct;          /* never move backwards */
    lastPct = pct;
    if (fillEl) fillEl.style.width = pct + '%';
    if (barEl) barEl.setAttribute('aria-valuenow', Math.round(pct));
    box.setAttribute('data-pct', Math.round(pct));
    return Math.round(pct);
  }

  function paintSum(pct, text) {
    if (!sumEl) return;
    sumEl.textContent = (pct === null || pct === undefined ? '' : pct + '% \u00b7 ') + (text || '');
  }

  function paint(checks) {
    if (!list || !checks || !checks.length) return;
    var have = {};
    Array.prototype.forEach.call(list.children, function (li) {
      have[li.getAttribute('data-cid')] = li;
    });
    checks.forEach(function (c) {
      var li = have[c.id];
      if (!li) {
        li = document.createElement('li');
        li.className = 'cl-item';
        li.setAttribute('data-cid', c.id);
        li.innerHTML = '<span class="cl-ic"></span><span class="cl-t"></span><span class="cl-n"></span>';
        li.querySelector('.cl-t').textContent = c.title;
        list.appendChild(li);
      }
      var cls = 'cl-item ' + c.state;
      if (li.className !== cls) {
        li.className = cls;
        li.querySelector('.cl-ic').textContent = ICON[c.state] || ICON.pending;
      }
      var n = li.querySelector('.cl-n');
      n.textContent = c.n ? fmt(L('issues'), {n: c.n}) : '';
    });
  }

  function poll() {
    if (stopped) return;
    fetch(url, {credentials: 'same-origin', cache: 'no-store'}).then(function (r) {
      return r.json();
    }).then(function (st) {
      if (!st) return;
      var pct = paintPct(st.pct);

      if (st.page) {
        if (pagesEl) pagesEl.textContent = st.page.done;
        if (pagesOfEl && st.page.total) pagesOfEl.textContent = st.page.total;
      }
      if (st.status === 'done') {
        stopped = true;
        paintPct(100);
        if (phaseEl) phaseEl.textContent = L('done');
        paintSum(100, (st.done ? st.done + ' ' + L('pages') : ''));
        paint(st.checks);
        box.setAttribute('data-state', 'done');
        return;
      }
      if (st.status === 'failed' || st.status === 'interrupted') {
        stopped = true;
        if (phaseEl) phaseEl.textContent = L('failed');
        paintSum(pct, st.error_text || L('failed'));
        box.setAttribute('data-state', 'failed');
        return;
      }
      if (phaseEl && st.phase_text) phaseEl.textContent = st.phase_text;
      if (st.checks_total) {
        paintSum(pct, fmt(L('sum'), {d: st.checks_done, s: st.checks_skipped || 0,
                                     t: st.checks_total}));
      } else {
        paintSum(pct, '');
      }
      paint(st.checks);
    }).catch(function () {}).then(function () {
      setTimeout(poll, stopped ? 60000 : 2500);
    });
  }
  setTimeout(poll, 600);
})();
