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
