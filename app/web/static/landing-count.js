/* Every number on the landing page counts up from 0 once, when it comes into
   view. Prefix, suffix, decimals and thousands separators are preserved.
   No dependency; the final value shows immediately under reduced motion.
   The element list is re-queried on load, scroll and resize: another script can
   replace these nodes after this file has run, and the new nodes must count too. */
(function () {
  var SEL = ".num-card b, .plan-amount, .cs-stat b, .cs-big b, .zsd-kpi b, .stat b[data-count]";
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  var seen = new WeakSet();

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
  function animate(el) {
    var p = parts(el.textContent);
    if (!p) return;
    if (reduce) { el.textContent = fmt(p.num, p); return; }
    var start = null, dur = 1000;
    function step(ts) {
      if (!start) start = ts;
      var k = Math.min(1, (ts - start) / dur);
      el.textContent = fmt(p.num * (1 - Math.pow(1 - k, 3)), p);
      if (k < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }
  function onScreen(el) {
    var r = el.getBoundingClientRect();
    var vh = window.innerHeight || document.documentElement.clientHeight;
    return r.top < vh && r.bottom > 0;
  }
  function tick() {
    var els = document.querySelectorAll(SEL);
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (seen.has(el)) continue;
      if (onScreen(el)) { seen.add(el); animate(el); }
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
