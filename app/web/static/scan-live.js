/* Live scan numbers on the dashboard and the overview (Fathi, item 66).
   Those two screens used to render the page counter once, from the row as it
   stood at page load: 288 pages and "Last scan 11:05" stayed on screen while a
   scan was at page 800. This polls /projects/<id>/status every 1.5s and paints
   the real counter, the bar and the check summary while the run is running.
   The full checklist lives on the project page; the strip links there. */
(function () {
  var box = document.getElementById('scan-live');
  if (!box) return;
  var pid = box.getAttribute('data-pid');
  if (!pid) return;
  function L(k) { return box.getAttribute('data-l-' + k) || ''; }
  function fmt(s, o) {
    return (s || '').replace(/\{(\w+)\}/g, function (m, k) {
      return o[k] === undefined ? m : o[k];
    });
  }
  var pagesEl = document.getElementById('scan-pages');
  var sumEl = document.getElementById('scan-sum');
  var barEl = document.getElementById('scan-bar');
  var phaseEl = document.getElementById('scan-phase');
  var stopped = false;
  var reloaded = false;
  var key = 'scan-live-reload-' + pid;
  var renderedRun = box.getAttribute('data-run-id') || '';

  function reloadOnce() {
    try {
      if (reloaded || sessionStorage.getItem(key)) return;
      reloaded = true;
      sessionStorage.setItem(key, '1');
      location.reload();
    } catch (e) { /* private mode: leave the numbers as painted */ }
  }

  function paint(d) {
    if (pagesEl) pagesEl.textContent = d.done || 0;
    // The server weighs the phases (crawl 0-40, audit 40-60, link probe 60-99)
    // so the bar keeps moving while the link pass runs instead of standing on
    // 99% for minutes. Fall back to pages/cap when an older payload arrives.
    if (barEl) {
      if (d.pct !== undefined && d.pct !== null) {
        barEl.style.inlineSize = Math.min(100, Math.round(d.pct)) + '%';
      } else if (d.cap) {
        barEl.style.inlineSize = Math.min(100, Math.round((d.done || 0) * 100 / d.cap)) + '%';
      }
    }
    if (phaseEl) {
      phaseEl.textContent = d.phase_text
        ? d.phase_text
        : (d.stage === 'audit' || d.phase === 'audit' ? L('phase_audit') : L('phase_crawl'));
    }
    if (sumEl) {
      if (d.checks_total) {
        sumEl.textContent = fmt(L('sum'), {d: d.checks_done || 0,
                                           s: d.checks_skipped || 0, t: d.checks_total})
          + (d.checks_skipped_time && L('sum_time')
             ? ' \u00b7 ' + fmt(L('sum_time'), {n: d.checks_skipped_time}) : '')
          + (d.checks_skipped_visual && L('sum_visual')
             ? ' \u00b7 ' + fmt(L('sum_visual'), {n: d.checks_skipped_visual}) : '')
          + (d.budget_s && L('budget')
             ? ' \u00b7 ' + fmt(L('budget'), {n: d.budget_s}) : '');
      } else if (L('scan')) {
        sumEl.textContent = fmt(L('scan'), {x: d.done || 0, y: d.cap || '\u2014'});
      } else {
        sumEl.textContent = L('wait');
      }
    }
  }

  function tick() {
    fetch('/projects/' + pid + '/status', {cache: 'no-store',
                                           headers: {'Accept': 'application/json'}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        // a run this page was not rendered with: everything on it is stale
        if (renderedRun && d.run_id && String(d.run_id) !== String(renderedRun)) {
          stopped = true;
          reloadOnce();
          return;
        }
        if (d.status === 'running') {
          try { sessionStorage.removeItem(key); } catch (e) {}
          box.hidden = false;
          paint(d);
          return;
        }
        if (stopped) return;
        stopped = true;
        paint(d);
        // No reload here (Fathi, 2026-12-07): a finished run that is the run
        // this page was rendered with has nothing stale on it, and reloading
        // made every first visit pay for the page twice - TTFB, then the
        // status call, then TTFB again (DCL 1.9s -> 4.4s measured live).
        // A run that changed under the page is handled above by reloadOnce.
      })
      .catch(function () { /* a failed poll must never break the page */ })
      .then(function () { if (!stopped) setTimeout(tick, 1500); });
  }
  // Never on the critical path: the first poll waits until the page is idle
  // (or loaded), so it cannot hold up readiness.
  function start() {
    if ('requestIdleCallback' in window) {
      requestIdleCallback(tick, {timeout: 2500});
    } else {
      setTimeout(tick, 800);
    }
  }
  if (document.readyState === 'complete') {
    start();
  } else {
    window.addEventListener('load', start);
  }
})();
