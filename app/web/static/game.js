/* ظهور Runner — crawl-waiting game mount.
   Embeds the Bunny Runner game (MIT, omsingh02 — see /static/runner/LICENSE.bunny-runner)
   reskinned Zuhoor purple/gold, fullscreen on demand, and polls the crawl so the
   page reloads once when the run finishes (replaces the old meta refresh). */
(function(){
  var root=document.getElementById('zrun');
  if(!root)return;
  var L=(document.documentElement.lang||'ar').toLowerCase().indexOf('en')===0?'en':'ar';
  var T={
    title:{ar:"عدّاء ظهور",en:"Zuhoor Runner"},
    sub:{ar:"الفحص شغال — اجري واتخطى العوائق واجمع النجوم لحد ما يخلص",en:"The crawl is running — jump the obstacles and grab the stars until it finishes"},
    fs:{ar:"⛶ ملء الشاشة",en:"⛶ Fullscreen"},
    crawlDone:{ar:"الفحص خلص! بنحدّث النتايج…",en:"Crawl finished! Refreshing results…"}
  };
  function t(k){return T[k][L]}

  root.innerHTML='<div class="zr-head"><div class="zr-title">🏃 '+t('title')+'</div>'
    +'<button type="button" class="zr-fsbtn">'+t('fs')+'</button></div>'
    +'<div class="zr-sub">'+t('sub')+'</div>'
    +'<div class="zr-stage"><iframe class="zr-frame" src="/static/runner/index.html?lang='+L+'" title="'+t('title')+'" allow="autoplay; fullscreen"></iframe>'
    +'<button type="button" class="zr-exit">✕</button></div>';
  var stage=root.querySelector('.zr-stage'),fsBtn=root.querySelector('.zr-fsbtn'),exitBtn=root.querySelector('.zr-exit');

  var fsParent=null,fsNext=null;
  function enterFs(){
    if(!fsParent){fsParent=stage.parentNode;fsNext=stage.nextSibling;
      document.body.appendChild(stage)}
    stage.classList.add('zr-fs');document.body.classList.add('zr-lock');
    try{if(stage.requestFullscreen)stage.requestFullscreen().catch(function(){})}catch(e){}
  }
  function exitFs(){
    try{if(document.fullscreenElement)document.exitFullscreen().catch(function(){})}catch(e){}
    stage.classList.remove('zr-fs');document.body.classList.remove('zr-lock');
    if(fsParent){fsParent.insertBefore(stage,fsNext);fsParent=null;fsNext=null}
  }
  fsBtn.onclick=enterFs;
  exitBtn.onclick=exitFs;
  document.addEventListener('keydown',function(e){
    if(e.code==='Escape'&&stage.classList.contains('zr-fs'))exitFs();
  });

  /* ---------- crawl progress poller (replaces meta refresh) ---------- */
  var doneRe=false;
  setInterval(function(){
    fetch(location.pathname+'/status',{credentials:'same-origin'}).then(function(r){return r.json()}).then(function(st){
      if(st.status==='done'||st.status==='failed'){
        if(doneRe)return;doneRe=true;
        var note=document.createElement('div');
        note.className='zr-done';
        note.textContent='✅ '+t('crawlDone');
        stage.appendChild(note);
        setTimeout(function(){location.reload()},1600);
        return;
      }
      if(typeof st.pct!=='number')return;
      var bar=document.querySelector('.progress-wrap div[style*=linear-gradient]');
      if(bar)bar.style.width=st.pct+'%';
      var lbl=document.querySelector('.progress-wrap b');
      if(lbl&&lbl.parentElement)lbl.parentElement.innerHTML='<b>'+st.pct+'%</b> · '+st.done+'/'+st.cap+' ';
      if(st.phase_text){var mu=document.querySelector('.progress-wrap .muted');if(mu)mu.textContent=st.phase_text;}
    }).catch(function(){});
  },5000);
})();
