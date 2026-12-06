/* ظهور SEO quiz — shown while a crawl is running, next to the runner game.
  15 questions across 3 levels, 20s each, speed + streak bonuses, instant
  feedback with a one-line explanation. Progress survives a page refresh
  (localStorage per project). No dependencies. */
(function () {
  var root = document.getElementById('zquiz');
  if (!root) return;
  var L = (document.documentElement.lang || 'ar').toLowerCase().indexOf('en') === 0 ? 'en' : 'ar';
  var KEY = 'zquiz-' + (root.getAttribute('data-key') || 'p');
  var PER_Q = 20;

  var Q = [
    { l: 1, q: { ar: 'إيه أول حاجة محرك البحث بيعملها عشان يلاقي صفحتك؟', en: 'What is the first thing a search engine does to find your page?' },
      a: [{ ar: 'الزحف (Crawl)', en: 'Crawl it' }, { ar: 'يحسب الترتيب على طول', en: 'Rank it straight away' }, { ar: 'يبعتلك إيميل', en: 'Email you' }, { ar: 'يحذفها', en: 'Delete it' }], c: 0,
      e: { ar: 'الزحف هو أول خطوة: الروبوت بيمشي على اللينكات ويقرأ الصفحات، وبعدها بيفهرسها.', en: 'Crawling comes first: the bot follows links and reads pages, then indexes them.' } },
    { l: 1, q: { ar: 'ملف sitemap.xml بيعمل إيه؟', en: 'What does sitemap.xml do?' },
      a: [{ ar: 'بيقول لمحرك البحث إيه الصفحات المهمة عندك', en: 'Tells search engines which pages matter' }, { ar: 'بيسرّع الموقع', en: 'Speeds the site up' }, { ar: 'بيمنع الزحف', en: 'Blocks crawling' }, { ar: 'بيحفظ نسخة احتياطية', en: 'Backs the site up' }], c: 0,
      e: { ar: 'خريطة الموقع بتورّي محرك البحث صفحاتك ومواعيد تحديثها، فبتسرّع الاكتشاف.', en: 'A sitemap lists your pages and their update dates, so discovery is faster.' } },
    { l: 1, q: { ar: 'robots.txt بيمنع إيه بالتحديد؟', en: 'What exactly does robots.txt block?' },
      a: [{ ar: 'الزحف لمجموعات محددة من الصفحات', en: 'Crawling of specific page groups' }, { ar: 'الظهور في النتايج', en: 'Appearing in results' }, { ar: 'اللينكات الخارجية', en: 'Outbound links' }, { ar: 'سرعة الموقع', en: 'Site speed' }], c: 0,
      e: { ar: 'robots.txt بيتحكم في الزحف. عشان تمنع الظهور نفسه بتستخدم noindex.', en: 'robots.txt controls crawling. To keep a page out of the index you use noindex.' } },
    { l: 1, q: { ar: 'وسم canonical بيحل مشكلة إيه؟', en: 'Which problem does the canonical tag solve?' },
      a: [{ ar: 'المحتوى المكرر', en: 'Duplicate content' }, { ar: 'الصور الكبيرة', en: 'Large images' }, { ar: 'الأخطاء 500', en: '500 errors' }, { ar: 'الشهادة SSL', en: 'SSL certificates' }], c: 0,
      e: { ar: 'الـcanonical بيقول لمحرك البحث: النسخة الأصلية هي دي، والباقي نسخ منها.', en: 'Canonical says: this is the original version, the rest are copies of it.' } },
    { l: 1, q: { ar: 'الطول المناسب لعنوان الصفحة (title)؟', en: 'A good length for a page title?' },
      a: [{ ar: 'حوالي 50–60 حرف', en: 'About 50–60 characters' }, { ar: '150–200 حرف', en: '150–200 characters' }, { ar: '10 أحرف', en: '10 characters' }, { ar: 'مفيش حد أقصى', en: 'No limit at all' }], c: 0,
      e: { ar: 'بعد ~60 حرف العنوان بيتقطع في نتايج البحث، فالأهم يبقى في الأول.', en: 'Past roughly 60 characters the title gets cut in results, so lead with what matters.' } },

    { l: 2, q: { ar: 'الوصف (meta description) بيأثر على الترتيب؟', en: 'Does the meta description affect ranking?' },
      a: [{ ar: 'لأ، بس بيأثر على نسبة الضغط', en: 'No, but it affects click-through rate' }, { ar: 'أيوه، عامل ترتيب أساسي', en: 'Yes, it is a core ranking factor' }, { ar: 'أيوه في الموبايل بس', en: 'Yes, on mobile only' }, { ar: 'لأ ومالوش أي فايدة', en: 'No, and it is useless' }], c: 0,
      e: { ar: 'جوجل مش بيستخدمه كعامل ترتيب مباشر، لكن بيحدد إذا كان الناس هتدوس ولا لأ.', en: 'Google does not use it as a direct ranking factor, but it decides whether people click.' } },
    { l: 2, q: { ar: 'كام عنوان H1 المفروض يكون في الصفحة؟', en: 'How many H1 headings should a page have?' },
      a: [{ ar: 'واحد', en: 'One' }, { ar: 'خمسة', en: 'Five' }, { ar: 'على الأقل عشرة', en: 'At least ten' }, { ar: 'مفيش H1 خالص', en: 'None at all' }], c: 0,
      e: { ar: 'H1 واحد بيوضّح موضوع الصفحة. الباقي بيبقى H2/H3 للتفريعات.', en: 'One H1 states the page topic. Sub-sections use H2 and H3.' } },
    { l: 2, q: { ar: 'Core Web Vitals بيقيس إيه؟', en: 'What do Core Web Vitals measure?' },
      a: [{ ar: 'تجربة المستخدم وسرعة التحميل', en: 'User experience and loading speed' }, { ar: 'عدد الكلمات', en: 'Word count' }, { ar: 'عدد اللينكات الخارجية', en: 'Number of outbound links' }, { ar: 'عمر الدومين', en: 'Domain age' }], c: 0,
      e: { ar: 'بتقيس سرعة الاستجابة والاستقرار البصري وسرعة ظهور أكبر عنصر.', en: 'They measure responsiveness, visual stability, and how fast the main element appears.' } },
    { l: 2, q: { ar: 'أقوى لينك خارجي هو اللي جاي من إيه؟', en: 'Which backlink carries the most weight?' },
      a: [{ ar: 'موقع موثوق وموضوعه قريب من موضوعك', en: 'A trusted site whose topic is close to yours' }, { ar: 'أي موقع بيقبل لينكات مدفوعة', en: 'Any site that sells paid links' }, { ar: 'مزرعة لينكات', en: 'A link farm' }, { ar: 'تعليق سبام', en: 'A spam comment' }], c: 0,
      e: { ar: 'الصلة والثقة هما اللي بيدوا الوزن. اللينكات المدفوعة والسبام بتضر.', en: 'Relevance and trust carry the weight. Paid links and spam hurt.' } },
    { l: 2, q: { ar: 'صفحة اتنقلت لعنوان جديد — إيه الصح؟', en: 'A page moved to a new URL — what is right?' },
      a: [{ ar: 'تحويل 301 من القديم للجديد', en: 'A 301 redirect from the old URL to the new one' }, { ar: 'صفحة 404', en: 'A 404 page' }, { ar: 'تسيب الاتنين شغالين بنفس المحتوى', en: 'Leave both live with the same content' }, { ar: 'تحذف القديم بدون تحويل', en: 'Delete the old one with no redirect' }], c: 0,
      e: { ar: 'الـ301 بينقل قوة الصفحة القديمة للجديدة. الـ404 بيضيّعها.', en: 'A 301 passes the old page strength to the new one. A 404 throws it away.' } },

    { l: 3, q: { ar: 'hreflang بيعمل إيه؟', en: 'What does hreflang do?' },
      a: [{ ar: 'بيحدد النسخة اللغوية أو الإقليمية المناسبة لكل زائر', en: 'Points each visitor to the right language or region version' }, { ar: 'بيترجم الصفحة أوتوماتيك', en: 'Auto-translates the page' }, { ar: 'بيمنع الزحف للنسخ التانية', en: 'Blocks crawling of other versions' }, { ar: 'بيحسّن السرعة', en: 'Improves speed' }], c: 0,
      e: { ar: 'الـhreflang مش بيترجم حاجة — هو بس بيقول لمحرك البحث أي نسخة يعرضها لأي جمهور.', en: 'hreflang translates nothing. It tells the search engine which version to serve which audience.' } },
    { l: 3, q: { ar: 'وسم noindex بيعمل إيه؟', en: 'What does a noindex tag do?' },
      a: [{ ar: 'بيمنع الصفحة من الظهور في نتايج البحث', en: 'Keeps the page out of search results' }, { ar: 'بيمنع الزحف للصفحة', en: 'Blocks crawling of the page' }, { ar: 'بيحذف الصفحة من السيرفر', en: 'Deletes the page from the server' }, { ar: 'بيحوّل الزوار لصفحة تانية', en: 'Redirects visitors elsewhere' }], c: 0,
      e: { ar: 'noindex بيمنع الفهرسة مش الزحف. لو عايز تمنع الزحف ده robots.txt.', en: 'noindex blocks indexing, not crawling. To block crawling you use robots.txt.' } },
    { l: 3, q: { ar: 'LCP معناه إيه؟', en: 'What does LCP mean?' },
      a: [{ ar: 'وقت ظهور أكبر عنصر مرئي في الشاشة', en: 'How long the largest visible element takes to appear' }, { ar: 'عدد مرات الضغط', en: 'Click count' }, { ar: 'حجم الصفحة بالكيلوبايت', en: 'Page size in kilobytes' }, { ar: 'عدد الروابط الداخلية', en: 'Number of internal links' }], c: 0,
      e: { ar: 'LCP = Largest Contentful Paint، وده اللي المستخدم بيحس بيه كـ«الصفحة فتحت».', en: 'LCP is Largest Contentful Paint: the moment the page feels loaded to a user.' } },
    { l: 3, q: { ar: 'الصور من غير alt بتضيّع إيه؟', en: 'What do images without alt text lose?' },
      a: [{ ar: 'فرصة ظهور في بحث الصور وسياق للصفحة', en: 'A shot at image search and context for the page' }, { ar: 'سرعة الموقع', en: 'Site speed' }, { ar: 'الأمان', en: 'Security' }, { ar: 'مفيش أي خسارة', en: 'Nothing at all' }], c: 0,
      e: { ar: 'الـalt بيوصف الصورة لمحرك البحث ولقارئ الشاشة، فبيخدم الاتنين.', en: 'Alt describes the image to search engines and to screen readers, serving both.' } },
    { l: 3, q: { ar: 'Google Search Console بيديك إيه مش موجود في Analytics؟', en: 'What does Search Console give you that Analytics does not?' },
      a: [{ ar: 'الكلمات اللي ظهرت بيها فعلاً مع نسبة الظهور والضغط', en: 'The queries you actually appeared for, with impressions and clicks' }, { ar: 'عدد الزوار الجدد', en: 'New visitor counts' }, { ar: 'مصادر الترافيك المدفوع', en: 'Paid traffic sources' }, { ar: 'مدة الجلسة', en: 'Session duration' }], c: 0,
      e: { ar: 'Search Console بيانات جوجل الحقيقية عن الظهور والكليكات لكل كلمة — Analytics مش بيشوفها.', en: 'Search Console holds Google’s own impression and click data per query, which Analytics cannot see.' } }
  ];

  var TXT = {
    title: { ar: '🎯 كويز السيو', en: '🎯 SEO quiz' },
    sub: { ar: '15 سؤال على 3 مستويات — جاوب بسرعة، السلسلة بتزود النقاط', en: '15 questions across 3 levels — answer fast, streaks add points' },
    start: { ar: 'ابدأ الكويز', en: 'Start the quiz' },
    level: { ar: 'المستوى', en: 'Level' },
    of: { ar: 'من', en: 'of' },
    score: { ar: 'النقاط', en: 'Score' },
    streak: { ar: 'سلسلة', en: 'Streak' },
    next: { ar: 'السؤال اللي بعده', en: 'Next question' },
    again: { ar: 'العب تاني', en: 'Play again' },
    right: { ar: 'إجابة صح ✅', en: 'Correct ✅' },
    wrong: { ar: 'إجابة غلط ❌', en: 'Not quite ❌' },
    timeup: { ar: 'الوقت خلص ⏰', en: 'Time up ⏰' },
    done: { ar: 'خلصت! نتيجتك', en: 'Done! Your score' },
    saved: { ar: 'نقاطك محفوظة حتى لو الصفحة عملت ريفريش', en: 'Your progress survives a refresh' },
    best: { ar: 'أفضل نتيجة', en: 'Best' }
  };
  function t(k) { return TXT[k][L]; }
  function qq(o) { return o[L]; }

  var st = load();
  function load() {
    try {
      var s = JSON.parse(localStorage.getItem(KEY) || 'null');
      if (s && typeof s.i === 'number' && s.i >= 0 && s.i <= Q.length) return s;
    } catch (e) {}
    return { i: 0, score: 0, streak: 0, best: 0, started: false, done: false };
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) {} }

  /* Every authored question lists the right answer first (c: 0). The options
     are shuffled here, per question and per session, and the correct slot is
     read back after the shuffle (Ahmed, 2026-12-06: «الإجابة الصح دايمًا أول
     اختيار»). Nothing about the order is baked into the data. */
  function order(n) {
    var a = [];
    for (var i = 0; i < n; i++) a.push(i);
    for (var j = a.length - 1; j > 0; j--) {
      var k = Math.floor(Math.random() * (j + 1));
      var t = a[j]; a[j] = a[k]; a[k] = t;
    }
    return a;
  }

  function el(tag, cls, txt) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (txt != null) e.textContent = txt;
    return e;
  }

  function shell() {
    root.innerHTML = '';
    var head = el('div', 'zq-head');
    head.appendChild(el('div', 'zq-title', t('title')));
    var meta = el('div', 'zq-meta');
    meta.id = 'zqMeta';
    head.appendChild(meta);
    root.appendChild(head);
    root.appendChild(el('div', 'zq-sub', t('sub')));
    var body = el('div', 'zq-body');
    body.id = 'zqBody';
    root.appendChild(body);
    return body;
  }

  function renderMeta() {
    var m = document.getElementById('zqMeta');
    if (!m) return;
    m.innerHTML = '';
    m.appendChild(el('span', 'zq-pill', t('score') + ': ' + st.score));
    m.appendChild(el('span', 'zq-pill', t('streak') + ': ' + st.streak));
    if (st.best) m.appendChild(el('span', 'zq-pill zq-best', t('best') + ': ' + st.best));
  }

  function renderStart(body) {
    renderMeta();
    body.innerHTML = '';
    body.appendChild(el('p', 'zq-intro', t('saved')));
    var b = el('button', 'btn primary zq-start', t('start'));
    b.type = 'button';
    b.onclick = function () {
      st.started = true; st.i = 0; st.score = 0; st.streak = 0; st.done = false;
      save(); render();
    };
    body.appendChild(b);
  }

  function renderQuestion(body) {
    renderMeta();
    body.innerHTML = '';
    var item = Q[st.i];
    var ord = order(item.a.length);       // option i on screen is item.a[ord[i]]
    var correctAt = ord.indexOf(item.c);
    var top = el('div', 'zq-top');
    top.appendChild(el('span', 'zq-level', t('level') + ' ' + item.l + ' / 3'));
    top.appendChild(el('span', 'zq-count', (st.i + 1) + ' ' + t('of') + ' ' + Q.length));
    body.appendChild(top);
    var bar = el('div', 'zq-timer');
    var fill = el('i');
    bar.appendChild(fill);
    body.appendChild(bar);
    body.appendChild(el('h4', 'zq-q', qq(item.q)));
    var opts = el('div', 'zq-opts');
    body.appendChild(opts);
    var answered = false;
    var deadline = Date.now() + PER_Q * 1000;
    var tick = null;

    function finish(pick) {
      if (answered) return;
      answered = true;
      clearInterval(tick);
      var ok = pick === correctAt;
      if (ok) {
        var left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
        st.streak += 1;
        st.score += 100 + left * 3 + (st.streak - 1) * 25;
      } else {
        st.streak = 0;
      }
      if (st.score > st.best) st.best = st.score;
      save();
      Array.prototype.forEach.call(opts.children, function (b, idx) {
        b.disabled = true;
        if (idx === correctAt) b.classList.add('ok');
        if (idx === pick && !ok) b.classList.add('no');
      });
      var fb = el('div', 'zq-fb ' + (ok ? 'good' : 'bad'));
      fb.appendChild(el('b', null, pick == null ? t('timeup') : (ok ? t('right') : t('wrong'))));
      fb.appendChild(el('div', 'zq-exp', qq(item.e)));
      body.appendChild(fb);
      var nxt = el('button', 'btn primary zq-next', st.i + 1 >= Q.length ? t('done') : t('next'));
      nxt.type = 'button';
      nxt.onclick = function () {
        st.i += 1;
        if (st.i >= Q.length) st.done = true;
        save();
        render();
      };
      body.appendChild(nxt);
      renderMeta();
    }

    ord.forEach(function (src, idx) {
      var b = el('button', 'zq-opt', qq(item.a[src]));
      b.type = 'button';
      b.onclick = function () { finish(idx); };
      opts.appendChild(b);
    });

    tick = setInterval(function () {
      var ms = deadline - Date.now();
      var pct = Math.max(0, Math.min(100, (ms / (PER_Q * 1000)) * 100));
      fill.style.width = pct + '%';
      fill.className = pct < 30 ? 'low' : '';
      if (ms <= 0) finish(null);
    }, 200);
  }

  function renderDone(body) {
    renderMeta();
    body.innerHTML = '';
    var box = el('div', 'zq-done');
    box.appendChild(el('div', 'zq-final', t('done') + ': ' + st.score));
    var b = el('button', 'btn primary zq-start', t('again'));
    b.type = 'button';
    b.onclick = function () {
      st.i = 0; st.score = 0; st.streak = 0; st.done = false; st.started = true;
      save(); render();
    };
    box.appendChild(b);
    body.appendChild(box);
  }

  function render() {
    var body = shell();
    if (!st.started) return renderStart(body);
    if (st.done || st.i >= Q.length) return renderDone(body);
    return renderQuestion(body);
  }
  render();
})();
