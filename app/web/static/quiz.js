/* ظهور Quiz — crawl-waiting game. Survives the page's 15s meta-refresh via localStorage. */
(function(){
  var root=document.getElementById('zquiz');
  if(!root||!window.ZQUIZ_QUESTIONS)return;
  var KEY=root.getAttribute('data-key')||'zquiz';
  var L=(document.documentElement.lang||'ar').indexOf('ar')===0?'ar':'ar'; // default ar; en below
  if((document.documentElement.lang||'').toLowerCase().indexOf('en')===0)L='en';
  var RTL=document.documentElement.dir==='rtl';
  var T={
    title:{ar:"كويز السيو",en:"SEO Quiz"},
    sub:{ar:"الفحص شغال — العب واتعلم لحد ما يخلص",en:"The crawl is running — play and learn until it finishes"},
    level:{ar:"مستوى",en:"Level"},
    score:{ar:"النقاط",en:"Score"},
    streak:{ar:"سلسلة",en:"Streak"},
    next:{ar:"السؤال التالي",en:"Next question"},
    correct:{ar:"إجابة صحيحة!",en:"Correct!"},
    wrong:{ar:"لأ، الصح هو:",en:"Nope, the right answer is:"},
    timeout:{ar:"الوقت خلص! الصح هو:",en:"Time's up! The right answer is:"},
    done:{ar:"خلصت اللعبة!",en:"Game over!"},
    rank1:{ar:"بطل السيو 🏆",en:"SEO Champion 🏆"},
    rank2:{ar:"محترف صاعد ⭐",en:"Rising Pro ⭐"},
    rank3:{ar:"بداية كويسة — كمّل تعلّم 💪",en:"Good start — keep learning 💪"},
    again:{ar:"العب تاني",en:"Play again"},
    share:{ar:"شارك نتيجتك",en:"Share your score"},
    copied:{ar:"اتنسخت!",en:"Copied!"},
    best:{ar:"أطول سلسلة",en:"Best streak"},
    q_of:{ar:"سؤال",en:"Question"},
    of:{ar:"من",en:"of"},
    mute:{ar:"كتم الصوت",en:"Mute"},
    unmute:{ar:"تشغيل الصوت",en:"Unmute"},
    shareTxt:function(s,n){return L==='ar'?("جبت "+s+" نقطة في كويز السيو من ظهور! جاوبت "+n+" سؤال صح. جرّب نفسك: "):("I scored "+s+" in the Zuhoor SEO quiz! "+n+" correct answers. Try it: ")}
  };
  function t(k){return T[k][L]}
  var QS=window.ZQUIZ_QUESTIONS, LVL_TIME={1:15,2:12,3:10};
  /* build shuffled game order: per level, keep level order 1→3 */
  function freshOrder(){var o=[];[1,2,3].forEach(function(l){var idx=QS.map(function(q,i){return q.lvl===l?i:-1}).filter(function(i){return i>=0});
    for(var i=idx.length-1;i>0;i--){var j=Math.floor(Math.random()*(i+1));var tmp=idx[i];idx[i]=idx[j];idx[j]=tmp;}o=o.concat(idx)});return o}
  var S; /* state */
  try{S=JSON.parse(localStorage.getItem(KEY)||'null')}catch(e){S=null}
  if(!S||!S.order||!S.order.length){S={order:freshOrder(),idx:0,score:0,streak:0,best:0,correct:0,phase:'q',deadline:0,muted:false}}
  function save(){try{localStorage.setItem(KEY,JSON.stringify(S))}catch(e){}}
  /* ---- sound (WebAudio, no assets) ---- */
  var AC=null;
  function ac(){if(!AC){try{AC=new (window.AudioContext||window.webkitAudioContext)()}catch(e){}}return AC}
  function tone(f,d,type,g,when){if(S.muted)return;var c=ac();if(!c)return;var o=c.createOscillator(),v=c.createGain();
    o.type=type||'sine';o.frequency.value=f;v.gain.value=0.0001;var t0=c.currentTime+(when||0);
    v.gain.setValueAtTime(0.0001,t0);v.gain.exponentialRampToValueAtTime(g||0.12,t0+0.015);v.gain.exponentialRampToValueAtTime(0.0001,t0+d);
    o.connect(v);v.connect(c.destination);o.start(t0);o.stop(t0+d+0.05)}
  function sndRight(){tone(620,.12,'sine',.12);tone(880,.16,'sine',.12,.09)}
  function sndWrong(){tone(200,.22,'sawtooth',.07)}
  function sndLevel(){[523,659,784,1046].forEach(function(f,i){tone(f,.14,'triangle',.1,i*0.08)})}
  function sndTick(){tone(1100,.05,'square',.03)}
  /* ---- render ---- */
  var timer=null;
  function curQ(){return QS[S.order[S.idx]]}
  function lvl(){return curQ().lvl}
  function render(){
    clearInterval(timer);
    if(S.phase==='end')return renderEnd();
    var q=curQ(),lv=lvl(),total=S.order.length;
    var html='<div class="zq-head"><div class="zq-title">🎯 '+t('title')+'</div>'
      +'<button type="button" class="zq-mute" aria-label="'+(S.muted?t('unmute'):t('mute'))+'">'+(S.muted?'🔇':'🔊')+'</button></div>'
      +'<div class="zq-sub">'+t('sub')+'</div>'
      +'<div class="zq-hud">'
      +'<span class="zq-chip">'+t('level')+' '+lv+'</span>'
      +'<span class="zq-chip gold">⭐ <b>'+S.score+'</b></span>'
      +(S.streak>1?'<span class="zq-chip fire">🔥 '+S.streak+'</span>':'')
      +'<span class="zq-chip dim">'+t('q_of')+' '+(S.idx+1)+' '+t('of')+' '+total+'</span>'
      +'</div>'
      +'<div class="zq-timer"><div class="zq-timer-fill"></div></div>'
      +'<div class="zq-q">'+q.q[L]+'</div>'
      +'<div class="zq-opts">'
      +q.c.map(function(c,i){return '<button type="button" class="zq-opt" data-i="'+i+'"><span class="zq-letter">'+'ABCD'[i]+'</span>'+c[L]+'</button>'}).join('')
      +'</div><div class="zq-fb"></div>';
    root.innerHTML=html;
    root.querySelector('.zq-mute').onclick=function(){S.muted=!S.muted;save();this.textContent=S.muted?'🔇':'🔊';this.setAttribute('aria-label',S.muted?t('unmute'):t('mute'))};
    var opts=root.querySelectorAll('.zq-opt');
    opts.forEach(function(b){b.onclick=function(){answer(+b.getAttribute('data-i'))}});
    startTimer();
  }
  function startTimer(){
    var lv=lvl(),full=LVL_TIME[lv]*1000,now=Date.now();
    if(!S.deadline||S.deadline<now){S.deadline=now+full;save()}
    var fill=root.querySelector('.zq-timer-fill'),lastSec=-1;
    function step(){
      var rem=S.deadline-Date.now();
      var pct=Math.max(0,rem/full*100);
      if(fill){fill.style.width=pct+'%';fill.className='zq-timer-fill'+(pct<30?' low':'')}
      var sec=Math.ceil(rem/1000);
      if(sec!==lastSec){lastSec=sec;if(sec<=3&&sec>0)sndTick()}
      if(rem<=0){clearInterval(timer);answer(-1)}
    }
    timer=setInterval(step,100);step();
  }
  function answer(i){
    clearInterval(timer);
    var q=curQ(),opts=root.querySelectorAll('.zq-opt'),fb=root.querySelector('.zq-fb');
    opts.forEach(function(b){b.disabled=true;var bi=+b.getAttribute('data-i');
      if(bi===q.a)b.classList.add('right');else if(bi===i)b.classList.add('wrong')});
    var rem=Math.max(0,S.deadline-Date.now());
    if(i===q.a){
      var pts=10+Math.round(rem/1000)+S.streak*2;
      S.score+=pts;S.streak++;S.best=Math.max(S.best,S.streak);S.correct++;
      sndRight();
      fb.innerHTML='<div class="zq-fb-in ok">✅ <b>'+t('correct')+'</b> <span class="zq-pts">+'+pts+'</span><div class="zq-x">'+q.x[L]+'</div></div>';
    }else{
      S.streak=0;sndWrong();
      root.classList.add('zq-shake');setTimeout(function(){root.classList.remove('zq-shake')},450);
      fb.innerHTML='<div class="zq-fb-in bad">❌ <b>'+(i===-1?t('timeout'):t('wrong'))+'</b> '+q.c[q.a][L]+'<div class="zq-x">'+q.x[L]+'</div></div>';
    }
    S.phase='fb';S.deadline=0;save();
    var nb=document.createElement('button');nb.type='button';nb.className='zq-next';nb.textContent=t('next')+' ←';
    if(!RTL)nb.textContent=t('next')+' →';
    nb.onclick=nextQ;fb.appendChild(nb);nb.focus();
  }
  function nextQ(){
    var prevLvl=lvl();
    S.idx++;
    if(S.idx>=S.order.length){S.phase='end';save();render();return}
    S.phase='q';save();
    if(lvl()>prevLvl){renderLevelUp(prevLvl+1)}else render();
  }
  function renderLevelUp(lv){
    root.innerHTML='<div class="zq-levelup"><div class="zq-burst">🎉</div><div class="zq-lvl-t">'+t('level')+' '+lv+'!</div>'
      +'<div class="zq-lvl-s">'+(L==='ar'?'الأسئلة أصعب والوقت أقل — ورّينا شطارتك':'Harder questions, less time — show us what you got')+'</div></div>';
    sndLevel();
    setTimeout(render,1600);
  }
  function renderEnd(){
    clearInterval(timer);
    var total=S.order.length,ratio=S.correct/total;
    var rank=ratio>=0.8?t('rank1'):(ratio>=0.5?t('rank2'):t('rank3'));
    root.innerHTML='<div class="zq-end">'
      +'<div class="zq-end-emoji">'+(ratio>=0.8?'🏆':ratio>=0.5?'⭐':'💪')+'</div>'
      +'<div class="zq-end-t">'+t('done')+'</div>'
      +'<div class="zq-end-rank">'+rank+'</div>'
      +'<div class="zq-end-stats">'
      +'<div class="zq-stat"><b>'+S.score+'</b><span>'+t('score')+'</span></div>'
      +'<div class="zq-stat"><b>'+S.correct+'/'+total+'</b><span>'+t('correct')+'</span></div>'
      +'<div class="zq-stat"><b>'+S.best+'</b><span>'+t('best')+'</span></div>'
      +'</div>'
      +'<div class="zq-end-btns"><button type="button" class="zq-again">🔄 '+t('again')+'</button>'
      +'<button type="button" class="zq-share">📤 '+t('share')+'</button></div>'
      +'</div>';
    if(ratio>=0.8)sndLevel();
    root.querySelector('.zq-again').onclick=function(){S={order:freshOrder(),idx:0,score:0,streak:0,best:0,correct:0,phase:'q',deadline:0,muted:S.muted};save();render()};
    root.querySelector('.zq-share').onclick=function(){
      var txt=T.shareTxt(S.score,S.correct)+location.origin+'/landing';
      var btn=this;
      function done(){btn.textContent='✅ '+t('copied');setTimeout(render,1200)}
      if(navigator.share){navigator.share({text:txt}).catch(function(){})}
      else if(navigator.clipboard){navigator.clipboard.writeText(txt).then(done,done)}
      else done();
    };
  }
  /* resume feedback phase is fragile after refresh; if mid-feedback, jump to next unanswered state */
  if(S.phase==='fb'){S.phase='q';S.deadline=0;save()}
  render();
})();
