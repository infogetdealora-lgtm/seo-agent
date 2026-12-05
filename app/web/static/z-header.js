/* One header behaviour, both shells (Ahmed, item 64).
   The card is 58px at the top of the page and 52px once the page is
   scrolled, with the same easing as the landing's own motion. Nothing
   here changes layout, so it cannot move the page under the reader. */
(function () {
  "use strict";
  var head = document.querySelector("header.topbar") || document.querySelector("header");
  if (!head) return;
  var queued = false;
  function apply() {
    queued = false;
    var y = window.pageYOffset || document.documentElement.scrollTop || 0;
    head.classList.toggle("zh-scrolled", y > 8);
  }
  function onScroll() {
    if (queued) return;
    queued = true;
    if (window.requestAnimationFrame) window.requestAnimationFrame(apply);
    else apply();
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  apply();
})();
