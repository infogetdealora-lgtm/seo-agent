/* Landing motion: reveal on scroll with stagger, card spotlight follows the pointer.
   No dependencies. Does nothing when the user prefers reduced motion. */
(function(){
  var d=document,root=d.documentElement;
  if(window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches)return;
  if(!('IntersectionObserver' in window))return;
  var sel='section.wrap > h2, section.wrap > .sub, .card, .step, .stat, .zs-row, .zs-self, .cmp, details.faq, .plan, .persona, .foot-cta .btn';
  var els=[].slice.call(d.querySelectorAll(sel)).filter(function(e){return !e.closest('.hero')});
  if(!els.length)return;
  root.classList.add('fx');
  var io=new IntersectionObserver(function(en){
    en.forEach(function(x){if(x.isIntersecting){x.target.classList.add('in');io.unobserve(x.target)}});
  },{rootMargin:'0px 0px -8% 0px',threshold:.08});
  els.forEach(function(e){
    var sibs=e.parentElement?[].indexOf.call(e.parentElement.children,e):0;
    e.style.setProperty('--d',Math.min(sibs%6,5)*70+'ms');
    e.classList.add('rv');io.observe(e);
  });
  // safety: never leave content hidden
  setTimeout(function(){els.forEach(function(e){e.classList.add('in')})},6000);
  d.addEventListener('pointermove',function(ev){
    var c=ev.target.closest&&ev.target.closest('.card');if(!c)return;
    var r=c.getBoundingClientRect();
    c.style.setProperty('--mx',(ev.clientX-r.left)+'px');c.style.setProperty('--my',(ev.clientY-r.top)+'px');
  },{passive:true});
})();

/* 3D tilt: cards lean towards the pointer, 6deg at most, perspective 900.
   Off on touch devices and under reduced motion. */
(function () {
  if (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (window.matchMedia && matchMedia('(hover: none)').matches) return;
  var MAX = 6, cards = [].slice.call(document.querySelectorAll('.card, .plan-card'));
  cards.forEach(function (card) {
    card.addEventListener('mousemove', function (ev) {
      var r = card.getBoundingClientRect();
      var dx = (ev.clientX - r.left) / r.width - 0.5;
      var dy = (ev.clientY - r.top) / r.height - 0.5;
      card.style.transform = 'perspective(900px) rotateX(' + (-dy * MAX).toFixed(2) +
        'deg) rotateY(' + (dx * MAX).toFixed(2) + 'deg)';
      card.style.transition = 'transform .08s linear';
    });
    card.addEventListener('mouseleave', function () {
      card.style.transition = 'transform .3s ease';
      card.style.transform = '';
    });
  });
})();

/* loading state for the hero scan form: the button shows a spinner and blocks
   a second submit, so a slow scan never looks dead. */
(function () {
  var f = document.querySelector('.hero-scan');
  if (!f || !f.tagName || f.tagName.toLowerCase() !== 'form') {
    f = document.querySelector('form.hero-scan') || document.querySelector('.hero form');
  }
  if (!f) return;
  f.addEventListener('submit', function () {
    var btn = f.querySelector('button[type="submit"], .btn[type="submit"], button');
    if (!btn || btn.classList.contains('is-loading')) return;
    btn.classList.add('is-loading');
    btn.setAttribute('aria-busy', 'true');
  });
})();
