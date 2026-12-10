/* Reveal on scroll + the sending state (checklist items 40 and 32).
   Nothing here is load-bearing: without this file the page renders exactly as
   before, because the hiding class is added by this script and never in HTML. */
(function () {
  var root = document.documentElement;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function inView(el) {
    var r = el.getBoundingClientRect();
    var vh = window.innerHeight || document.documentElement.clientHeight;
    return r.top < vh && r.bottom > 0;
  }

  function reveal() {
    // A section already on screen keeps its content visible. Hiding it paints
    // the largest element at opacity 0, which holds back the first meaningful
    // paint until this file runs and the fade ends.
    var sections = [].slice.call(document.querySelectorAll('section')).filter(function (s) {
      return !inView(s);
    });
    if (!sections.length) return;
    sections.forEach(function (s) {
      s.setAttribute('data-reveal', '');
      [].slice.call(s.children).forEach(function (c, i) { c.style.setProperty('--i', i); });
    });
    if (reduce || !('IntersectionObserver' in window)) return;  // visible, no motion
    root.classList.add('reveal-on');
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        e.target.classList.add('in');
        io.unobserve(e.target);
      });
    }, { threshold: 0.15 });
    sections.forEach(function (s) { io.observe(s); });
  }

  function sending() {
    document.addEventListener('submit', function (ev) {
      var f = ev.target;
      if (!f || f.tagName !== 'FORM') return;
      var b = f.querySelector('button[type="submit"], .btn[type="submit"]');
      if (b) { b.classList.add('is-loading'); b.setAttribute('aria-busy', 'true'); }
    }, true);
    window.addEventListener('pageshow', function () {
      [].slice.call(document.querySelectorAll('.is-loading')).forEach(function (b) {
        b.classList.remove('is-loading'); b.removeAttribute('aria-busy');
      });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { reveal(); sending(); });
  } else { reveal(); sending(); }
})();
