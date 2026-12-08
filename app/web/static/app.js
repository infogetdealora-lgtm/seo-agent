/* Zuhoor UI: nav, dropdowns, small helpers. No deps. */
function brandHex(){try{var v=getComputedStyle(document.documentElement).getPropertyValue('--brand-700').trim();return v||'#14503C'}catch(e){return '#14503C'}}
(function () {
  "use strict";

  /* one light theme only (5 Dec): no theme toggle, no stored choice */
  document.addEventListener("DOMContentLoaded", function () {

    /* ---------- mobile nav (hamburger) ---------- */
    var burger = document.querySelector(".nav-burger");
    if (burger) {
      var topnav = burger.closest("nav");
      function setMenu(open) {
        topnav.classList.toggle("open", open);
        burger.setAttribute("aria-expanded", open ? "true" : "false");
      }
      burger.addEventListener("click", function (e) {
        e.stopPropagation();
        setMenu(!topnav.classList.contains("open"));
      });
      topnav.querySelectorAll(".nav-menu a").forEach(function (a) {
        a.addEventListener("click", function () { setMenu(false); });
      });
      document.addEventListener("click", function (e) {
        if (!topnav.contains(e.target)) setMenu(false);
      });
      // B3 (a11y): Escape closes the menu and puts focus back on the burger.
      document.addEventListener("keydown", function (e) {
        if (e.key !== "Escape" && e.key !== "Esc") return;
        if (!topnav.classList.contains("open")) return;
        setMenu(false);
        burger.focus();
      });
    }
  });

  /* ---------- icon dropdowns ---------- */
  var LETTERS = {
    platform: {
      auto: ["zi:grid", brandHex()], wordpress: ["W", "#21759b"],
      woocommerce: ["Woo", "#7f54b3"], salla: ["S", "#0d9488"],
      zid: ["Z", "#7c3aed"], shopify: ["Sh", "#5a8f3c"], generic: ["G", "#64748b"]
    },
    language: { ar: ["zi:globe", brandHex()], en: ["EN", "#1D4ED8"] }
  };

  function iconFor(kind, opt) {
    if (opt.dataset.icon) {
      var e = document.createElement("span");
      e.className = "zsel-ico zsel-flag";
      e.textContent = opt.dataset.icon;
      return e;
    }
    var map = LETTERS[kind] || {};
    var pair = map[opt.value] || ["zi:grid", brandHex()];
    var s = document.createElement("span");
    s.className = "zsel-ico";
    if (String(pair[0]).indexOf("zi:") === 0) {
      var ic = document.createElement("i");
      ic.className = "zi zi-" + pair[0].slice(3);
      s.appendChild(ic);
    } else {
      s.textContent = pair[0];
    }
    s.style.background = pair[1];
    return s;
  }

  function enhance(select) {
    var kind = select.dataset.zsel || "";
    var wrap = document.createElement("div");
    wrap.className = "zsel";
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "zsel-btn";
    btn.setAttribute("aria-haspopup", "listbox");
    btn.setAttribute("aria-expanded", "false");
    var list = document.createElement("div");
    list.className = "zsel-list";
    list.setAttribute("role", "listbox");
    list.hidden = true;

    function renderBtn() {
      btn.textContent = "";
      var opt = select.options[select.selectedIndex];
      if (opt) {
        btn.appendChild(iconFor(kind, opt));
        var t = document.createElement("span");
        t.className = "zsel-label";
        t.textContent = opt.text;
        btn.appendChild(t);
      }
      var chev = document.createElement("span");
      chev.className = "zsel-chev";
      var ci = document.createElement("i");
      ci.className = "zi zi-chevron";
      chev.appendChild(ci);
      btn.appendChild(chev);
    }

    function close() { list.hidden = true; btn.setAttribute("aria-expanded", "false"); }
    function open() {
      closeAll();
      list.hidden = false;
      btn.setAttribute("aria-expanded", "true");
      var sel = list.querySelector(".zsel-opt.selected");
      if (sel) sel.scrollIntoView({ block: "nearest" });
    }

    Array.prototype.forEach.call(select.options, function (opt) {
      var item = document.createElement("button");
      item.type = "button";
      item.className = "zsel-opt" + (opt.selected ? " selected" : "");
      item.setAttribute("role", "option");
      item.dataset.value = opt.value;
      item.appendChild(iconFor(kind, opt));
      var t = document.createElement("span");
      t.textContent = opt.text;
      item.appendChild(t);
      item.addEventListener("click", function () {
        select.value = opt.value;
        select.dispatchEvent(new Event("change", { bubbles: true }));
        list.querySelectorAll(".zsel-opt").forEach(function (o) {
          o.classList.toggle("selected", o.dataset.value === opt.value);
        });
        renderBtn();
        close();
        btn.focus();
      });
      list.appendChild(item);
    });

    btn.addEventListener("click", function () {
      list.hidden ? open() : close();
    });
    btn.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowDown" || ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (list.hidden) { open(); return; }
        var opts = Array.prototype.slice.call(list.querySelectorAll(".zsel-opt"));
        var i = opts.findIndex(function (o) { return o.classList.contains("selected"); });
        var next = opts[Math.min(opts.length - 1, (ev.key === "ArrowDown" ? i + 1 : i))];
        if (next && ev.key === "ArrowDown") next.click();
      } else if (ev.key === "Escape") { close(); }
    });

    wrap.appendChild(btn);
    wrap.appendChild(list);
    select.classList.add("zsel-native");
    select.parentNode.insertBefore(wrap, select);
    wrap.appendChild(select);
    renderBtn();
  }

  var enhanced = [];
  function closeAll() {
    enhanced.forEach(function (w) {
      var l = w.querySelector(".zsel-list");
      if (l) l.hidden = true;
      var b = w.querySelector(".zsel-btn");
      if (b) b.setAttribute("aria-expanded", "false");
    });
  }
  document.addEventListener("click", function (ev) {
    if (!ev.target.closest || !ev.target.closest(".zsel")) closeAll();
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") closeAll();
  });

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("select[data-zsel]").forEach(function (s) {
      enhance(s);
      enhanced.push(s.closest(".zsel"));
    });
  });
})();

