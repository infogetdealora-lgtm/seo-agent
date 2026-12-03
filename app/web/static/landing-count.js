/* Counters in the landing number band: count up once, when the band scrolls in.
   No dependency; shows the final value immediately under reduced motion. */
(function () {
  var band = document.querySelector('.numbers');
  if (!band) return;
  var nums = [].slice.call(band.querySelectorAll('[data-count]'));
  if (!nums.length) return;
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  function set(el, v) { el.textContent = String(v); }
  function run() {
    nums.forEach(function (el) {
      var target = parseInt(el.getAttribute('data-count'), 10) || 0;
      if (reduce) { set(el, target); return; }
      var start = null, dur = 1100;
      function step(ts) {
        if (!start) start = ts;
        var p = Math.min(1, (ts - start) / dur);
        var eased = 1 - Math.pow(1 - p, 3);
        set(el, Math.round(target * eased));
        if (p < 1) requestAnimationFrame(step);
      }
      requestAnimationFrame(step);
    });
  }
  if (reduce || !('IntersectionObserver' in window)) { run(); return; }
  var io = new IntersectionObserver(function (en) {
    en.forEach(function (x) { if (x.isIntersecting) { run(); io.disconnect(); } });
  }, { threshold: 0.25 });
  io.observe(band);
})();
