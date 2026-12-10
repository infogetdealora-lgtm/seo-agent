// Runs app/web/static/crawl-live.js against a tiny DOM: a server-drawn row with
// NO count cell (what project.html draws for a check with n=0). Every row must
// still move off the hourglass, and the header card must follow the poll.
const fs = require('fs');
function el(attrs) {
  const e = {attrs: Object.assign({}, attrs), children: [], style: {}, textContent: '', className: '', _q: {}};
  e.getAttribute = k => (k in e.attrs ? e.attrs[k] : null);
  e.setAttribute = (k, v) => { e.attrs[k] = String(v); };
  e.querySelector = s => e._q[s] || null;
  e.appendChild = c => { e.children.push(c); return c; };
  return e;
}
function row(id, withN) {
  const r = el({'data-cid': id}); r.className = 'cl-item pending';
  r._q['.cl-ic'] = el(); r._q['.cl-t'] = el();
  if (withN) r._q['.cl-n'] = el();
  return r;
}
const ids = ['a', 'b', 'c', 'd'];
const rows = ids.map(i => row(i, false));
const box = el({'data-pid': '21', 'data-l-sum': '{d}/{t}', 'data-l-done': 'done', 'data-l-failed': 'failed',
  'data-l-issues': '{n} issues', 'data-l-pages': 'pages', 'data-l-st-done': 'DONE', 'data-l-st-claimed': 'CLAIMED'});
const list = el(); list.children = rows;
const byId = {'crawl-live': box, 'cl-list': list, 'cl-last-st': el(), 'cl-last-ic': el(), 'cl-last-pages': el(),
  'cl-sum': el(), 'cl-phase': el(), 'cl-fill': el()};
global.document = {getElementById: i => byId[i] || null, createElement: () => { const e = el(); e.innerHTML = '';
  e.querySelector = s => { e._q[s] = e._q[s] || el(); return e._q[s]; }; return e; }};
let payload = null;
global.fetch = () => Promise.resolve({json: () => Promise.resolve(payload)});
global.window = {console};
let timers = [];
global.setTimeout = (f) => { timers.push(f); return 0; };
eval(fs.readFileSync('app/web/static/crawl-live.js', 'utf8'));
const run = async (p) => { payload = p; const f = timers.shift(); f(); await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r)); };
(async () => {
  await run({status: 'running', pct: 50, done: 2, checks_total: 4, checks_done: 2,
    checks: [{id: 'a', title: 'A', state: 'done', n: 0}, {id: 'b', title: 'B', state: 'done', n: 2},
             {id: 'c', title: 'C', state: 'running', n: 0}, {id: 'd', title: 'D', state: 'pending', n: 0}]});
  const s1 = rows.map(r => r.className);
  await run({status: 'done', pct: 100, done: 6,
    checks: ids.map(i => ({id: i, title: i, state: 'done', n: 0}))});
  const s2 = rows.map(r => r.className);
  const out = {s1, s2, state: box.getAttribute('data-state'), st: byId['cl-last-st'].textContent,
               pages: byId['cl-last-pages'].textContent, ic: byId['cl-last-ic'].textContent};
  console.log(JSON.stringify(out));
})();
