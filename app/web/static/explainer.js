/* First-visit explainer ("welcome screens").
   Auto-opens once per browser (localStorage z-xpl-v1); reopen with zexplainer.open().
   "Start the guided tour" closes this and launches the existing #ztour-launch tour. */
(function(){
  "use strict";
  var root = document.getElementById('zxp');
  if (!root) return;
  var KEY = 'z-xpl-v1';
  var slides = Array.prototype.slice.call(root.querySelectorAll('.zxp-slide'));
  var dots = Array.prototype.slice.call(root.querySelectorAll('.zxp-dots i'));
  var prev = root.querySelector('.zxp-prev');
  var next = root.querySelector('.zxp-next');
  var tour = root.querySelector('.zxp-tour');
  var done = root.querySelector('.zxp-done');
  var skip = root.querySelector('.zxp-skip');
  var i = 0;

  function paint(){
    slides.forEach(function(s, k){ s.classList.toggle('on', k === i); });
    dots.forEach(function(d, k){ d.classList.toggle('on', k === i); });
    var last = i === slides.length - 1;
    prev.disabled = i === 0;
    next.hidden = last;
    tour.hidden = !last;
    done.hidden = !last;
  }
  function open(){
    i = 0; paint();
    root.hidden = false;
  }
  function close(){
    root.hidden = true;
    try { localStorage.setItem(KEY, '1'); } catch (e) {}
  }
  prev.addEventListener('click', function(){ if (i > 0) { i--; paint(); } });
  next.addEventListener('click', function(){ if (i < slides.length - 1) { i++; paint(); } });
  done.addEventListener('click', close);
  skip.addEventListener('click', close);
  root.querySelector('.zxp-back').addEventListener('click', close);
  tour.addEventListener('click', function(){
    close();
    var launch = document.getElementById('ztour-launch');
    if (launch) launch.click();
  });
  document.addEventListener('keydown', function(e){
    if (root.hidden) return;
    if (e.key === 'Escape') close();
    if (e.key === 'ArrowLeft') { if (i < slides.length - 1) { i++; paint(); } }
    if (e.key === 'ArrowRight') { if (i > 0) { i--; paint(); } }
  });

  window.zexplainer = { open: open, close: close };

  var seen = false;
  try { seen = !!localStorage.getItem(KEY); } catch (e) {}
  if (!seen && !/xpl-off/.test(location.hash)) {
    // One tour per visit: tell tour.js not to auto-start after the welcome screens.
    // It fires on a later visit, or from the "؟" button / the tour CTA.
    try { localStorage.setItem('z-tour-v1:defer', '1'); } catch (e) {}
    open();
  }
})();
