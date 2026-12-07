/* Every number on the landing page counts up from 0 once, when it scrolls in.
   Prefix, suffix, decimals and thousands separators are preserved.
   No dependency; the final value shows immediately under reduced motion. */
(function () {
  var SEL = '.num-card b, .plan-amount, .cs-stat b, .cs-big b, .zsd-kpi b, .stat b[data-count]';
  var els = [].slice.call(document.querySelectorAll(SEL));
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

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
  var done = [];
  function run(el) {
    if (done.indexOf(el) !== -1) return;
    done.push(el);
    animate(el);
  }
  function onScreen(el) {
    var r = el.getBoundingClientRect();
    var vh = window.innerHeight || document.documentElement.clientHeight;
    return r.top < vh && r.bottom > 0;
  }
  if (reduce || !('IntersectionObserver' in window)) { els.forEach(run); return; }
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      if (e.isIntersecting) { run(e.target); io.unobserve(e.target); }
    });
  }, { threshold: 0.2 });
  els.forEach(function (el) {
    io.observe(el);
    if (onScreen(el)) run(el);   // already in view at load: count now, don't wait
  });
  // Safety: if the observer never fires, anything on screen still counts once.
  setTimeout(function () { els.forEach(function (el) { if (onScreen(el)) run(el); }); }, 1500);
})();
