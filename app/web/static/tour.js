/* Zuhoor onboarding tour.
   Reads step definitions from the hidden #ztour-data element (rendered server-side
   with the user's language), keeps only steps whose data-path matches the current
   URL, and walks them with a spotlight + tooltip. Auto-starts once per page group
   (localStorage), and can always be restarted from the floating "؟" button. */
(function () {
  "use strict";
  if (window.__ztour) return;
  window.__ztour = true;

  var data = document.getElementById("ztour-data");
  var overlay = document.getElementById("ztour-overlay");
  var launch = document.getElementById("ztour-launch");
  if (!data || !overlay || !launch) return;

  var spot = document.getElementById("ztour-spot");
  var tip = document.getElementById("ztour-tip");
  var elTitle = document.getElementById("ztour-title");
  var elBody = document.getElementById("ztour-body");
  var elProg = document.getElementById("ztour-prog");
  var btnNext = document.getElementById("ztour-next");
  var btnPrev = document.getElementById("ztour-prev");
  var btnSkip = document.getElementById("ztour-skip");

  var path = location.pathname;
  var steps = [];
  Array.prototype.forEach.call(data.children, function (d) {
    try {
      if (new RegExp(d.getAttribute("data-path")).test(path)) {
        steps.push({
          key: d.getAttribute("data-step"),
          sel: d.getAttribute("data-sel") || "",
          title: (d.querySelector("h3") || {}).textContent || "",
          body: (d.querySelector("p") || {}).textContent || "",
          xpl: (d.querySelector(".zt-xpl") || {}).outerHTML || ""
        });
      }
    } catch (e) { /* bad regex: ignore the step */ }
  });
  // Keep only steps that can actually be shown: a step with a selector whose
  // target is missing or invisible on this page (e.g. "Sync data" before the
  // Google connection exists) would otherwise point at nothing.
  steps = steps.filter(function (st) {
    if (!st.sel) return true;
    var el = document.querySelector(st.sel);
    if (!el) return false;
    var r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  });
  if (!steps.length) { launch.style.display = "none"; return; }

  // One storage flag per page group so each area introduces itself once.
  var allSteps = steps.slice();
  var group = /^\/projects\/\d+\/dashboard/.test(path) ? "dashboard"
    : /^\/projects\/\d+\/connections/.test(path) ? "connections"
    : /^\/projects\/\d+$/.test(path) ? "project"
    : path === "/" ? "projects" : "other";
  var STORE_KEY = "z-tour-v1:" + group;

  var idx = 0, target = null;

  function currentTarget() {
    if (!steps[idx].sel) return null;
    var el = document.querySelector(steps[idx].sel);
    if (!el) return null;
    var r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return null;
    return el;
  }

  function place() {
    var pad = 8, tw = Math.min(340, window.innerWidth - 24);
    tip.style.maxWidth = tw + "px";
    if (target) {
      var r = target.getBoundingClientRect();
      spot.hidden = false;
      spot.style.left = (r.left - pad) + "px";
      spot.style.top = (r.top - pad) + "px";
      spot.style.width = (r.width + pad * 2) + "px";
      spot.style.height = (r.height + pad * 2) + "px";
      var th = tip.offsetHeight, below = r.bottom + pad + 12;
      tip.style.left = Math.max(12, Math.min(r.left + r.width / 2 - tw / 2, window.innerWidth - tw - 12)) + "px";
      tip.style.top = (below + th + 20 < window.innerHeight ? below : Math.max(12, r.top - pad - 12 - th)) + "px";
    } else {
      spot.hidden = true;
      tip.style.left = Math.max(12, (window.innerWidth - tw) / 2) + "px";
      tip.style.top = Math.max(60, (window.innerHeight - tip.offsetHeight) / 2) + "px";
    }
  }

  function show(i) {
    idx = Math.max(0, Math.min(i, steps.length - 1));
    target = currentTarget();
    elTitle.textContent = steps[idx].title;
    elBody.textContent = steps[idx].body;
    document.getElementById("ztour-extra").innerHTML = steps[idx].xpl || "";
    elProg.textContent = (idx + 1) + " / " + steps.length;
    btnPrev.disabled = idx === 0;
    btnNext.textContent = idx === steps.length - 1 ? btnNext.getAttribute("data-done") : btnNext.getAttribute("data-next");
    overlay.hidden = false;
    if (target) {
      target.scrollIntoView({ block: "center", behavior: "smooth" });
      setTimeout(place, 350);
    } else {
      place();
    }
  }

  function close(markDone) {
    overlay.hidden = true;
    if (markDone) {
      try { localStorage.setItem(STORE_KEY, "1"); } catch (e) {}
      // the tour is "seen" per account, so a new browser or phone does not
      // replay it: record it on the server too
      try {
        fetch("/api/tour/done", {method: "POST", credentials: "same-origin",
                                 headers: {"Content-Type": "application/json"}});
      } catch (e) {}
    }
  }

  // Remember the "Next" label; the "Done" label comes from data-done (server-rendered).
  btnNext.setAttribute("data-next", btnNext.textContent);

  btnNext.addEventListener("click", function () {
    if (idx >= steps.length - 1) close(true); else show(idx + 1);
  });
  btnPrev.addEventListener("click", function () { show(idx - 1); });
  btnSkip.addEventListener("click", function () { close(true); });
  document.addEventListener("keydown", function (e) {
    if (!overlay.hidden && e.key === "Escape") close(true);
  });
  window.addEventListener("resize", function () { if (!overlay.hidden) place(); });
  window.addEventListener("scroll", function () {
    if (!overlay.hidden && target) window.requestAnimationFrame(place);
  }, { passive: true });

  launch.addEventListener("click", function () { steps = allSteps; show(0); });

  // Auto-start once per group, only when there is something to point at.
  var seen = false, welcomed = false, deferred = false;
  var WELCOME_KEY = "z-tour-v1:welcomed";
  var DEFER_KEY = "z-tour-v1:defer";
  try {
    seen = !!(data && data.getAttribute("data-seen") === "1") || !!localStorage.getItem(STORE_KEY);
    welcomed = !!localStorage.getItem(WELCOME_KEY);
    deferred = !!localStorage.getItem(DEFER_KEY);
    if (deferred) localStorage.removeItem(DEFER_KEY); // consumed: next visit may auto-start
  } catch (e) {}
  // The welcome step shows once for the whole app; later page groups start at their own steps.
  var autoSteps = welcomed ? steps.filter(function (s) { return s.key !== "welcome"; }) : steps;
  if (!deferred && !seen && autoSteps.length > 0 && (welcomed || steps.length > 1)) {
    setTimeout(function () {
      steps = autoSteps;
      show(0);
      try { localStorage.setItem(WELCOME_KEY, "1"); } catch (e) {}
    }, 600);
  }
})();

