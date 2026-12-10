/* Every number on the landing page counts up from 0 once, when it comes into
   view. Prefix, suffix, decimals and thousands separators are preserved.
   No dependency; the final value shows immediately under reduced motion.
   The element list is re-queried on load, scroll and resize: another script can
   replace these nodes after this file has run, and the new nodes must count too.

   Defect 58: the width of the final number is reserved before the count starts
   (measured with tabular figures), so the number can grow from «0» to «12.4K»
   without moving anything beside it.

   Cost: the page holds about 27 of these nodes and every text write lays the
   page out again. So each start measures in two batches (write the final
   strings, read every width, restore), and the count updates ten times a
   second instead of once a frame. */
(function () {
  var SEL = ".num-card b, .plan-amount, .cs-stat b, .cs-big b, .zsd-kpi b, .stat b[data-count]";
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  var seen = new WeakSet();
  var active = [];
  var running = false, last = 0;

  function parts(text) {
    var m = String(text).match(/-?\d[\d,.\u066C]*/);
    if (!m) return null;
    var raw = m[0];
    var num = parseFloat(raw.replace(/[,\u066C]/g, ''));
    if (!isFinite(num)) return null;
    var decimals = (raw.split('.')[1] || '').length;
    var grouped = /[,\u066C]/.test(raw);
    return { pre: text.slice(0, m.index), post: text.slice(m.index + raw.length),
             num: num, decimals: decimals, grouped: grouped };
  }
  function fmt(n, p) {
    var s = p.decimals ? n.toFixed(p.decimals) : String(Math.round(n));
    if (p.grouped) {
      var bits = s.split('.');
      bits[0] = bits[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
      s = bits.join('.');
    }
    return p.pre + s + p.post;
  }

  function start(t) {
    if (reduce) { t.el.textContent = fmt(t.p.num, t.p); return; }
    active.push({ el: t.el, p: t.p, at: 0 });
    if (!running) { running = true; last = 0; requestAnimationFrame(step); }
  }

  /* One loop for every number on screen. */
  function step(ts) {
    if (!active.length) { running = false; return; }
    if (!last) last = ts;
    if (ts - last >= 100) {
      last = ts;
      var keep = [];
      for (var i = 0; i < active.length; i++) {
        var a = active[i];
        if (!a.at) a.at = ts;
        var k = Math.min(1, (ts - a.at) / 1000);
        a.el.textContent = fmt(a.p.num * (1 - Math.pow(1 - k, 3)), a.p);
        if (k < 1) keep.push(a);
      }
      active = keep;
    }
    if (active.length) requestAnimationFrame(step);
    else running = false;
  }

  function onScreen(el) {
    var r = el.getBoundingClientRect();
    var vh = window.innerHeight || document.documentElement.clientHeight;
    return r.top < vh && r.bottom > 0;
  }

  function tick() {
    var els = document.querySelectorAll(SEL), todo = [], i, item;
    for (i = 0; i < els.length; i++) {
      var el = els[i];
      if (seen.has(el) || !onScreen(el)) continue;
      seen.add(el);
      var p = parts(el.textContent);
      if (p) todo.push({ el: el, p: p, text: el.textContent, w: 0, inline: false });
    }
    if (!todo.length) return;
    // Writes first, then reads: one layout for the whole batch instead of a
    // forced reflow per element.
    for (i = 0; i < todo.length; i++) todo[i].el.textContent = fmt(todo[i].p.num, todo[i].p);
    for (i = 0; i < todo.length; i++) {
      item = todo[i];
      item.w = item.el.getBoundingClientRect().width;
      item.inline = getComputedStyle(item.el).display === 'inline';
    }
    for (i = 0; i < todo.length; i++) {
      item = todo[i];
      item.el.textContent = item.text;
      if (item.inline) item.el.style.display = 'inline-block';
      item.el.style.fontVariantNumeric = 'tabular-nums';
      if (item.w) item.el.style.minWidth = Math.ceil(item.w) + 'px';
      start(item);
    }
  }

  var queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; tick(); });
  }
  window.addEventListener('scroll', schedule, { passive: true });
  window.addEventListener('resize', schedule);
  if (document.readyState === 'complete') tick();
  else window.addEventListener('load', tick);
  setTimeout(tick, 400);   // sections revealed by another script after load
  setTimeout(tick, 1500);
})();
