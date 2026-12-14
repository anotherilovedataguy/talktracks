(function(){
'use strict';
var RM=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
function $(s,r){return (r||document).querySelector(s)}
function css(n){return getComputedStyle(document.documentElement).getPropertyValue(n).trim()}
function rgba(hex,a){var h=hex.replace('#','');return 'rgba('+parseInt(h.slice(0,2),16)+','+parseInt(h.slice(2,4),16)+','+parseInt(h.slice(4,6),16)+','+a+')'}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
var C={sig:css('--signal'),amb:css('--learn'),red:css('--risk'),fg:css('--fg'),dim:css('--fg-dim'),strong:css('--line-strong'),line:css('--line'),bg:css('--bg')};
var TAU=Math.PI*2;

var S={res:null,nodes:[],links:[],byId:{},sel:null,hover:null,scenario:'normal',busy:false};
var cv=$('#cv'),ctx=cv.getContext('2d'),W=600,H=400,DPR=1,dirty=true,drag=null,cx=300,cy=200,R=180;
var RADII={tsm:.25,store:.25,customer:.58,insight:.88};

/* ---------------- data ---------------- */
/* credentials live in sessionStorage only (cleared when the tab closes) and are sent as headers, never in URLs */
var AUTH={cred:'',mode:'off'};
try{AUTH.cred=sessionStorage.getItem('tt_cred')||''}catch(e){}
function authHeaders(h){h=h||{};if(AUTH.cred){if(AUTH.cred.indexOf('tt_')===0)h['X-API-Key']=AUTH.cred;else h['Authorization']='Bearer '+AUTH.cred}return h}
function api(url,opts){
  opts=opts||{};opts.headers=authHeaders(opts.headers);
  return fetch(url,opts).then(function(r){
    if(r.status===401){needSignIn();throw new Error('Sign-in required')}
    if(!r.ok)return r.json().catch(function(){return {}}).then(function(b){throw new Error(b.detail||('HTTP '+r.status))});
    return r;
  });
}
function post(url,body){return api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(function(r){return r.json()})}
function get(url){return api(url).then(function(r){return r.json()})}
function needSignIn(){$('#signin').hidden=false;$('#console').hidden=true;$('#signout').hidden=true;pill('Sign in required','bad')}
function run(){
  if(S.busy)return;S.busy=true;$('#run').disabled=true;pill('Running…','');
  post('/api/run',{scenario:S.scenario,tamper:$('#tamper').checked,writer:$('#writer-wrap').hidden?null:$('#writer').value})
    .then(function(res){S.res=res;render();var st=res.stats||{};
      loadHistory();
      toast(res.status==='blocked'?'Refresh blocked by the quality gates':res.status==='disabled'?'Kill switch is on':st.verified+' verified, '+st.fallback+' fell back')})
    .catch(function(e){toast('Run failed: '+e.message);pill('Error','bad')})
    .then(function(){S.busy=false;$('#run').disabled=false});
}
function pill(t,cls){var p=$('#status-pill');p.textContent=t;p.className='pill live '+(cls||'')}

/* ---------------- render ---------------- */
function render(){
  var r=S.res;if(!r)return;
  var blocked=r.status!=='ok';
  pill(r.status==='ok'?(r.stats.fallback?'Run complete · '+r.stats.fallback+' fallback':'Run complete · all verified'):r.status==='blocked'?'Blocked':'Disabled',
    r.status==='ok'?(r.stats.fallback?'warn':'ok'):'bad');
  $('#dl').hidden=blocked;$('#dl').dataset.run=r.db_id||'';
  /* gates */
  var g=r.gates||{checks:[]};
  $('#gates').innerHTML=g.checks.map(function(c){return '<li class="'+esc(c.status)+'"><i class="d"></i><span><span class="n">'+esc(c.name)+'</span><span class="t">'+esc(c.detail)+'</span></span></li>'}).join('')||'<li><span class="t">No checks ran.</span></li>';
  /* meta */
  var m=r.meta||{};
  $('#meta').innerHTML=[['Run',m.run_id],['As of',m.as_of],['Snapshot',m.snapshot_id],['Playbook',m.playbook_version],['Writer',m.writer?m.writer+(m.model&&m.model!=='none'?' · '+m.model:''):'']]
    .filter(function(x){return x[1]}).map(function(x){return '<div><dt>'+x[0]+'</dt><dd>'+esc(x[1])+'</dd></div>'}).join('');
  /* graph */
  buildGraph(r.graph||{nodes:[],links:[]});
  /* items */
  var items=(r.tsm_items||[]).concat(r.store_items||[]);
  $('#counts').textContent=items.length?items.length+' items · '+r.stats.verified+' verified · '+r.stats.fallback+' fallback':'';
  var box=$('#items');
  if(blocked){box.innerHTML='<div class="item fb"><h3>No output this run</h3>'+(g.blocks||[]).map(function(b){return '<p class="prob">'+esc(b)+'</p>'}).join('')+'<p class="sub">Nothing was delivered. Fix the data, then run again.</p></div>'}
  else box.innerHTML=items.map(itemHtml).join('');
  S.sel=null;readout(null);
  $('#s-nodes').textContent=S.nodes.length;$('#s-links').textContent=S.links.length;$('#s-ins').textContent=(r.insights||[]).length;
}
function chipFor(id){
  var n=S.byId[id],cls=!n?'':n.kind==='insight'?(n.status==='fallback'?'bad':'ins'):'';
  return '<button type="button" class="chip '+cls+'" data-node="'+esc(id)+'">'+esc(id)+'</button>';
}
var FB=[['used','Used it'],['wrong','Wrong'],['already_knew','Already knew']];
function itemHtml(it){
  var key=it.customer||it.store,ok=it.status==='verified';
  var h='<article class="item'+(ok?'':' fb')+'" data-key="'+esc(key)+'" data-ev="'+esc(it.evidence.join(' '))+'"><div class="head"><div><h3>'+esc(it.title)+'</h3><div class="sub">'+esc(it.subtitle)+'</div></div><span class="pill '+(ok?'ok':'bad')+'">'+(ok?'Verified':'Fallback')+'</span></div>';
  if(ok){
    h+='<ul>'+it.claims.map(function(c){return '<li>'+esc(c.text)+'</li>'}).join('')+'</ul>';
    if(it.questions.length)h+='<div class="lab">Ask</div><ul>'+it.questions.map(function(q){return '<li>'+esc(q)+'</li>'}).join('')+'</ul>';
    h+='<div class="lab">Offer</div><ul>'+it.offers.map(function(q){return '<li>'+esc(q)+'</li>'}).join('')+'</ul>';
    h+='<div class="lab">Avoid</div><ul>'+it.avoid.map(function(q){return '<li>'+esc(q)+'</li>'}).join('')+'</ul>';
  }else{
    h+=it.problems.map(function(p){return '<p class="prob">'+esc(p)+'</p>'}).join('');
    h+='<div class="lab">Verified data points only</div><ul>'+it.data_points.map(function(q){return '<li>'+esc(q)+'</li>'}).join('')+'</ul>';
  }
  if(it.id)h+='<div class="lab">Was this useful?</div><div class="fb-row" data-item="'+esc(it.id)+'">'+FB.map(function(f){return '<button type="button" class="chip fbtn" data-rating="'+f[0]+'">'+f[1]+'</button>'}).join('')+'</div>';
  return h+'<div class="lab">Evidence</div><div class="chips">'+it.evidence.map(chipFor).join('')+'</div></article>';
}
function readout(id){
  var el=$('#readout'),n=id&&S.byId[id],r=S.res;
  if(!n){
    el.innerHTML='<span class="label">Readout</span><h2>Select a node</h2><p class="hint">Every number in a talk track is traceable to an insight record. Select an amber node to see its record, or a customer to see everything flagged for it.</p>'+
      (r&&r.stats?'<dl class="rec"><dt>Insights</dt><dd>'+r.stats.insights+'</dd><dt>Verified</dt><dd>'+r.stats.verified+'</dd><dt>Fallback</dt><dd>'+r.stats.fallback+'</dd></dl>':'');
    return;
  }
  var h='<span class="label">'+esc(n.kind)+'</span><h2>'+esc(n.kind==='insight'?n.metric:n.label)+'</h2>';
  if(n.kind==='insight'){
    var rec=(r.insights||[]).filter(function(x){return x.id===n.id})[0]||{};
    h+='<div class="row"><span class="pill '+(n.status==='fallback'?'bad':n.status==='verified'?'ok':'')+'">'+esc(n.status==='unused'?'not delivered':n.status)+'</span></div>';
    h+='<dl class="rec"><dt>Id</dt><dd>'+esc(rec.id)+'</dd><dt>Customer</dt><dd>'+esc(rec.customer_id||'store level')+'</dd><dt>Store</dt><dd>'+esc(rec.store_id)+'</dd><dt>Week</dt><dd>'+esc(rec.week)+'</dd><dt>Current</dt><dd>'+esc(rec.current)+'</dd>'+
      (rec.baseline?'<dt>Baseline</dt><dd>'+esc(rec.baseline)+' (prior '+esc(rec.window)+' wks)</dd>':'')+(rec.delta?'<dt>Change</dt><dd>'+esc(rec.delta)+'</dd>':'')+'</dl>';
    if(rec.quote)h+='<p class="quote">“'+esc(rec.quote)+'”<br><span class="hint">visit note, '+esc(rec.note_week)+'</span></p>';
  }else{
    var near=[];S.links.forEach(function(l){if(l[0]===n.id)near.push(l[1]);else if(l[1]===n.id)near.push(l[0])});
    var ins=near.filter(function(x){return S.byId[x]&&S.byId[x].kind==='insight'});
    var ents=near.filter(function(x){return S.byId[x]&&S.byId[x].kind!=='insight'});
    h+='<dl class="rec"><dt>Connected</dt><dd>'+near.length+'</dd><dt>Flags</dt><dd>'+ins.length+'</dd></dl>';
    if(ents.length)h+='<span class="label dim">Linked</span><div class="chips">'+ents.map(chipFor).join('')+'</div>';
    if(ins.length)h+='<span class="label dim">Insight records</span><div class="chips">'+ins.map(chipFor).join('')+'</div>';
    if(!ins.length)h+='<p class="hint">Nothing flagged this week.</p>';
  }
  el.innerHTML=h;
}
function select(id,scroll){
  S.sel=id;readout(id);dirty=true;
  var n=S.byId[id];if(n)n.ping=performance.now();
  document.querySelectorAll('.item.sel').forEach(function(x){x.classList.remove('sel')});
  var tgt=null;
  document.querySelectorAll('.item').forEach(function(x){
    var ev=x.getAttribute('data-ev').split(' ');
    if(x.getAttribute('data-key')===id||ev.indexOf(id)>=0){x.classList.add('sel');if(!tgt)tgt=x}
  });
  if(scroll&&tgt)tgt.scrollIntoView({behavior:RM?'auto':'smooth',block:'nearest'});
}

/* ---------------- graph build and physics ---------------- */
function buildGraph(g){
  S.nodes=[];S.byId={};S.links=g.links.slice();
  var groups={tsm:[],store:[],customer:[],insight:[]};
  g.nodes.forEach(function(n){groups[n.kind].push(n)});
  var ang={};
  groups.tsm.forEach(function(n,i){ang[n.id]=-Math.PI/2+i/groups.tsm.length*TAU});
  groups.store.forEach(function(n,i){ang[n.id]=-Math.PI/2+(i+.5)/groups.store.length*TAU});
  var custs=groups.customer;
  custs.forEach(function(n,i){ang[n.id]=-Math.PI/2+(i+.5)/custs.length*TAU});
  g.nodes.forEach(function(n){
    var a=ang[n.id];
    if(n.kind==='insight'){
      var owner=null;g.links.forEach(function(l){if(l[1]===n.id)owner=l[0]});
      a=(ang[owner]||0)+(Math.random()-.5)*.3;
    }
    var r=RADII[n.kind]*R;
    var node={id:n.id,kind:n.kind,label:n.label,status:n.status,metric:n.metric,x:cx+Math.cos(a)*r,y:cy+Math.sin(a)*r,vx:0,vy:0,born:performance.now()};
    S.nodes.push(node);S.byId[n.id]=node;
  });
  settle(RM?300:120);dirty=true;
}
function stepPhysics(){
  var ns=S.nodes,i,j,a,b,dx,dy,d2,d,f;
  for(i=0;i<ns.length;i++){for(j=i+1;j<ns.length;j++){
    a=ns[i];b=ns[j];dx=b.x-a.x;dy=b.y-a.y;d2=Math.max(dx*dx+dy*dy,100);d=Math.sqrt(d2);
    f=(R*R*.012)/d2;dx/=d;dy/=d;a.vx-=dx*f;a.vy-=dy*f;b.vx+=dx*f;b.vy+=dy*f;
  }}
  S.links.forEach(function(l){
    a=S.byId[l[0]];b=S.byId[l[1]];if(!a||!b)return;
    dx=b.x-a.x;dy=b.y-a.y;d=Math.max(Math.sqrt(dx*dx+dy*dy),1);f=(d-R*.2)*.004;dx/=d;dy/=d;
    a.vx+=dx*f;a.vy+=dy*f;b.vx-=dx*f;b.vy-=dy*f;
  });
  ns.forEach(function(n){
    if(n.fixed)return;
    dx=n.x-cx;dy=n.y-cy;d=Math.max(Math.sqrt(dx*dx+dy*dy),1);
    f=(RADII[n.kind]*R-d)*.05;n.vx+=dx/d*f;n.vy+=dy/d*f;
    n.vx*=.82;n.vy*=.82;n.x+=n.vx;n.y+=n.vy;
  });
}
function settle(k){for(var i=0;i<k;i++)stepPhysics()}

/* ---------------- drawing ---------------- */
function hexPath(x,y,r,rot){ctx.beginPath();for(var i=0;i<6;i++){var a=rot+i/6*TAU;ctx[i?'lineTo':'moveTo'](x+Math.cos(a)*r,y+Math.sin(a)*r)}ctx.closePath()}
function diamond(x,y,r){ctx.beginPath();ctx.moveTo(x,y-r);ctx.lineTo(x+r,y);ctx.lineTo(x,y+r);ctx.lineTo(x-r,y);ctx.closePath()}
function arcs(r,n,gap,w,rot,col,alpha){
  var seg=TAU/n;ctx.lineWidth=w;ctx.strokeStyle=rgba(col,alpha);
  for(var i=0;i<n;i++){ctx.beginPath();ctx.arc(cx,cy,r,rot+i*seg,rot+i*seg+seg*(1-gap));ctx.stroke()}
}
function drawBackdrop(t){
  var s=RM?0:t*.001,i,a,r1,r2;
  /* sweep */
  if(!RM&&ctx.createConicGradient){
    var g=ctx.createConicGradient(s*.5,cx,cy);
    g.addColorStop(0,rgba(C.sig,0));g.addColorStop(.0001,rgba(C.sig,.07));g.addColorStop(.12,rgba(C.sig,0));g.addColorStop(1,rgba(C.sig,0));
    ctx.fillStyle=g;ctx.beginPath();ctx.arc(cx,cy,R*1.02,0,TAU);ctx.fill();
  }
  /* range rings */
  ctx.lineWidth=1;
  [.25,.58,.88].forEach(function(f,k){ctx.beginPath();ctx.arc(cx,cy,R*f,0,TAU);ctx.strokeStyle=rgba(C.sig,k===0?.22:.12);ctx.stroke()});
  arcs(R*.41,48,.55,1,s*.12,C.sig,.22);
  arcs(R*.73,3,.18,3,-s*.18,C.sig,.28);
  arcs(R*.73,60,.7,1,s*.1,C.strong,.9);
  /* outer ring with ticks */
  ctx.beginPath();ctx.arc(cx,cy,R*1.0,0,TAU);ctx.strokeStyle=rgba(C.sig,.35);ctx.lineWidth=1.2;ctx.stroke();
  arcs(R*1.045,4,.78,2.5,s*.08,C.sig,.5);
  for(i=0;i<120;i++){
    a=i/120*TAU+s*.03;r1=R*1.0;r2=R*(i%10===0?.955:i%5===0?.975:.987);
    ctx.beginPath();ctx.moveTo(cx+Math.cos(a)*r1,cy+Math.sin(a)*r1);ctx.lineTo(cx+Math.cos(a)*r2,cy+Math.sin(a)*r2);
    ctx.strokeStyle=rgba(C.sig,i%10===0?.55:.25);ctx.lineWidth=1;ctx.stroke();
  }
  /* crosshair */
  ctx.strokeStyle=rgba(C.sig,.1);ctx.lineWidth=1;
  ctx.beginPath();ctx.moveTo(cx-R*1.08,cy);ctx.lineTo(cx+R*1.08,cy);ctx.moveTo(cx,cy-R*1.08);ctx.lineTo(cx,cy+R*1.08);ctx.stroke();
  /* core */
  var p=RM?.5:(Math.sin(t*.002)+1)/2;
  var cg=ctx.createRadialGradient(cx,cy,0,cx,cy,R*.1);cg.addColorStop(0,rgba(C.sig,.12+.08*p));cg.addColorStop(1,rgba(C.sig,0));
  ctx.fillStyle=cg;ctx.beginPath();ctx.arc(cx,cy,R*.1,0,TAU);ctx.fill();
  ctx.beginPath();ctx.arc(cx,cy,R*.045,0,TAU);ctx.strokeStyle=rgba(C.sig,.8);ctx.lineWidth=1.5;ctx.stroke();
  arcs(R*.07,3,.4,1.5,-s*.9,C.sig,.8);
}
function nodeColor(n){if(n.kind==='insight')return n.status==='fallback'?C.red:C.amb;return C.sig}
function nodeR(n){return n.kind==='tsm'?15:n.kind==='store'?11:n.kind==='customer'?6.5:6}
function draw(t){
  ctx.clearRect(0,0,W,H);
  drawBackdrop(t);
  var sel=S.sel,hov=S.hover;
  S.links.forEach(function(l,i){
    var a=S.byId[l[0]],b=S.byId[l[1]];if(!a||!b)return;
    var isIns=a.kind==='insight'||b.kind==='insight',col=isIns?nodeColor(a.kind==='insight'?a:b):C.sig;
    var hot=(sel&&(l[0]===sel||l[1]===sel))||(hov&&(l[0]===hov||l[1]===hov));
    ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);
    ctx.strokeStyle=rgba(hot?col:isIns?col:C.strong,hot?.9:isIns?.45:.55);ctx.lineWidth=hot?1.5:1;
    ctx.setLineDash(isIns&&!hot?[3,4]:[]);ctx.stroke();ctx.setLineDash([]);
    if(!RM){
      var ph=((t*.00028)+i*.211)%1,px=a.x+(b.x-a.x)*ph,py=a.y+(b.y-a.y)*ph;
      ctx.beginPath();ctx.arc(px,py,hot?2.6:1.7,0,TAU);ctx.fillStyle=rgba(col,hot?1:.7);ctx.fill();
    }
  });
  ctx.textAlign='center';ctx.textBaseline='alphabetic';
  S.nodes.forEach(function(n){
    var col=nodeColor(n),r=nodeR(n),age=t-n.born,s=age<800?1-Math.pow(1-Math.max(age,0)/800,3):1;r*=.3+.7*s;
    var isSel=sel===n.id,isHov=hov===n.id,pulse=RM?0:(Math.sin(t*.004+n.x)+1)/2;
    var glow=ctx.createRadialGradient(n.x,n.y,0,n.x,n.y,r*4);glow.addColorStop(0,rgba(col,n.kind==='insight'?.12:.08));glow.addColorStop(1,rgba(col,0));
    ctx.fillStyle=glow;ctx.beginPath();ctx.arc(n.x,n.y,r*4,0,TAU);ctx.fill();
    ctx.lineWidth=1.6;ctx.strokeStyle=col;ctx.fillStyle=C.bg;
    if(n.kind==='tsm'){
      hexPath(n.x,n.y,r,RM?0:t*.0003);ctx.fill();ctx.stroke();
      hexPath(n.x,n.y,r*.55,RM?0:-t*.0005);ctx.fillStyle=rgba(col,.35);ctx.fill();
    }else if(n.kind==='store'){
      diamond(n.x,n.y,r);ctx.fill();ctx.stroke();diamond(n.x,n.y,r*.45);ctx.fillStyle=col;ctx.fill();
    }else if(n.kind==='customer'){
      ctx.beginPath();ctx.arc(n.x,n.y,r,0,TAU);ctx.fill();ctx.stroke();
      ctx.beginPath();ctx.arc(n.x,n.y,r*.38,0,TAU);ctx.fillStyle=col;ctx.fill();
      ctx.beginPath();ctx.arc(n.x,n.y,r+4,0,TAU);ctx.strokeStyle=rgba(col,.3);ctx.lineWidth=1;ctx.stroke();
    }else{
      var rr=r+(n.status==='fallback'?pulse*2:0);
      ctx.save();ctx.translate(n.x,n.y);ctx.rotate(Math.PI/4);ctx.fillStyle=rgba(col,.22+.2*pulse);ctx.strokeStyle=col;ctx.lineWidth=1.6;
      ctx.beginPath();ctx.rect(-rr*.8,-rr*.8,rr*1.6,rr*1.6);ctx.fill();ctx.stroke();ctx.restore();
      if(n.status==='verified'){ctx.beginPath();ctx.moveTo(n.x-2.6,n.y);ctx.lineTo(n.x-.6,n.y+2.2);ctx.lineTo(n.x+3,n.y-2.4);ctx.strokeStyle=col;ctx.lineWidth=1.4;ctx.stroke()}
      if(n.status==='fallback'){ctx.beginPath();ctx.moveTo(n.x-2.4,n.y-2.4);ctx.lineTo(n.x+2.4,n.y+2.4);ctx.moveTo(n.x+2.4,n.y-2.4);ctx.lineTo(n.x-2.4,n.y+2.4);ctx.strokeStyle=col;ctx.lineWidth=1.4;ctx.stroke()}
    }
    /* ping ring */
    if(!RM&&n.ping){var since=t-n.ping;if(since<1300){var k=since/1300;ctx.beginPath();ctx.arc(n.x,n.y,r+k*46,0,TAU);ctx.strokeStyle=rgba(col,(1-k)*.8);ctx.lineWidth=1.4;ctx.stroke()}}
    /* target brackets */
    if(isSel||isHov){
      var q=r+9,rot=RM?0:t*.0012,sg=.55;ctx.strokeStyle=isSel?C.fg:rgba(col,.9);ctx.lineWidth=1.3;
      for(var k2=0;k2<4;k2++){ctx.beginPath();ctx.arc(n.x,n.y,q,rot+k2*TAU/4,rot+k2*TAU/4+sg);ctx.stroke()}
    }
    /* label */
    if(n.kind!=='insight'||isSel||isHov){
      ctx.font=(n.kind==='tsm'?'600 12px':'500 10.5px')+' "IBM Plex Mono", ui-monospace, monospace';
      var txt=n.kind==='insight'?n.label.toUpperCase():n.label,tw=ctx.measureText(txt).width,lx=Math.min(Math.max(n.x,tw/2+6),W-tw/2-6);
      ctx.fillStyle=(isSel||isHov)?C.fg:(n.kind==='tsm'||n.kind==='store')?rgba(C.sig,.95):C.dim;
      ctx.fillText(txt,lx,n.y+r+(n.kind==='tsm'?18:15));
    }
  });
}
function frame(t){if(!RM||dirty){if(!RM)stepPhysics();draw(t);dirty=false}requestAnimationFrame(frame)}
function resize(){
  var r=cv.parentNode.getBoundingClientRect();
  W=Math.max(240,r.width);H=Math.max(240,r.height);DPR=Math.min(window.devicePixelRatio||1,2);
  cv.width=Math.round(W*DPR);cv.height=Math.round(H*DPR);cv.style.width=W+'px';cv.style.height=H+'px';ctx.setTransform(DPR,0,0,DPR,0,0);
  cx=W/2;cy=H/2;R=Math.min(W,H)/2-34;
  if(S.res){settle(RM?200:40)}dirty=true;
}

/* ---------------- pointer ---------------- */
function ptr(e){var r=cv.getBoundingClientRect();return {x:e.clientX-r.left,y:e.clientY-r.top}}
function hit(p){var best=null,bd=1e9;S.nodes.forEach(function(n){var d=Math.hypot(n.x-p.x,n.y-p.y);if(d<nodeR(n)+11&&d<bd){best=n;bd=d}});return best}
function describe(n){
  if(!n)return 'Drag a node. Select one to inspect it.';
  if(n.kind==='insight'){var rec=(S.res.insights||[]).filter(function(x){return x.id===n.id})[0]||{};return n.metric+' · '+(rec.customer_id||rec.store_id)+' · '+rec.current+(rec.delta?' ('+rec.delta+')':'')}
  return n.kind.toUpperCase()+' '+n.label;
}
cv.addEventListener('pointerdown',function(e){var p=ptr(e),n=hit(p);if(n){drag={n:n,moved:false,sx:p.x,sy:p.y};n.fixed=true;try{cv.setPointerCapture(e.pointerId)}catch(x){}}});
cv.addEventListener('pointermove',function(e){
  var p=ptr(e);
  if(drag){if(Math.hypot(p.x-drag.sx,p.y-drag.sy)>4)drag.moved=true;drag.n.x=p.x;drag.n.y=p.y;drag.n.vx=drag.n.vy=0;dirty=true;return}
  var n=hit(p),id=n?n.id:null;
  if(id!==S.hover){S.hover=id;cv.style.cursor=n?'pointer':'default';$('#hover-line').textContent=describe(n);dirty=true}
});
function endDrag(){if(!drag)return;var n=drag.n;n.fixed=false;if(!drag.moved)select(n.id,true);drag=null;dirty=true}
cv.addEventListener('pointerup',endDrag);
cv.addEventListener('pointercancel',function(){if(drag){drag.n.fixed=false;drag=null}});
cv.addEventListener('pointerleave',function(){if(S.hover){S.hover=null;$('#hover-line').textContent=describe(null);dirty=true}});
document.addEventListener('click',function(e){var b=e.target.closest('[data-node]');if(b){select(b.getAttribute('data-node'),!b.closest('.item'));if(b.closest('.item'))$('#graph-panel').scrollIntoView({behavior:RM?'auto':'smooth',block:'nearest'})}});

/* ---------------- controls ---------------- */
var HINTS={normal:'Planted issues: rising unavailable lookups at one store, slow deliveries, a sales drop, an overdue visit and three visit notes.',
  stale:'The latest week is missing. The freshness gate should block the whole refresh.',
  broken:'40 percent of unavailable-lookup values are out of range. That feature should be suppressed and everything else should still run.'};
document.querySelectorAll('#scenario button').forEach(function(b){b.addEventListener('click',function(){
  S.scenario=b.getAttribute('data-v');document.querySelectorAll('#scenario button').forEach(function(x){x.setAttribute('aria-checked',x===b?'true':'false')});
  $('#scenario-hint').textContent=HINTS[S.scenario];run()})});
$('#run').addEventListener('click',run);
$('#tamper').addEventListener('change',run);
var tt;function toast(m){var t=$('#toast');t.textContent=m;t.classList.add('show');clearTimeout(tt);tt=setTimeout(function(){t.classList.remove('show')},2800)}

$('#items').addEventListener('click',function(e){
  var b=e.target.closest('.fbtn');if(!b)return;
  var row=b.parentNode,note=b.getAttribute('data-rating')==='wrong'?(window.prompt('What was wrong? (optional)')||''):'';
  post('/api/items/'+encodeURIComponent(row.getAttribute('data-item'))+'/feedback',{rating:b.getAttribute('data-rating'),note:note}).then(function(){
    row.querySelectorAll('.fbtn').forEach(function(x){x.classList.toggle('on',x===b)});toast('Thanks, feedback saved')}).catch(function(err){toast('Could not save: '+err.message)});
});
function downloadReport(){
  var id=$('#dl').dataset.run;var url=id?'/api/runs/'+encodeURIComponent(id)+'/report.md':'/api/latest/report.md';
  api(url).then(function(r){return r.blob()}).then(function(blob){var a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='talk_tracks.md';document.body.appendChild(a);a.click();a.remove()}).catch(function(err){toast(err.message)});
}
$('#dl').addEventListener('click',downloadReport);
function loadHistory(){
  get('/api/runs').then(function(rs){
    $('#history').innerHTML=rs.length?rs.map(function(r){var st=r.stats||{};
      return '<li><button type="button" data-id="'+esc(r.id)+'"><span>'+esc((r.created_at||'').replace('T',' ').slice(0,16))+'</span><span class="pill '+(r.status==='ok'?(st.fallback?'warn':'ok'):'bad')+'">'+esc(r.status==='ok'?((st.verified||0)+' ok · '+(st.fallback||0)+' fb'):r.status)+'</span></button></li>'}).join(''):'<li class="hint">No runs yet.</li>';
  }).catch(function(){});
}
$('#history').addEventListener('click',function(e){
  var b=e.target.closest('button[data-id]');if(!b)return;
  get('/api/runs/'+encodeURIComponent(b.getAttribute('data-id'))).then(function(res){S.res=res;render();toast('Loaded run '+((res.meta||{}).run_id||''))}).catch(function(err){toast(err.message)});
});
$('#signin').addEventListener('submit',function(e){
  e.preventDefault();var v=$('#cred').value.trim();if(!v)return;
  AUTH.cred=v;try{sessionStorage.setItem('tt_cred',v)}catch(x){}
  $('#signin-err').textContent='';start();
});
$('#signout').addEventListener('click',function(){AUTH.cred='';try{sessionStorage.removeItem('tt_cred')}catch(x){}$('#cred').value='';S.res=null;needSignIn()});

function start(){
  get('/api/me').then(function(me){
    $('#signin').hidden=true;$('#console').hidden=false;$('#cred').value='';
    var who=$('#who');who.hidden=false;who.textContent=me.method==='dev'?'Dev mode · no sign-in':me.tenant.name+' · '+me.role;
    $('#signout').hidden=me.method==='dev';
    loadHistory();
    return api('/api/latest').then(function(r){return r.json()}).then(function(res){S.res=res;render()},function(){
      if(me.method==='dev')run();else{pill('Ready','');$('#items').innerHTML='<div class="item"><h3>No runs yet</h3><p class="sub">Choose Run pipeline to generate this week\'s talk tracks.</p></div>'}
    });
  }).catch(function(err){
    if(AUTH.cred&&err.message==='Sign-in required')$('#signin-err').textContent='That credential was not accepted.';
  });
}
fetch('/api/config').then(function(r){return r.json()}).then(function(c){
  $('#subtitle').textContent='Verified talk tracks and store actions · '+c.data_source+' data';
  AUTH.mode=c.auth_mode;
  if(!c.demo_scenarios)document.querySelectorAll('#scenario button:not([data-v=normal])').forEach(function(b){b.hidden=true});
  $('#writer-wrap').hidden=false;$('#writer').value=c.writer;
  if(c.kill_switch)pill('Kill switch on','bad');
}).catch(function(){}).then(function(){$('#scenario-hint').textContent=HINTS.normal;resize();start()});
if(window.ResizeObserver)new ResizeObserver(resize).observe($('#graph-panel'));else window.addEventListener('resize',resize);
requestAnimationFrame(frame);
})();
