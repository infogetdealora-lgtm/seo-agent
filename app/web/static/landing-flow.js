/* Walkthrough steps: reveal one after another as they scroll into view.
   Only opacity/transform change, so there is no layout shift (no CLS).
   Leaving the viewport above hides the step again, so scrolling back replays it. */
(function () {
  var steps = document.querySelectorAll('.flow-step');
  if (!steps.length) return;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce || !('IntersectionObserver' in window)) {
    steps.forEach(function (s) { s.classList.add('in'); });
    return;
  }
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      if (e.isIntersecting) e.target.classList.add('in');
      else if (e.boundingClientRect.top > 0) e.target.classList.remove('in');
    });
  }, { rootMargin: '0px 0px -12% 0px', threshold: 0.15 });
  steps.forEach(function (s) { io.observe(s); });
})();
