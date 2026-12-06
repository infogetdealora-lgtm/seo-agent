/* Live crawl checklist (Ahmed, 2026-12-05): while a scan runs the screen shows
   every check by its Arabic name with its state and "page X of Y", polled from
   /projects/<id>/status. No full reload until the run actually ends. */
(function () {
  var box = document.getElementById('crawl-live');
  if (!box) return;
  var url = '/projects/' + box.getAttribute('data-pid') + '/status';
  var ICON = {done: '\u2705', failed: '\u26a0\ufe0f', running: '\ud83d\udd04', pending: '\u23f3'};
  var list = document.getElementById('cl-list');
  var pagesEl = document.getElementById('cl-pages');
  var pagesOfEl = document.getElementById('cl-pages-of');
  var phaseEl = document.getElementById('cl-phase');
  var sumEl = document.getElementById('cl-sum');
  var fillEl = document.getElementById('cl-fill');
  var barEl = document.getElementById('cl-bar');
  var stopped = false;

  function L(k) { return box.getAttribute('data-l-' + k) || ''; }
  function fmt(s, o) {
    return (s || '').replace(/\{(\w+)\}/g, function (m, k) {
      return o[k] === undefined ? m : o[k];
    });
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
      if (li.className.indexOf(c.state) === -1) {
        li.className = 'cl-item ' + c.state;
        li.querySelector('.cl-ic').textContent = ICON[c.state] || ICON.pending;
      }
      var n = li.querySelector('.cl-n');
      n.textContent = c.n ? fmt(L('issues'), {n: c.n}) : '';
    });
  }

  function poll() {
    if (stopped) return;
    fetch(url, {credentials: 'same-origin'}).then(function (r) {
      return r.json();
    }).then(function (st) {
      if (!st) return;
      if (st.status === 'done' || st.status === 'failed') {
        stopped = true;
        if (sumEl) sumEl.textContent = st.status === 'done' ? L('done') : L('failed');
        setTimeout(function () { location.reload(); }, 1200);
        return;
      }
      if (st.page) {
        if (pagesEl) pagesEl.textContent = st.page.done;
        if (pagesOfEl && st.page.total) pagesOfEl.textContent = st.page.total;
      }
      if (fillEl && typeof st.pct === 'number') fillEl.style.width = st.pct + '%';
      if (barEl && typeof st.pct === 'number') barEl.setAttribute('aria-valuenow', Math.round(st.pct));
      if (phaseEl && st.stage === 'audit') phaseEl.textContent = L('audit');
      if (sumEl && st.checks_total) sumEl.textContent = fmt(L('sum'), {d: st.checks_done, s: st.checks_skipped || 0, t: st.checks_total});
      paint(st.checks);
    }).catch(function () {}).then(function () {
      setTimeout(poll, stopped ? 60000 : 1500);
    });
  }
  setTimeout(poll, 800);
})();
