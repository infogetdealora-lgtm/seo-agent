/* Item 40: right/left switch between the two landing case studies.
   Both cards stay in the DOM; the switch rotates which study leads and, in a
   single-column layout, scrolls the chosen card into view. */
(function () {
  var grid = document.querySelector('#case-study .cs-grid');
  if (!grid) return;
  var cards = Array.prototype.slice.call(grid.children);
  var total = cards.length;
  if (total < 2) return;
  var idx = 0;
  var counter = document.querySelector('#case-study .cs-count');
  var narrow = window.matchMedia('(max-width:1024px)');

  function label() {
    if (!counter) return;
    var ar = counter.querySelector('.ar'), en = counter.querySelector('.en');
    if (ar) ar.textContent = 'دراسة ' + (idx + 1) + ' من ' + total;
    if (en) en.textContent = 'Study ' + (idx + 1) + ' of ' + total;
  }

  /* scroll is only true when the reader asked for the switch. On load the page
     must stay where it is: scrolling here moved a phone 6,863px down the page
     before the visitor had touched anything. */
  function apply(scroll) {
    var seq = cards.slice(idx).concat(cards.slice(0, idx));
    seq.forEach(function (c) { grid.appendChild(c); });
    cards.forEach(function (c, i) { c.classList.toggle('cs-active', i === idx); });
    grid.classList.remove('cs-flip');
    void grid.offsetWidth;
    grid.classList.add('cs-flip');
    if (scroll && narrow.matches && cards[idx].scrollIntoView) {
      cards[idx].scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    label();
  }

  function step(dir) {
    idx = (idx + dir + total) % total;
    apply(true);
  }

  Array.prototype.forEach.call(document.querySelectorAll('#case-study .cs-nav'), function (b) {
    b.addEventListener('click', function () {
      var d = parseInt(b.getAttribute('data-cs-dir'), 10);
      step(d === -1 ? -1 : 1);
    });
  });

  document.addEventListener('keydown', function (e) {
    if (e.target && /input|textarea|select/i.test(e.target.tagName)) return;
    var sec = document.getElementById('case-study');
    if (!sec) return;
    var r = sec.getBoundingClientRect();
    if (r.bottom < 0 || r.top > window.innerHeight) return;
    if (e.key === 'ArrowRight') step(1);
    else if (e.key === 'ArrowLeft') step(-1);
  });

  apply(false);
})();