/* hide the help button on mobile while scrolling down; show it again on scroll up */
(function(){var b=document.getElementById('ztour-launch');if(!b)return;var y=window.scrollY;
window.addEventListener('scroll',function(){var n=window.scrollY;if(Math.abs(n-y)<8)return;b.classList.toggle('zt-away',n>y&&n>120);y=n},{passive:true})})();

/* hide the help button while a form field has focus (it covered inputs on small screens) */
(function(){var b=document.getElementById('ztour-launch');if(!b)return;
function f(e){if(/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName))b.classList.add('zt-away')}
function o(){b.classList.remove('zt-away')}
document.addEventListener('focusin',f);document.addEventListener('focusout',o)})();

/* hide the help button whenever it would cover a control (buttons, links, fields)
   at any width: the floating "؟" must never sit on top of a button the user needs */
(function(){var b=document.getElementById('ztour-launch');if(!b||!document.elementsFromPoint)return;
var raf=0;
function overControl(){
  var r=b.getBoundingClientRect();if(!r.width)return false;
  var pts=[[r.left+r.width/2,r.top+r.height/2],[r.left+3,r.top+r.height/2],[r.right-3,r.top+r.height/2],[r.left+r.width/2,r.bottom-3]];
  for(var i=0;i<pts.length;i++){
    var stack=document.elementsFromPoint(pts[i][0],pts[i][1])||[];
    for(var j=0;j<stack.length;j++){
      var el=stack[j];if(el===b||b.contains(el))continue;
      var tag=el.tagName;
      if(tag==='BUTTON'||tag==='A'||tag==='INPUT'||tag==='SELECT'||tag==='TEXTAREA')return true;
      if(el.getAttribute&&el.getAttribute('role')==='button')return true;
      if(el.classList&&(el.classList.contains('btn')||el.classList.contains('z-btn')))return true;
      break; /* only the element directly under the button decides */
    }
  }
  return false;
}
function check(){raf=0;b.classList.toggle('zt-away',overControl())}
function queue(){if(!raf)raf=requestAnimationFrame(check)}
window.addEventListener('scroll',queue,{passive:true});
window.addEventListener('resize',queue);
window.addEventListener('load',queue);
setTimeout(queue,500);
})();
