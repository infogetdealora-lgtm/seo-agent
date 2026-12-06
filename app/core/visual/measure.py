"""What the browser measures on the rendered page. No judgments here.

One function, run inside the page at one viewport, that returns plain facts:
geometry, overflow state, the colours that actually painted each piece of
text, and the palette the site declares about itself. Every threshold lives
in checks.py, so the rules stay testable without a browser.

The measurements are deliberately raw: a fact is reported once, with the
element that carries it and the numbers behind it, and never guessed. When
something cannot be measured honestly (text over a photo, a background
gradient, an element hidden at this width) it is left out instead of being
approximated - a missing fact produces no finding, a wrong one produces a
false positive.
"""

MEASURE_JS = r"""
() => {
  const vw = window.innerWidth, vh = window.innerHeight;
  const MAX_TEXT = 500, MAX_EL = 4000;
  const out = {
    vw: vw, vh: vh,
    scrollWidth: Math.max(
      document.documentElement ? document.documentElement.scrollWidth : 0,
      document.body ? document.body.scrollWidth : 0),
    palette: { theme: null, vars: [] },
    els: [], texts: [], colorUse: {}
  };

  const px = (v) => { const n = parseFloat(v); return isFinite(n) ? n : 0; };
  const cs = (el) => getComputedStyle(el);

  const parseColor = (s) => {
    if (!s) return null;
    const raw = String(s).trim().toLowerCase();
    if (raw.charAt(0) === '#') {
      let h = raw.slice(1);
      if (h.length === 3) h = h.split('').map((c) => c + c).join('');
      if (h.length !== 6 && h.length !== 8) return null;
      const n = (i) => parseInt(h.slice(i, i + 2), 16);
      const v = [n(0), n(2), n(4)];
      if (v.some((x) => !isFinite(x))) return null;
      return { r: v[0], g: v[1], b: v[2], a: h.length === 8 ? n(6) / 255 : 1 };
    }
    const m = raw.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(',').map((x) => parseFloat(x));
    if (p.length < 3 || p.some((x) => !isFinite(x))) return null;
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const hex = (c) => '#' + [c.r, c.g, c.b].map((v) => {
    const n = Math.max(0, Math.min(255, Math.round(v)));
    return n.toString(16).padStart(2, '0');
  }).join('');
  const over = (top, bot) => ({
    r: top.r * top.a + bot.r * (1 - top.a),
    g: top.g * top.a + bot.g * (1 - top.a),
    b: top.b * top.a + bot.b * (1 - top.a),
    a: 1
  });

  // what actually painted behind this element, or null when a photo/gradient
  // sits in between (contrast cannot be computed honestly over those)
  const bgOf = (el) => {
    const stack = [];
    let node = el, guard = 0, img = false;
    while (node && node.nodeType === 1 && guard++ < 40) {
      const s = cs(node);
      if (s.backgroundImage && s.backgroundImage !== 'none') img = true;
      const c = parseColor(s.backgroundColor);
      if (c && c.a > 0) stack.push(c);
      if (c && c.a >= 0.999) break;
      node = node.parentElement;
    }
    if (img) return null;
    let base = { r: 255, g: 255, b: 255, a: 1 };
    for (let k = stack.length - 1; k >= 0; k--) base = over(stack[k], base);
    return base;
  };

  const selectorOf = (el) => {
    if (!el || el.nodeType !== 1) return '';
    if (el.id && /^[A-Za-z][\w-]*$/.test(el.id)) return '#' + el.id;
    const parts = [];
    let cur = el, depth = 0;
    while (cur && cur.nodeType === 1 && depth < 4) {
      let s = cur.tagName.toLowerCase();
      const cls = [...(cur.classList || [])].filter((c) => /^[A-Za-z_-][\w-]*$/.test(c));
      if (cls.length) s += '.' + cls.slice(0, 2).join('.');
      const p = cur.parentElement;
      if (p) {
        const same = [...p.children].filter((c) => c.tagName === cur.tagName);
        if (same.length > 1) s += ':nth-of-type(' + (same.indexOf(cur) + 1) + ')';
      }
      parts.unshift(s);
      if (cur.id) break;
      cur = cur.parentElement;
      depth++;
    }
    return parts.join(' > ');
  };

  const shown = (el) => {
    const s = cs(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    if (px(s.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width >= 2 && r.height >= 2;
  };

  // the palette the site declares: <meta name="theme-color"> and any brand-ish
  // custom property on :root. Nothing invented when the site declares none.
  const themeMeta = document.querySelector('meta[name="theme-color"]');
  if (themeMeta) {
    const c = parseColor(themeMeta.getAttribute('content') || '');
    if (c) out.palette.theme = hex(c);
  }
  // custom properties are not enumerable through the style object, so the
  // names come from the sheets themselves plus the usual suspects
  const BRANDISH = /(brand|primary|accent|main|corporate|theme)/i;
  const rootStyle = cs(document.documentElement);
  const varNames = new Set(['--brand-primary', '--primary', '--primary-color',
    '--brand', '--brand-color', '--color-primary', '--color-brand', '--accent',
    '--accent-color', '--main-color', '--theme-color', '--color-main']);
  try {
    const walk = (list) => {
      for (const r of list) {
        if (r.style) {
          for (let i = 0; i < r.style.length; i++) {
            const n = String(r.style[i]);
            if (n.indexOf('--') === 0 && BRANDISH.test(n)) varNames.add(n);
          }
        }
        if (r.cssRules) walk(r.cssRules);
      }
    };
    for (const sheet of document.styleSheets) {
      let rules = null;
      try { rules = sheet.cssRules; } catch (e) { continue; }   // cross-origin
      if (rules) walk(rules);
    }
  } catch (e) { /* a sheet we cannot read simply contributes nothing */ }
  for (const name of varNames) {
    const raw = rootStyle.getPropertyValue(name).trim();
    const c = parseColor(raw);
    if (c && c.a > 0.5) {
      const h = hex(c);
      if (out.palette.vars.indexOf(h) < 0) out.palette.vars.push(h);
    }
  }
  out.palette.vars = out.palette.vars.slice(0, 8);

  // Whether the element sits inside a horizontal scroller (a table a design
  // means to scroll) or under a transform (a carousel, a reveal animation).
  // Both put boxes off the viewport edge on purpose: geometry there is not a
  // layout defect, so the checks skip those elements instead of guessing.
  const flagCache = new Map();
  const flagsOf = (el) => {
    if (flagCache.has(el)) return flagCache.get(el);
    const s = cs(el);
    let out = {
      tf: !!(s.transform && s.transform !== 'none'),
      sc: (s.overflowX === 'auto' || s.overflowX === 'scroll')
    };
    const parent = el.parentElement;
    if (parent && parent !== document.documentElement) {
      const pf = flagsOf(parent);
      out = { tf: out.tf || pf.tf, sc: out.sc || pf.sc };
    }
    flagCache.set(el, out);
    return out;
  };

  const index = new Map();
  const note = (el) => {
    if (index.has(el)) return index.get(el);
    const i = out.els.length;
    index.set(el, i);
    out.els.push(null);
    return i;
  };

  const all = document.querySelectorAll('body *');
  for (let k = 0; k < all.length && out.els.length < MAX_EL; k++) {
    const el = all[k];
    if (!shown(el)) continue;
    const s = cs(el);
    const r = el.getBoundingClientRect();
    const pi = el.parentElement && index.has(el.parentElement)
      ? index.get(el.parentElement) : -1;
    out.els[note(el)] = {
      sel: selectorOf(el),
      tag: el.tagName.toLowerCase(),
      p: pi,
      r: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)],
      sw: el.scrollWidth, cw: el.clientWidth,
      sh: el.scrollHeight, ch: el.clientHeight,
      ox: s.overflowX, oy: s.overflowY,
      disp: s.display,
      wpx: /^\d+(\.\d+)?px$/.test(s.width) ? px(s.width) : null,
      ell: s.textOverflow === 'ellipsis',
      nowrap: s.whiteSpace === 'nowrap' || s.whiteSpace === 'pre',
      clamp: s.webkitLineClamp && s.webkitLineClamp !== 'none' ? s.webkitLineClamp : null,
      kids: el.children.length,
      scrollAnc: flagsOf(el).sc,
      transformed: flagsOf(el).tf
    };
  }

  // text: every element that paints words of its own (direct text nodes)
  const textNodes = document.querySelectorAll('body *');
  for (let k = 0; k < textNodes.length && out.texts.length < MAX_TEXT; k++) {
    const el = textNodes[k];
    let own = '';
    for (let n = 0; n < el.childNodes.length; n++) {
      const node = el.childNodes[n];
      if (node.nodeType === 3) own += node.nodeValue;
    }
    own = own.replace(/\s+/g, ' ').trim();
    if (!own || own.length < 2) continue;
    if (!shown(el)) continue;
    const s = cs(el);
    const bg = bgOf(el);
    const r = el.getBoundingClientRect();
    const color = parseColor(s.color);
    if (!color) continue;
    const painted = bg ? over(color, bg) : null;
    const link = el.closest('a');
    // "is this link told apart from the words around it" is only a real
    // question for a link inside a sentence, never for a menu or a button:
    // the surrounding text is what the reader compares it with
    let linkInline = false;
    let pcolor = null;
    if (el.tagName === 'A' && el.parentElement) {
      const p = el.parentElement;
      const ptag = p.tagName.toLowerCase();
      const ptxt = (p.textContent || '').replace(/\s+/g, ' ').trim();
      const atxt = (el.textContent || '').replace(/\s+/g, ' ').trim();
      const ownBg = parseColor(s.backgroundColor);
      linkInline = ['p', 'li', 'td', 'dd', 'blockquote', 'span', 'div'].indexOf(ptag) >= 0
        && ptxt.length > atxt.length + 3
        && s.display === 'inline'
        && (!ownBg || ownBg.a === 0)
        && !p.closest('nav, header, footer, [role="navigation"]');
      if (linkInline) {
        const pbg = bgOf(p);
        const pc = parseColor(cs(p).color);
        if (pbg && pc) pcolor = hex(over(pc, pbg));
      }
    }
    out.texts.push({
      sel: selectorOf(el),
      tag: el.tagName.toLowerCase(),
      text: own.slice(0, 80),
      fs: px(s.fontSize),
      fw: parseInt(s.fontWeight, 10) || 400,
      color: hex(painted || color),
      bg: bg ? hex(bg) : null,
      measurable: !!bg,
      link: linkInline,
      inLink: !!link,
      inButton: !!el.closest('button, [role="button"], input[type="submit"]'),
      deco: s.textDecorationLine || 'none',
      pcolor: pcolor,
      placeholder: false,
      area: Math.round(r.width * r.height),
      chars: own.length,
      clip: {
        sw: el.scrollWidth, cw: el.clientWidth,
        sh: el.scrollHeight, ch: el.clientHeight,
        ox: s.overflowX, oy: s.overflowY,
        ell: s.textOverflow === 'ellipsis',
        clamp: s.webkitLineClamp && s.webkitLineClamp !== 'none' ? s.webkitLineClamp : null,
        nowrap: s.whiteSpace === 'nowrap'
      }
    });
  }

  // placeholder text: its own colour, painted on the field's own background
  const fields = document.querySelectorAll('input[placeholder], textarea[placeholder]');
  for (let k = 0; k < fields.length && out.texts.length < MAX_TEXT; k++) {
    const el = fields[k];
    if (!shown(el)) continue;
    const ph = getComputedStyle(el, '::placeholder');
    const color = parseColor(ph.color);
    const bg = bgOf(el);
    if (!color || !bg) continue;
    out.texts.push({
      sel: selectorOf(el), tag: el.tagName.toLowerCase(),
      text: (el.getAttribute('placeholder') || '').slice(0, 80),
      fs: px(ph.fontSize || cs(el).fontSize), fw: parseInt(ph.fontWeight, 10) || 400,
      color: hex(over(color, bg)), bg: hex(bg), measurable: true,
      link: false, inLink: false, inButton: false, deco: 'none', pcolor: null,
      placeholder: true, area: 1, chars: 1, clip: null
    });
  }

  // how often each saturated colour is painted (text, fill, border)
  const bump = (c) => {
    if (!c || c.a < 0.5) return;
    const h = hex(c);
    out.colorUse[h] = (out.colorUse[h] || 0) + 1;
  };
  for (let k = 0; k < all.length && k < MAX_EL; k++) {
    const el = all[k];
    if (!shown(el)) continue;
    const s = cs(el);
    bump(parseColor(s.backgroundColor));
    bump(parseColor(s.color));
    if (s.borderTopWidth !== '0px') bump(parseColor(s.borderTopColor));
    if (s.borderBottomWidth !== '0px') bump(parseColor(s.borderBottomColor));
  }

  // containers that lay children out in rows: the grid family reads these
  out.rows = [];
  for (let k = 0; k < all.length && out.rows.length < 200; k++) {
    const el = all[k];
    const s = cs(el);
    if (s.display !== 'flex' && s.display !== 'grid') continue;
    const kids = [...el.children].filter(shown);
    if (kids.length < 4) continue;
    const boxes = kids.map((c) => {
      const r = c.getBoundingClientRect();
      return { x: Math.round(r.left), y: Math.round(r.top),
               w: Math.round(r.width), h: Math.round(r.height) };
    });
    out.rows.push({ sel: selectorOf(el), disp: s.display, kids: boxes });
  }
  // ---- accessibility facts (R257: WCAG 2.4.7 / 2.4.4 / 2.5.8) ----
  // Facts only: which element carries an indicator, what the link says, how
  // big the target is. Every threshold lives in checks.py.
  const FOCUSABLE = 'a[href], button, input:not([type="hidden"]), select, textarea, [tabindex]';
  const focusables = [];
  for (const el of document.querySelectorAll(FOCUSABLE)) {
    if (shown(el)) focusables.push(el);
  }
  out.a11y = { focusables: focusables.length, focus: [], links: [], targets: [] };

  // 2.4.7 Focus Visible: does the element look different once it has focus?
  // Asked at every viewport: a keyboard or switch device can drive a phone too,
  // and measuring it only on desktop would leave the finding unmeasured (and
  // silently "clean") on a crawl configured without a wide viewport.
  {
    const styleOf = (el) => {
      const s = cs(el);
      return [s.outlineStyle, s.outlineWidth, s.outlineColor, s.boxShadow,
              s.backgroundColor, s.borderTopColor, s.borderBottomColor,
              s.textDecorationLine, s.filter].join('|');
    };
    for (let k = 0; k < focusables.length && k < 40; k++) {
      const el = focusables[k];
      let before = '', after = '', s = null;
      try {
        el.blur && el.blur();
        before = styleOf(el);
        el.focus({ preventScroll: true });
        s = cs(el);
        after = styleOf(el);
      } catch (e) { continue; }
      const outline = s && s.outlineStyle !== 'none' && px(s.outlineWidth) >= 1;
      out.a11y.focus.push({
        sel: selectorOf(el),
        tag: el.tagName.toLowerCase(),
        text: (el.textContent || el.getAttribute('aria-label') || '')
          .replace(/\s+/g, ' ').trim().slice(0, 60),
        changed: before !== after,
        outline: !!outline,
        indicator: before !== after || !!outline
      });
    }
    try { if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); }
    catch (e) { /* nothing to blur */ }
  }

  // 2.4.4 Link Purpose: the words the link shows, and what else names it.
  for (const el of document.querySelectorAll('a[href]')) {
    if (!shown(el) || out.a11y.links.length >= 300) continue;
    const txt = (el.textContent || '').replace(/\s+/g, ' ').trim();
    const img = el.querySelector('img');
    const lp = el.parentElement;
    const lptxt = lp ? (lp.textContent || '').replace(/\s+/g, ' ').trim() : '';
    const inlineText = !!lp && lptxt.length > txt.length + 3
      && ['p', 'li', 'td', 'dd', 'blockquote', 'span', 'div'].indexOf(lp.tagName.toLowerCase()) >= 0;
    out.a11y.links.push({
      sel: selectorOf(el),
      inline: inlineText,
      text: txt.slice(0, 80),
      aria: (el.getAttribute('aria-label') || '').slice(0, 80),
      title: (el.getAttribute('title') || '').slice(0, 80),
      imgAlt: img ? (img.getAttribute('alt') || '').slice(0, 80) : null,
      chars: txt.length,
      href: (el.getAttribute('href') || '').slice(0, 120)
    });
  }

  // 2.5.8 Target Size (minimum): measured where the finger is, so phones only.
  if (vw <= 480) {
    const TAPPABLE = 'a[href], button, input:not([type="hidden"]), select, textarea, [role="button"], [onclick]';
    for (const el of document.querySelectorAll(TAPPABLE)) {
      if (!shown(el) || out.a11y.targets.length >= 400) continue;
      const r = el.getBoundingClientRect();
      const own = (el.textContent || '').replace(/\s+/g, ' ').trim();
      const p = el.parentElement;
      const ptxt = p ? (p.textContent || '').replace(/\s+/g, ' ').trim() : '';
      // a link inside a sentence is the standard exception: its size is the
      // words around it, not the box it happens to paint
      const inlineLink = el.tagName === 'A' && ptxt.length > own.length + 3
        && ['p', 'li', 'td', 'dd', 'blockquote'].indexOf((p ? p.tagName : '').toLowerCase()) >= 0;
      out.a11y.targets.push({
        sel: selectorOf(el),
        tag: el.tagName.toLowerCase(),
        text: own.slice(0, 50),
        w: Math.round(r.width),
        h: Math.round(r.height),
        inlineLink: inlineLink,
        _box: [r.left, r.top, r.width, r.height]
      });
    }
    // WCAG 2.5.8 spacing exception: if a 24px-diameter circle centred on this
    // target touches no other target, its size passes regardless.
    const R = 12;
    const boxes = out.a11y.targets.map((t) => t._box.slice());
    out.a11y.targets.forEach((t, i) => {
      const x = boxes[i][0], y = boxes[i][1], w = boxes[i][2], h = boxes[i][3];
      const cx = x + w / 2, cy = y + h / 2;
      let crowded = false;
      for (let j = 0; j < boxes.length; j++) {
        if (j === i) continue;
        const ox = boxes[j][0], oy = boxes[j][1];
        const ow = boxes[j][2], oh = boxes[j][3];
        const nx = Math.max(ox, Math.min(cx, ox + ow));
        const ny = Math.max(oy, Math.min(cy, oy + oh));
        if ((cx - nx) * (cx - nx) + (cy - ny) * (cy - ny) < R * R) { crowded = true; break; }
      }
      t.crowded = crowded;
      delete t._box;
    });
  }
  return out;
}
"""