/* Native validation bubbles use the browser language; show ours instead (AR/EN) and mark the field. */
(function () {
  "use strict";
  var M = {
    ar: { missing: "هذا الحقل مطلوب.", email: "اكتب بريدًا إلكترونيًا صحيحًا، مثل name@example.com.",
          url: "اكتب رابطًا صحيحًا يبدأ بـ https://", pattern: "الصيغة غير صحيحة." },
    en: { missing: "This field is required.", email: "Enter a valid email address, like name@example.com.",
          url: "Enter a valid link starting with https://", pattern: "The format is not valid." }
  };
  function lang() { return (document.documentElement.lang || "ar").slice(0, 2) === "en" ? "en" : "ar"; }
  document.addEventListener("invalid", function (ev) {
    var el = ev.target, m = M[lang()], v = el.validity;
    if (!v || v.customError || el.dataset.zCustomMsg === "off") return;
    var msg = "";
    if (v.valueMissing) msg = m.missing;
    else if (v.typeMismatch) msg = el.type === "email" ? m.email : el.type === "url" ? m.url : m.pattern;
    else if (v.patternMismatch) msg = m.pattern;
    if (msg) { el.setCustomValidity(msg); el.dataset.zMsg = "1"; }
    el.setAttribute("aria-invalid", "true");
  }, true);
  document.addEventListener("input", function (ev) {
    var el = ev.target;
    if (el && el.setCustomValidity && el.getAttribute("aria-invalid") === "true" && el.dataset.zMsg === "1") {
      el.setCustomValidity(""); el.dataset.zMsg = "";
      if (el.checkValidity()) el.setAttribute("aria-invalid", "false");
    }
  });
})();