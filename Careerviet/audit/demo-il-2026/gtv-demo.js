(function(){
  if(window.top!==window){document.documentElement.classList.add('gtv-inframe');}
  document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('a[href="#"]');if(a)e.preventDefault();},true);
  var KN={tm:'Thêm mới',dc:'Điều chỉnh'},L=[],pop=null;
  function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;');}
  function closePop(){if(pop){pop.remove();pop=null;}}
  document.querySelectorAll('[data-gtv]').forEach(function(el){
    var o=JSON.parse(el.getAttribute('data-gtv'));el.setAttribute('data-gk',o.k);
    var b=document.createElement('button');b.type='button';b.className='gtv-lbl '+o.k;b.innerHTML=esc(o.n+' · '+KN[o.k])+'<i>'+esc(o.p)+'</i>';
    b.addEventListener('click',function(e){e.stopPropagation();var was=pop&&pop._b===b;closePop();if(was)return;
      pop=document.createElement('div');pop.className='gtv-pop';pop._b=b;pop.innerHTML='<button class="x" type="button">×</button><b>'+esc(o.n+' · '+o.t)+'</b><ul>'+o.l.map(function(x){return '<li>'+esc(x)+'</li>';}).join('')+'</ul>';
      document.body.appendChild(pop);var r=b.getBoundingClientRect();pop.style.top=(r.bottom+scrollY+6)+'px';pop.style.left=Math.max(8,Math.min(r.left+scrollX,scrollX+innerWidth-pop.offsetWidth-12))+'px';
      pop.querySelector('.x').onclick=closePop;pop.onclick=function(ev){ev.stopPropagation();};});
    document.body.appendChild(b);L.push([el,b]);
  });
  document.addEventListener('click',closePop);
  function place(){L.forEach(function(p){var r=p[0].getBoundingClientRect(),vis=r.width||r.height;p[1].style.display=vis?'':'none';p[1].style.top=Math.max(0,r.top+scrollY-31)+'px';p[1].style.left=Math.max(4,r.left+scrollX-5)+'px';});}
  place();addEventListener('load',place);addEventListener('resize',place);setTimeout(place,1500);setTimeout(place,4000);
  var tg=document.querySelector('.gtv-trig'),mn=document.querySelector('.gtv-menu'),tm;
  if(tg&&mn){var sh=function(){clearTimeout(tm);mn.style.display='block';},hd=function(){tm=setTimeout(function(){mn.style.display='none';},250);};
    [tg,mn].forEach(function(e){e.addEventListener('mouseenter',sh);e.addEventListener('mouseleave',hd);});tg.addEventListener('click',function(e){e.preventDefault();mn.style.display=mn.style.display==='block'?'none':'block';});}
  document.querySelectorAll('.gtv-pm').forEach(function(b){var t=b.innerHTML;b.addEventListener('click',function(){var r=b.closest('.gtv-posrow');r.classList.toggle('open');b.innerHTML=r.classList.contains('open')?'Thu gọn <i>▾</i>':t;place();});});
  document.querySelectorAll('.gtv-comp-toggle').forEach(function(b){b.addEventListener('click',function(){var sec=b.closest('.gtv-iblock');if(!sec)return;var op=sec.classList.toggle('is-open');b.setAttribute('aria-expanded',op?'true':'false');b.textContent=op?'Thu gọn ▴':'Xem thêm ▾';setTimeout(place,50);});});
  document.querySelectorAll('.gtv-f64-toggle').forEach(function(b){b.addEventListener('click',function(){var w=b.closest('.gtv-f64-wrap');if(!w)return;var op=w.classList.toggle('is-open');b.setAttribute('aria-expanded',op?'true':'false');b.textContent=op?'Thu gọn ▴':'Xem thêm ▾';setTimeout(place,50);});});
  document.querySelectorAll('.job-list-seo-footer__toggle button').forEach(function(b){b.addEventListener('click',function(){var c=b.closest('.job-list-seo-footer__card');c.classList.toggle('is-collapsed');var op=!c.classList.contains('is-collapsed');c.classList.toggle('is-expanded',op);var ct=c.querySelector('.job-list-seo-footer__content');if(ct)ct.style.maxHeight=op?'none':'250px';b.textContent=c.classList.contains('is-collapsed')?'Xem thêm':'Thu gọn';setTimeout(place,50);});});
  var tog=document.getElementById('gtv-tog');if(tog)tog.addEventListener('click',function(){document.body.classList.toggle('gtv-off');tog.textContent=document.body.classList.contains('gtv-off')?'Hiện nhãn':'Ẩn nhãn';closePop();});

  window.gtvGo=function(n){var p=null;L.forEach(function(x){if(!p&&JSON.parse(x[0].getAttribute('data-gtv')).n===n)p=x;});if(!p)return;closePop();
    if(n==='1.1'&&mn){mn.style.display='block';}
    var el=p[0],r=el.getBoundingClientRect(),y=n==='1.1'?0:Math.max(0,r.top+scrollY-170);scrollTo(0,y);
    document.querySelectorAll('.gtv-flash').forEach(function(e){e.classList.remove('gtv-flash');});el.classList.add('gtv-flash');setTimeout(function(){el.classList.remove('gtv-flash');},3200);
    setTimeout(place,250);};
})();
