// 接待工作台。全部图标、趋势图和交互在本地渲染。
const paths = {
  inbox:'M4 4h16l2 11v4a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-4L4 4Zm-2 10h6l2 3h4l2-3h6M9 8h6',
  graph:'M3 3v18h18M7 15l5-6 4 3 5-7M16 5h5v5',
  flask:'M9 3h6m-5 0v7l-6 9q-1 2 2 2h12q3 0 2-2l-6-9V3M8 14h8',
  store:'M4 12v9h16v-9M3 4h18l1 6c0 4-5 4-5 0 0 4-5 4-5 0 0 4-5 4-5 0 0 4-5 4-5 0l1-6ZM9 21v-5h6v5',
  book:'M12 6Q7 3 2 5v15q5-2 10 0 5-2 10 0V5q-5-2-10 1v14',
  settings:'M3 6h3m4 0h11M3 17h10m4 0h4M10 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0ZM17 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
  refresh:'M20 10a8.4 8.4 0 0 0-14.4-4L3 9m0-5v5h5m-4 5a8.4 8.4 0 0 0 14.4 4l2.6-3m0 5v-5h-5',
  message:'M7 4h10a4 4 0 0 1 4 4v7a4 4 0 0 1-4 4h-7l-5 3v-4a4 4 0 0 1-2-3V8a4 4 0 0 1 4-4ZM7 10h10M7 14h6',
  reply:'M3 11l7-7v5c7 0 10 4 11 11-3-4-6-5-11-5v4l-7-8Z',
  human:'M15.5 7.5a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM4 20a8 6 0 1 1 16 0M3 12V9a9 9 0 1 1 18 0v3',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
  search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM16 16l5 5',
  left:'m14.5 6-6 6 6 6',right:'m9.5 6 6 6-6 6',close:'M6 6l12 12M18 6 6 18',
  menu:'M4 6h16M4 12h16M4 18h16',check:'m5 12 4 4L19 6',play:'M6 3v18l15-9Z',
  logout:'M11 3H4v18h7M9 12h12m-4-4 4 4-4 4',download:'M3 16v5h18v-5M12 3v12m-5-5 5 5 5-5',
};
const icon = name => `<svg aria-hidden="true" class="symbol" viewBox="0 0 24 24"><path d="${paths[name]}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach(el => el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon)));

const desk = {
  mode:'pending', kind:'all', search:'', offset:0, limit:8, days:7,
  daily:[], dailyKey:'', dailyUpdated:0, lastSeries:'', page:null,
  epoch:0, controller:null, timer:null, detail:null, loadingDetails:0,
};
const labels = {
  ...RESULT_LABEL, transfer_failed:'转接失败', transfer_waiting:'待转人工',
  unconfirmed:'待核实', human:'人工接待', waiting:'待回复', overdue:'已超时',
  handled:'已处理', voice_fallback:'语音提示', transfer_notice:'转接提示'
};
Object.assign(RISK_LABEL, {delivery_unknown:'回执待核实', send_failed:'发送失败'});
const filters = {all:'全部', failed:'异常', overdue:'已超时', waiting:'待回复', human:'人工'};
const settingsViews = ['shops','settings','content'];
const periodKey = () => JSON.stringify([selectedShop,desk.days]);
const countText = value => Number(value ?? 0).toLocaleString('zh-CN');
const setHtml = (id, html) => {const el=$(id); if(el._rendered !== html){el.innerHTML=html;el._rendered=html;}};
const rowLabel = r => r.nickname || r.uid || '未知客户';
function duration(sec) {
  if(sec == null) return '—';
  if(sec >= 86400) return Math.floor(sec/86400)+' 天';
  if(sec >= 3600) {
    const minutes=Math.floor(sec%3600/60);
    return Math.floor(sec/3600)+(minutes?'时'+minutes+'分':' 小时');
  }
  return sec < 60 ? sec+' 秒' : Math.floor(sec/60)+' 分钟';
}
function setMenu(show){
  $('rail').classList.toggle('opened',show);
  $('close-menu').hidden=!show;
  $('show-menu').setAttribute('aria-expanded',String(show));
  document.body.classList.toggle('menu-open',show);
  if(show) $('hide-menu').focus();
}
$('show-menu').onclick=()=>setMenu(true);
$('close-menu').onclick=$('hide-menu').onclick=()=>{setMenu(false);$('show-menu').focus();};
document.addEventListener('keydown', e => {
  if(e.key==='Escape' && !$('close-menu').hidden) $('hide-menu').click();
  if(e.key==='/' && !e.metaKey && !e.ctrlKey && !e.altKey && currentView==='overview' &&
     !$('detail-card').open && !/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)){
    e.preventDefault();$('open-search').click();
  }
});
function switchView(name){
  clearTimeout(toastTimer);
  $('toast').className='toast';
  const buttons = [...document.querySelectorAll('#tabs .tab')];
  const active = buttons.find(btn=>btn.dataset.view===name) || buttons[0];
  currentView = active.dataset.view;
  history.replaceState(null,'','#'+currentView);
  buttons.forEach(btn=>{
    btn.classList.toggle('active',btn===active);
    if(btn===active) btn.setAttribute('aria-current','page'); else btn.removeAttribute('aria-current');
  });
  document.querySelectorAll('.view').forEach(v=>v.classList.toggle('active',v.id==='view-'+currentView));
  $('desk-title').textContent=Array.from(active.childNodes)
    .filter(node=>node.nodeType===Node.TEXT_NODE).map(node=>node.textContent).join('').trim();
  $('scope').hidden=settingsViews.includes(currentView);
  $('demo-notice').hidden=$('demo').hidden || !settingsViews.includes(currentView);
  setMenu(false);
  document.title=$('desk-title').textContent+' · 拼多多智能客服';
  if(currentView==='shops') loadShops();
  if(currentView==='settings') loadSettings();
  if(currentView==='content') loadContent();
  window.scrollTo({top:0,behavior:'instant'});
  load();
}
document.querySelectorAll('#tabs .tab').forEach(button=>button.onclick=()=>switchView(button.dataset.view));
$('all-shops').onclick=()=>switchView('shops');
$('status-link').onclick=()=>switchView('testing');
$('shop-select').onchange=event=>{
  selectedShop=event.target.value;
  desk.offset=0;
  desk.daily=[];
  desk.lastSeries='';
  $('case-list').innerHTML='<div class="empty">正在切换店铺…</div>';
  $('case-list')._rendered=null;
  $('trend-plot').replaceChildren();
  $('trend-legend').replaceChildren();
  $('trend-summary').textContent='正在同步…';
  $('export-stats').disabled=true;
  $('kpis').replaceChildren();$('kpis')._rendered=null;
  $('sim-output').innerHTML='<div class="empty">已切换店铺，请重新测试。</div>';
  simulationId++;
  $('sim-btn').disabled=false;
  $('sim-btn').textContent='运行测试';
  for(const id of ['shops','queue-filters','qc','risk','hourly','top-rules','gaps','transfer-reasons']){
    $(id).replaceChildren();
    $(id)._rendered=null;
  }
  for(const id of ['shop','case-count','hourly-summary','qc-meta','pending-count','insight-range','nav-count']){
    $(id).textContent='…';
  }
  $('page-next').disabled=$('page-prev').disabled=true;
  load(true);
};

function renderHeader(status,s,generatedAt,demo){
  currentShops=status.shops || [];
  const choices='<option value="all">全部店铺</option>'+currentShops.map(
    shop=>`<option value="${esc(shop.shop_id)}">${esc(shop.shop_name)}</option>`).join('');
  setHtml('shop-select',choices);
  $('shop-select').value=selectedShop;
  const visible = currentShops.filter(x=>selectedShop==='all'||x.shop_id===selectedShop);
  const live = visible.filter(x=>x.channel?.connected && x.channel.online!==false).length;
  $('conn-dot').className='dot '+(live===visible.length&&live ? 'on':'warn');
  $('conn-text').textContent=!visible.length?'待配置店铺':live+' / '+visible.length+' 店铺已连接';
  $('llm-pill').textContent=s.llm?.enabled ? 'AI · '+s.llm.model : '关键词与规则模式';
  $('clock').textContent=generatedAt.slice(11,19)+' 已更新';
  $('sync-note').title='北京时间 '+generatedAt;
  $('demo').hidden=!demo;
  $('demo-notice').hidden=!demo || !settingsViews.includes(currentView);
  if(demo){
    document.body.classList.add('demo-mode');
    for(const id of ['add-shop-btn','test-llm-btn','test-alert-btn','save-settings-btn','style-apply-btn',
                     'kw-save-btn','knowledge-save-btn','knowledge-template-btn','persona-save-btn',
                     'set-llm-key','set-alert-webhook','set-server-token']){
      if($(id)) $(id).disabled=true;
    }
  }
  $('logout-btn').hidden=!status.server?.auth_required;
  $('guide-card').hidden=!!status.online_shops && !status.setup_mode;
  if (!$('guide-card').hidden) renderGuide(status);
  const disconnected=visible.find(x=>!x.channel?.connected||x.channel.online===false);
  renderReadiness(status,disconnected || s);
  $('shop').textContent=live+' 家已连接 · '+(visible.length-live)+' 家未就绪';
  $('info-meta').textContent=selectedShop==='all' && currentShops.length>1?'默认店铺连接':'当前店铺连接';
  renderInfo(s);renderPolicy(s);
}
function spark(series){
  const max=Math.max(...series,1), min=Math.min(...series,0);
  if (series.length<2) return '';
  const points=series.map((x,i)=>[i*85/(series.length-1),31-(x-min)*27/(max-min)]);
  const path='M'+points.map(p=>p.join(',')).join(' L');
  return `<svg class="spark" viewBox="-2 0 90 36" aria-hidden="true"><path d="${path} L85,35 L0,35 Z" fill="currentColor" opacity=".09"/><path d="${path}" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-width="2.2"/><circle cx="85" cy="${points.at(-1)[1]}" r="2.7" fill="currentColor"/></svg>`;
}
function renderMetrics(s,counts){
  const t=s.today || {}, sla=s.sla||{};
  const points=key=>desk.daily.slice(-7).map(day=>day[key]);
  const cards=[
    ['teal','message','今日进线',countText(t.inbound_messages),countText(t.conversations)+' 个会话',points('inbound_messages')],
    ['blue','reply','自动回复',countText(t.auto_replies),'今日成功发送',points('auto_replies')],
    ['amber','human','转人工',countText(t.transfers),'今日成功转接',points('transfers')],
    ['coral','clock','待处理',countText(counts.all),counts.overdue+' 个超时 · '+counts.failed+' 个异常',null]
  ];
  setHtml('kpis',cards.map(([tone,glyph,title,number,sub,series])=>
    `<div class="kpi kpi-${tone}"><div class="kpi-label"><span>${icon(glyph)}</span>${title}</div>
    <div class="value">${esc(number)}</div><div class="foot">${esc(sub)}</div>
    ${series ? '<div title="近 7 天（含今天）" class="spark-holder">'+spark(series)+'</div>' :
      '<button class="circle-arrow plain" aria-label="打开待处理队列">'+icon('right')+'</button>'}</div>`).join(''));
  $('kpis').querySelector('.circle-arrow').onclick=()=>{setMode('pending','all');$('queue-card').scrollIntoView({block:'nearest'});};
  $('nav-count').hidden=!counts.all;
  $('nav-count').textContent=counts.all;
  const seconds=sla.avg_first_response_seconds;
  $('shop').textContent+=' · 平均首响 '+(seconds==null?'—':num(seconds,1)+' 秒');
  $('shop').title='首响按本次运行已回复的会话统计，达标率 '+pct(sla.within_sla_rate);
}
function renderShops(){
  const shops=currentShops.filter(x=>selectedShop==='all'||x.shop_id===selectedShop);
  setHtml('shops',shops.map(shop=>{
    const c=shop.channel || {};
    const ok=c.connected&&c.online!==false;
    const state=c.connected?(c.online===true?'在线接待':c.online===false?'待授权':'已连接'):(STATE_LABEL[c.state]||'离线');
    return `<button class="shop-row" data-id="${esc(shop.shop_id)}" title="筛选此店铺">
      <span class="store-mark">${icon('store')}</span><span class="shop-name"><strong>${esc(shop.shop_name)}</strong>
      <small>进线 ${countText(shop.today.inbound_messages)} · 自动回复 ${countText(shop.today.auto_replies)}</small></span>
      <span class="shop-state ${ok?'connected':''}">${state}</span></button>`;
  }).join('') || '<div class="empty">添加店铺后查看运行状态</div>');
}
$('shops').onclick=e=>{
  const btn=e.target.closest('button[data-id]'); if(!btn)return;
  $('shop-select').value=selectedShop===btn.dataset.id?'all':btn.dataset.id;
  $('shop-select').dispatchEvent(new Event('change'));
};
function setMode(mode,kind='all'){
  desk.offset=0; desk.mode=mode; desk.kind=kind;
  if(mode==='pending'){desk.search='';$('conv-search').value='';}
  $('queue-filters').hidden=mode!=='pending';
  $('search-form').hidden=mode==='pending';
  $('mode-pending').setAttribute('aria-pressed',String(mode==='pending'));
  $('mode-recent').setAttribute('aria-pressed',String(mode!=='pending'));
  $('open-search').hidden=mode!=='pending';
  load();
}
$('mode-pending').onclick=()=>setMode('pending');
$('mode-recent').onclick=()=>setMode('conversations');
$('open-search').onclick=()=>{setMode('conversations');$('conv-search').focus();};
$('search-form').onsubmit=e=>{e.preventDefault();desk.search=$('conv-search').value.trim();setMode('conversations');};
$('conv-reset-btn').onclick=()=>{$('conv-search').value='';desk.search='';setMode('conversations');$('conv-search').focus();};
$('conv-search').addEventListener('search',()=>{if(!$('conv-search').value && desk.search) $('conv-reset-btn').click();});
$('queue-filters').onclick=e=>{const b=e.target.closest('button');if(b)setMode('pending',b.dataset.kind);};
$('page-prev').onclick=()=>{desk.offset=Math.max(0,desk.offset-desk.page.limit);load();};
$('page-next').onclick=()=>{desk.offset+=desk.page.limit;load();};

function rowStatus(r){
  const key=r.pending_reason || (r.human_takeover_until>desk.generatedAt?'human':r.last_result) || (r.waiting_since?'waiting':'');
  const tone=({unconfirmed:'red',failed:'red',transfer_failed:'red',overdue:'orange',
    waiting:'teal',human:'blue',transfer:'blue',transfer_waiting:'orange',human_takeover:'blue',auto_reply:'teal',ai_reply:'teal'})[key]||'gray';
  return `<span class="label label-${tone}">${esc(labels[key]||key||'暂无记录')}</span>`;
}
function renderQueue(page){
  desk.page=page;
  const pending=desk.mode==='pending';
  $('pending-count').textContent=page.counts.all;
  setHtml('queue-filters',Object.entries(filters).map(([key,text])=>
    `<button aria-pressed="${desk.kind===key}" data-kind="${key}">${text} <span>${page.counts[key]}</span></button>`).join(''));
  const head=`<div class="case-grid case-head"><span>客户 / 店铺</span><span>最近消息</span><span>${pending?'当前状态':'最近处理'}</span><span>${pending?'等待时长':'进线时间'}</span><span></span></div>`;
  const empty=pending ? (desk.kind==='all'?'暂无待处理会话':'暂无符合条件的会话'):(desk.search?'未找到匹配的会话，换个关键词试试':'暂无会话');
  const focused=document.activeElement?.closest('.case-button')?.dataset.key;
  const rows=page.data.map((r,i)=>{
    const name=rowLabel(r),preview=r.preview||'暂无文字消息',uidKey=JSON.stringify([r.shop_id,r.uid]);
    const tone=(Array.from(name).reduce((v,x)=>v+x.codePointAt(0),0)%6);
    const time=pending?duration(r.waiting_seconds):r.last_in_at?.slice(0,10)===desk.generatedAt.slice(0,10)
      ? shortTime(r.last_in_at) : (r.last_in_at?.slice(5,10).replace('-','/') || '—');
    return `<button class="case-grid case-button" data-index="${i}" data-key="${esc(uidKey)}" aria-label="查看 ${esc(name)} 的会话 · ${esc(shopName(r.shop_id))}">
      <span class="customer"><span class="avatar tint-${tone}" aria-hidden="true">${esc(Array.from(name)[0])}</span>
      <span><strong>${esc(name)}</strong><small>${esc(shopName(r.shop_id))}</small></span></span>
      <span class="snippet" title="${esc(preview)}">${esc(preview)}</span>${rowStatus(r)}
      <span class="wait ${r.pending_reason==='overdue'?'late':''}" title="${esc(r.waiting_since||r.last_in_at||'')}">${esc(time)}</span>
      ${icon('right')}</button>`;
  }).join('');
  setHtml('case-list',rows ? head+rows : `<div class="no-cases">${icon(pending?'check':'search')}<strong>${empty}</strong></div>`);
  if(focused) [...document.querySelectorAll('.case-button')].find(el=>el.dataset.key===focused)?.focus({preventScroll:true});
  const start=page.data.length?desk.offset+1:0,end=desk.offset+page.data.length;
  $('case-count').textContent=page.data.length ? `第 ${start}–${end} 条`+(pending?' / 共 '+page.total+' 条':'') : '0 条会话';
  $('page-number').textContent=1+Math.floor(desk.offset/page.limit);
  $('page-prev').disabled=!desk.offset;
  $('page-next').disabled=!page.has_more;
}
$('case-list').onclick=e=>{
  const b=e.target.closest('.case-button');
  if(b && desk.page) openCase(desk.page.data[Number(b.dataset.index)]);
};

// 趋势图只使用服务器按北京时间聚合的数据。缺失日期由服务端补零。
const seriesInfo = [
  {key:'inbound_messages',label:'进线',color:'#00836e'},
  {key:'auto_replies',label:'自动回复',color:'#7090e1'}
];
function renderTrend(){
  const days=desk.daily, host=$('trend-plot');
  if(days.length<2 || !host.clientWidth || desk.dailyKey!==periodKey())return;
  const width=host.clientWidth, height=174, x0=31, x1=width-9, y0=12, y1=146;
  const ident=JSON.stringify([width, days]);
  if(ident===desk.lastSeries){$('export-stats').disabled=false;return;}
  desk.lastSeries=ident;
  const peak=Math.max(1,...days.flatMap(day=>seriesInfo.map(s=>day[s.key])));
  const unit=Math.pow(10,Math.floor(Math.log10(peak)));
  const step=Math.max(1,Math.ceil(peak/4/(unit/4))*unit/4);
  const top=Math.ceil(step)*4;
  const px=i=>x0+(x1-x0)*i/(days.length-1);
  const py=v=>y1-v*(y1-y0)/top;
  let grid='',plot='';
  for(let tick=0;tick<=4;tick++){
    const v=tick*top/4,y=py(v);
    grid+=`<text x="${x0-7}" y="${y+4}" text-anchor="end">${v>=10000?(v/10000).toFixed(1)+'万':v}</text>
           <path class="grid-line" d="M${x0} ${y} H${x1}"/>`;
  }
  const numTicks=Math.min(days.length,Math.max(3,Math.floor((width-12)/42)));
  for(let i=0;i<numTicks;i++){
    const j=Math.round(i*(days.length-1)/(numTicks-1));
    grid+=`<text x="${px(j)}" y="166" text-anchor="${i===numTicks-1?'end':'middle'}">${days[j].date.slice(5).replace('-','/')}</text>`;
  }
  const totals=seriesInfo.map(line=>days.reduce((sum,d)=>sum+d[line.key],0));
  seriesInfo.forEach((line,n)=>{
    const vals=days.map(d=>d[line.key]);
    const path='M'+vals.map((v,i)=>px(i)+','+py(v)).join(' L');
    const dots=vals.map((v,i)=>`<circle cx="${px(i)}" cy="${py(v)}" r="${days.length===7?3:1.75}" fill="white" stroke="${line.color}" stroke-width="1.7"/>`).join('');
    if(!n)plot+=`<path d="${path} L${x1},${y1} L${x0},${y1} Z" fill="url(#area)"/>`;
    plot+=`<path d="${path}" fill="none" stroke="${line.color}" stroke-width="2.2" stroke-linejoin="round" ${n?'stroke-dasharray="4 3"':''}/>${dots}`;
  });
  $('trend-legend').innerHTML=seriesInfo.map((line,n)=>
    `<span><i style="--legend:${line.color}"></i>${line.label}<b>${countText(totals[n])}</b></span>`).join('');
  host.innerHTML=`<svg viewBox="0 0 ${width} ${height}" width="100%" height="174" aria-hidden="true">
      <defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#23aa91" stop-opacity=".18"/>
      <stop offset="1" stop-color="#23aa91" stop-opacity=".01"/></linearGradient></defs>
      ${grid}${plot}<path id="probe" stroke="#637f7e" stroke-dasharray="3 3"/></svg>
      <div class="chart-popup" role="status" hidden></div>`;
  const note=host.querySelector('.chart-popup');
  let index=days.length-1;
  const show=i=>{
    index=Math.max(0,Math.min(days.length-1,i));
    const day=days[index];
    host.querySelector('#probe').setAttribute('d',`M${px(index)} ${y0} V${y1}`);
    note.hidden=false;
    note.innerHTML=`<b>${esc(day.date)}</b><br/>进线 ${countText(day.inbound_messages)} · 回复 ${countText(day.auto_replies)}`;
    note.style.left=Math.max(0,Math.min(width-note.offsetWidth,px(index)-note.offsetWidth/2))+'px';
  };
  const hide=()=>{note.hidden=true;host.querySelector('#probe').removeAttribute('d');};
  host.onpointermove=host.onpointerdown=e=>show(Math.round((e.clientX-host.getBoundingClientRect().left-x0)/(x1-x0)*(days.length-1)));
  host.onpointerleave=host.onblur=hide;
  host.onfocus=()=>show(index);
  host.onkeydown=e=>{
    if(e.key==='Escape')hide();
    if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();show(index+(e.key==='ArrowRight'?1:-1));}
  };
  $('trend-summary').textContent='北京时间 · 含今天';
  $('export-stats').disabled=false;
}
new ResizeObserver(()=>{ if(currentView==='overview')renderTrend(); }).observe($('trend-plot'));
$('trend-range').onchange=e=>{
  desk.days=Number(e.target.value);
  $('trend-summary').textContent='正在加载近 '+desk.days+' 天数据…';
  desk.lastSeries='';
  $('trend-plot').replaceChildren();
  $('trend-legend').replaceChildren();
  $('export-stats').disabled=true;
  load(true);
};
$('export-stats').onclick=()=>{
  if(!desk.daily.length || desk.dailyKey!==periodKey()) return;
  const keys=['inbound_messages','conversations','auto_replies','transfers','failed_replies','risk_events'];
  const csv=['日期,进线消息,会话数,自动回复,成功转人工,失败或拒绝,风控事件',
    ...desk.daily.map(d=>[d.date,...keys.map(k=>Number(d[k]))].join(','))].join('\r\n');
  const url=URL.createObjectURL(new Blob(['\ufeff'+csv],{type:'text/csv;charset=utf-8'}));
  const link=document.createElement('a');
  link.href=url;link.download='pdd-cs-'+desk.daily[0].date+'_'+desk.daily.at(-1).date+'.csv';
  link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};

function setCaseBusy(busy){
  ['finish-btn','takeover-btn','resume-ai-btn','refresh-case'].forEach(id=>$(id).disabled=busy);
}
async function openCase(row){
  const version=++desk.loadingDetails;
  const modal=$('detail-card');
  desk.detail=null;
  $('detail-title').textContent=rowLabel(row);
  $('detail-meta').textContent=shopName(row.shop_id)+' · '+row.uid;
  $('detail-messages').innerHTML='<div class="empty">正在读取会话…</div>';
  $('case-context').textContent='';
  $('case-note').textContent='';
  $('resume-ai-btn').hidden=true;
  $('takeover-btn').hidden=$('finish-btn').hidden=false;
  setCaseBusy(true);
  if(!modal.open)modal.showModal();
  try {
    const result=await apiGet('api/messages?'+new URLSearchParams({uid:row.uid,shop:row.shop_id,limit:100}));
    if(version!==desk.loadingDetails || !modal.open)return;
    const current=result.conversation;
    if(!current)throw new Error('找不到会话');
    desk.detail=current;
    const active=current.human_takeover_until>result.generated_at;
    const order=current.last_order||{};
    let status=active?'人工接管至 '+current.human_takeover_until:'未暂停自动回复';
    if(current.last_result==='unconfirmed') status='回执待核实 · 已暂停本轮自动回复';
    if(order.goods_name || order.order_id)status+=' · '+[order.goods_name,order.order_id].filter(Boolean).join(' / ');
    $('case-context').textContent=status;
    $('detail-messages').innerHTML=result.data.map(m=>{
      const out=m.direction==='out';
      const author=out?'客服':m.context_type==='sync'?'历史同步':'买家';
      return `<div class="bubble ${out?'out':''}"><div class="stamp">${author} · ${esc(m.created_at?.slice(5))}</div>
              <div class="bubble-content">${esc(m.content||'无文字内容')}</div></div>`;
    }).join('')||'<div class="empty">暂无消息</div>';
    $('detail-messages').scrollTop=$('detail-messages').scrollHeight;
    $('takeover-btn').hidden=active;
    $('resume-ai-btn').hidden=!active;
    $('finish-btn').hidden=!current.pending;
    const warnings={
      unconfirmed:'请先在商家后台核实结果，处理后再标记。标记后下一轮进线才恢复自动判断。',
      transfer_failed:'转接失败，请在商家后台跟进。',
      failed:'发送失败，未送达的文案不会出现在对话中。',
      transfer_waiting:'非人工服务时段留下的待转接会话。',
      handled:'本轮已处理，新消息会重新进入队列。'
    };
    const hint=current.pending?'标记仅影响本地队列，不发消息、不解除接管。':'接管仅暂停自动回复，实际沟通请在商家后台完成。';
    $('case-note').textContent=[warnings[current.last_result],hint].filter(Boolean).join(' ');
    setCaseBusy(false);
  }catch(error){
    if(version!==desk.loadingDetails)return;
    $('detail-messages').textContent='读取失败，请关闭并重试。'+error.message;
  }
}
$('detail-card').onclose=()=>{desk.detail=null;desk.loadingDetails++;$('detail-messages').replaceChildren();};
$('close-case').onclick=()=>$('detail-card').close();
$('detail-card').onclick=e=>{if(e.target===$('detail-card'))$('detail-card').close();};
$('refresh-case').onclick=()=>{if(desk.detail)openCase(desk.detail);};
async function actOnCase(path,done){
  const row=desk.detail;
  if(!row)return;
  setCaseBusy(true);
  try{
    await apiPost(path,{shop:row.shop_id,uid:row.uid,inbound_count:row.inbound_count});
    if(desk.detail===row){
      if(path==='api/pending/finish'){$('detail-card').close();toast(done);}
      else await openCase(row);
    }
    load();
  }catch(error){
    if(desk.detail===row){
      $('case-note').textContent=error.message;
      setCaseBusy(false);
    }
  }
}
$('takeover-btn').onclick=()=>actOnCase('api/human/takeover');
$('resume-ai-btn').onclick=()=>actOnCase('api/human/resume');
$('finish-btn').onclick=()=>actOnCase('api/pending/finish','已标记处理，下次进线会重新出现');

function schedule(){
  clearTimeout(desk.timer);
  if(document.hidden || !['overview','insights','testing'].includes(currentView))return;
  const seconds=currentView==='insights'?Math.max(60,refreshSeconds):refreshSeconds;
  desk.timer=setTimeout(()=>load(),seconds*1000);
}
async function load(force=false,rescan=false){
  clearTimeout(desk.timer);
  desk.controller?.abort();
  const controller=new AbortController(), epoch=++desk.epoch;
  desk.controller=controller;
  const timeout=setTimeout(()=>controller.abort(),18000);
  const options={signal:controller.signal};
  $('refresh-now').setAttribute('aria-busy','true');
  const params=new URLSearchParams();
  if(selectedShop!=='all')params.set('shop',selectedShop);
  const view=currentView, overview=view==='overview';
  const wantTrend=overview && (force || desk.dailyKey!==periodKey() || Date.now()-desk.dailyUpdated>60000);
  const deskParams=new URLSearchParams(params);
  deskParams.set('limit',overview?desk.limit:1);
  deskParams.set('offset',overview?desk.offset:0);
  if(wantTrend)deskParams.set('days',desk.days);
  if(overview){
    deskParams.set('mode',desk.mode);deskParams.set('kind',desk.kind);
    if(desk.search)deskParams.set('search',desk.search);
  }
  try{
    const snapshot=await apiGet('api/desk?'+deskParams,options);
    if(epoch!==desk.epoch)return;
    const {status,page,daily,generated_at:generatedAt,demo}=snapshot;
    if(selectedShop!=='all' && !status.shops.some(shop=>shop.shop_id===selectedShop)){
      selectedShop='all';desk.offset=0;return load(true);
    }
    desk.generatedAt=generatedAt;
    if(overview && page.data.length===0 && desk.offset>0){
      desk.offset=0;return load();
    }
    refreshSeconds=Math.max(2,Number(snapshot.refresh_seconds)||5);
    $('refresh').textContent=view==='insights'?Math.max(60,refreshSeconds):refreshSeconds;
    const s=selectedStatus(status);
    renderHeader(status,s,generatedAt,demo);
    if(overview){
      if(daily){
        desk.daily=daily;desk.dailyKey=periodKey();desk.dailyUpdated=Date.now();
      }else if(desk.daily.length){
        if(desk.daily.at(-1).date!==s.today.date)return load(true);
        Object.assign(desk.daily.at(-1),s.today);
      }
      renderMetrics(s,page.counts);renderQueue(page);renderShops();renderTrend();
    } else if(view==='insights'){
      const [insights,risk,qc]=await Promise.all([
        apiGet('api/insights?'+params,options),
        apiGet('api/risk?limit=10&'+params,options),
        apiGet('api/qc?'+params+(rescan?'&force=1':''),options)
      ]);
      if(epoch!==desk.epoch)return;
      renderInsights(insights);renderRisk(risk.data);renderQC(qc);
      $('insight-range').textContent='最近 '+insights.days+' 天 · '+(selectedShop==='all'?'全部店铺':shopName(selectedShop));
      if(rescan)toast('质检结果已更新');
    }
    $('load-error').hidden=true;
  }catch(error){
    if(epoch!==desk.epoch)return;
    $('load-error').hidden=false;
    $('load-error').textContent='同步未完成，请刷新重试。'+(error.name==='AbortError'?'请求超时':error.message);
    $('conn-text').textContent='数据待更新';$('conn-dot').className='dot warn';
  }finally{
    clearTimeout(timeout);
    if(epoch===desk.epoch){
      $('refresh-now').removeAttribute('aria-busy');
      schedule();
    }
  }
}
$('rescan').onclick=()=>load(true,true);
$('refresh-now').onclick=()=>{
  if(currentView==='shops')loadShops();
  load(true);
};
document.addEventListener('visibilitychange',()=>{
  clearTimeout(desk.timer);
  if(!document.hidden && !settingsViews.includes(currentView))load(true);
});
window.addEventListener('hashchange',()=>switchView(location.hash.slice(1)));
switchView(new URLSearchParams(location.search).get('view') || location.hash.slice(1) || 'overview');
