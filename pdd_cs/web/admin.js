const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num = (v, d=0) => (v === null || v === undefined) ? '—' : Number(v).toFixed(d);
const pct = (v) => (v === null || v === undefined) ? '—' : (v*100).toFixed(1) + '%';
const shortTime = (s) => { if(!s) return '—'; const m = String(s).match(/\d{4}-\d{2}-\d{2} (\d{2}:\d{2})/); return m ? m[1] : String(s).slice(5,16); };

const STATE_LABEL = {connected:'已连接',connecting:'连接中',reconnecting:'重连中',error:'连接异常',stopped:'已停止'};
const RESULT_LABEL = {auto_reply:'自动回复',ai_reply:'AI 回复',transfer:'已转人工',human_takeover:'人工接管',filtered:'已过滤',risk_paused:'风控暂停',non_business_hours:'非营业时间',no_match:'未匹配',failed:'发送失败',blacklisted:'黑名单',transfer_notice:'转接提示',human:'人工接待'};
const RESULT_TONE = (r) => (r==='transfer'||r==='human_takeover')?'warn':(r==='failed'||r==='risk_paused')?'bad':(r==='auto_reply'||r==='ai_reply')?'good':'neutral';
const RISK_LABEL = {content_blocked:'内容拦截',content_rewritten:'内容改写',frequency_limit:'频率限制',send_rejected:'发送被拒',transfer_failed:'转接失败',session_expired:'登录态过期',duplicate_reply:'重复话术',offsite_divert:'站外导流',risky_promise:'承诺风险'};
const RISK_CATEGORY = {offsite:'站外导流',promise:'承诺风险',sensitive:'敏感词',blocked:'违禁内容',absolute:'绝对化用语',privacy:'隐私保护',rude:'话术态度',empty:'空内容'};
let selectedShop = 'all';
let currentShops = [];
let refreshSeconds = 5;

function formatRiskDetail(detail){
  return String(detail || '').split('；').map(part => {
    const idx = part.indexOf(':'); if(idx <= 0) return part;
    const cat = part.slice(0, idx).trim(); const rest = part.slice(idx+1).trim();
    return (RISK_CATEGORY[cat] || cat) + '：' + rest;
  }).join('；');
}
function shopName(id){ const s = currentShops.find(x => x.shop_id === id); return s ? s.shop_name : id; }

const SHOP_PALETTE = [
  ['#2563eb','#eff6ff'], ['#0d9488','#f0fdfa'], ['#d97706','#fffbeb'],
  ['#7c3aed','#f5f3ff'], ['#e11d48','#fff1f2'], ['#4f46e5','#eef2ff']
];
function shopBadge(id, text){
  const idx = Math.max(0, currentShops.findIndex(x => x.shop_id === id));
  const pair = SHOP_PALETTE[idx % SHOP_PALETTE.length];
  return `<span class="shop-pill" style="color:${pair[0]};background:${pair[1]};border-color:${pair[0]}40">${esc(text || shopName(id))}</span>`;
}

function selectedStatus(status){
  if(selectedShop === 'all') return status;
  const shop = (status.shops || []).find(s => s.shop_id === selectedShop);
  if(!shop) return status;
  return Object.assign({}, status, {
    channel: shop.channel, sla: shop.sla, today: shop.today, policy: shop.policy,
    business_hours: shop.business_hours, cookie: shop.cookie, llm: shop.llm,
    shop: shop.shop_name, last_error: shop.last_error
  });
}

function friendlyError(text){
  const raw = String(text || '').trim();
  if(!raw) return '无';
  if(/METHOD_NOT_ALLOWED|HTTP 405/.test(raw)) return '登录接口版本不兼容（已在新版修复）';
  if(/没有聊天权限/.test(raw)) return '拼多多未授予客服权限：请用有客服权限的子账号登录';
  if(/登录态校验失败/.test(raw)) return '登录态校验未通过，请重新登录';
  if(/timeout|超时/i.test(raw)) return '请求超时';
  return raw.length > 160 ? raw.slice(0,160) + '…' : raw;
}

function renderReadiness(status, s){
  const el = $('readiness');
  if(!el) return;
  const shops = status.shops || [];
  const anyCookie = shops.some(x => x.cookie_saved || x.cookie) || !!status.cookie;
  const ch = s.channel || {};
  const connected = !!ch.connected;
  const online = ch.online;
  if(connected && online === true){ el.style.display = 'none'; return; }
  let tone = '', title = '', text = '', actions = [];
  if(!anyCookie){ el.style.display = 'none'; return; }
  if(connected && online === false){
    tone = 'bad';
    title = '店铺已登录，但拼多多还没有给这个账号客服权限';
    text = '接口返回：「' + friendlyError(ch.online_error || '没有聊天权限') +
      '」。没有客服权限时收不到客户消息，也不会自动回复。请用有客服权限的子账号重新登录，' +
      '或在商家后台给当前账号开通客服权限并加入分流。';
    actions = [['去店铺与登录','shops'], ['复制开通步骤','copy_steps']];
  } else if(connected && (online === null || online === undefined)){
    tone = 'warn';
    title = '店铺已连接，正在确认客服在线状态';
    text = '拼多多客服接口暂未返回在线状态；如果长时间不变化，请检查账号客服权限和在线状态。';
    actions = [['查看店铺','shops']];
  } else if(anyCookie && !connected){
    tone = 'warn';
    title = '店铺登录态已保存，正在重连';
    text = '拼多多长连接尚未建立' + (ch.last_error ? '：' + friendlyError(ch.last_error) : '') +
      '。可以点「重连」或检查登录态是否过期。';
    actions = [['查看店铺','shops']];
  } else {
    el.style.display = 'none';
    return;
  }
  el.className = 'readiness ' + tone;
  el.style.display = 'flex';
  $('readiness-ico').textContent = tone === 'ok' ? '✓' : (tone === 'bad' ? '!' : '…');
  $('readiness-title').textContent = title;
  $('readiness-text').textContent = text;
  const box = $('readiness-actions');
  box.innerHTML = '';
  actions.forEach(([label, action]) => {
    const btn = document.createElement('button');
    btn.className = 'ghost small';
    btn.textContent = label;
    btn.dataset.action = action;
    box.appendChild(btn);
  });
  box.querySelectorAll('button').forEach(btn => {
    btn.addEventListener('click', async () => {
      if(btn.dataset.action === 'copy_steps'){
        const steps = [
          '拼多多客服权限开通步骤：',
          '1. 商家后台 → 多多客服 → 客服工具 → 多客服管理 → 添加客服：输入要用的拼多多账号；',
          '2. 或「店铺管理 → 子账号管理」给账号勾选「客服」权限；',
          '3. 多多客服 → 客服工具 → 分流设置：确认该账号不在「不分流」名单；',
          '4. 多多客服 → 在线状态：确认账号在线；',
          '5. 用该账号重新登录拼多多商家后台，再回面板重新登录/导入登录态。'
        ].join('\n');
        await copyPlainText(steps);
        toast('开通步骤已复制');
      } else {
        switchView(btn.dataset.action);
      }
    });
  });
}

function renderGuide(status){
  const saved = (status.shops || []).some(s=>s.cookie_saved || s.cookie) || !!status.cookie;
  $('copy-login-btn').textContent = saved ? '管理店铺' : '去登录店铺';
  $('guide-meta').textContent = status.llm?.enabled
    ? '已启用 AI，请用模拟问题测试，避免输入客户隐私'
    : '可以只用规则接待，登录后按配置自动回复';
}

function renderRisk(list){
  const cols = selectedShop === 'all' ? '86px 118px minmax(0,1fr)' : '86px 118px minmax(0,1fr)';
  const head = '<div class="thead" style="grid-template-columns:' + cols + '">'+
    '<span>时间</span><span>事件类型</span><span>详情</span></div>';
  if(!list.length){ $('risk').innerHTML = head + '<div class="empty">暂无风控事件</div>'; return; }
  const riskCols = '86px 118px minmax(0,1fr)';
  $('risk').innerHTML = head + list.slice(0,10).map(r => `
    <div class="tr" style="grid-template-columns:${riskCols}"><div class="mono">${esc(shortTime(r.created_at))}</div>
    <div><span class="tag neutral">${esc(RISK_LABEL[r.risk_type] || r.risk_type)}</span></div>
    <div class="cell-main"><div class="sub" title="${esc(formatRiskDetail(r.detail))}">${selectedShop==='all'?shopBadge(r.shop_id)+' · ':''}${esc(formatRiskDetail(r.detail))}</div></div></div>`).join('');
}

function renderInfo(s){
  const ch = s.channel || {};
  const rows = [
    ['店铺', s.shop || (selectedShop==='all' ? '全部店铺' : selectedShop)],
    ['连接状态', STATE_LABEL[ch.state] || ch.state || '未知'],
    ['连接时间', ch.connected_at || '—'],
    ['最近收消息', ch.last_frame_at || '—'],
    ['重连次数', ch.reconnects ?? 0],
    ['AI 模型', (s.llm && s.llm.enabled) ? s.llm.model : '未启用（关键词 / 默认回复）'],
    ['知识库', (s.knowledge?.snippets ?? 0) + ' 片段 / ' + (s.knowledge?.files ?? 0) + ' 文件'],
    ['规则数量', '关键词 ' + (s.rules?.keywords ?? 0) + ' · 转人工 ' + (s.rules?.transfers ?? 0) + ' · 黑名单 ' + (s.rules?.blacklist ?? 0)],
    ['登录态', s.cookie || '—'],
    ['客服在线', ch.online === true ? '在线接待' : (ch.online === false ? '未授权 / 离线' : '确认中')],
    ['在线错误', ch.online_error ? friendlyError(ch.online_error) : '无'],
    ['启动时间', s.started_at || '—'],
    ['最近错误', friendlyError(s.last_error)],
  ];
  $('info').innerHTML = rows.map(([k,v]) => `<div class="row"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');
}

function renderPolicy(s){
  const p = s.policy || {}; const bh = s.business_hours || {};
  const rows = [
    ['首响红线', num(p.first_response_seconds) + ' 秒（预警 ' + num(p.warn_seconds) + ' 秒）'],
    ['重复话术', '相似度 ≥ ' + (p.duplicate_threshold ?? '—') + ' 自动改写'],
    ['回复频率', '单会话 ' + (p.session_reply_limit ?? '—') + ' 条 / ' + Math.round((p.window_seconds||300)/60) + ' 分钟'],
    ['人工接管', (p.human_takeover_minutes ?? '—') + ' 分钟'],
    ['营业时间', bh.enabled ? (bh.start + ' ~ ' + bh.end) : '全天'],
    ['身份披露', p.disclosure_enabled ? '已启用（首条说明智能客服）' : '未启用'],
    ['告警通知', (s.alerts && s.alerts.enabled) ? ('已开启 · ' + s.alerts.format) : '未开启'],
    ['掉线告警', (s.alerts && s.alerts.enabled) ? ('掉线超过 ' + (s.alerts.offline_after_seconds || 120) + ' 秒推送到群') : '未开启'],
    ['服务心跳', (s.monitor && s.monitor.enabled) ? ('每 ' + Math.round((s.monitor.interval_seconds || 300) / 60) + ' 分钟上报一次') : '未配置'],
    ['面板访问', (s.server ? (s.server.host + ':' + s.server.port + (s.server.auth_required ? ' · 已启用令牌' : ' · 仅本机')) : '—')],
  ];
  $('policy').innerHTML = rows.map(([k,v]) => `<div class="row"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');
}

function renderInsights(data){
  const hourly = data.hourly || [];
  const max = Math.max(1, ...hourly.map(h => h.count));
  const total = hourly.reduce((sum, row) => sum + row.count, 0);
  const peak = hourly.find(row => row.count === max);
  $('hourly-summary').textContent = total+' 条'+(peak?' · 高峰 '+peak.hour.slice(-2)+':00':'')+' · 北京时间';
  $('hourly').innerHTML = hourly.slice(-24).map(h => {
    const label = h.hour.slice(-2);
    const text = esc(h.hour)+':00 · '+h.count+' 条';
    const state = !h.count ? 'zero' : h === peak ? 'peak' : '';
    return `<div class="bar ${state}" tabindex="0" aria-label="${text}" role="img" data-value="${h.count}"
      style="height:${Math.max(1, h.count/max*68)}px" title="${text}"><span>${esc(label)}</span></div>`;
  }).join('');

  const ranks = (items, render) => items.length ? items.map(render).join('') : '<div class="rank"><span class="r">暂无数据</span><span class="n">—</span></div>';
  $('transfer-reasons').innerHTML = ranks(data.transfer_reasons || [], x => `<div class="rank"><span class="r">${esc(x.reason)}</span><span class="n">${x.count}</span></div>`);
  $('top-rules').innerHTML = ranks(data.top_rules || [], x => `<div class="rank"><span class="r">${esc(x.rule_id)}</span><span class="n">${x.count}</span></div>`);
  $('gaps').innerHTML = ranks(data.knowledge_gaps || [], x => `<div class="rank"><span class="r" title="${esc(x.question)}">${esc(x.question)}</span><span class="n">${x.count}</span></div>`);
}

function renderQC(data){
  const hits = (data.hits || []).slice(0, 12);
  const summary = data.summary || {};
  $('qc-meta').textContent = '高 ' + (summary.high||0) + ' · 中 ' + (summary.medium||0) + ' · 低 ' + (summary.low||0) + ' · 扫描 ' + (data.scanned_conversations||0) + ' 会话';
  const head = '<div class="thead" style="grid-template-columns:56px minmax(0,1fr) 74px"><span>级别</span><span>命中</span><span class="num">店铺</span></div>';
  if(!hits.length){ $('qc').innerHTML = head + '<div class="empty">暂无质检命中</div>'; return; }
  const qcCols = '56px minmax(0,1fr) 74px';
  $('qc').innerHTML = head + hits.map((h,i) => {
    const level = h.severity === 'high' ? 'bad' : (h.severity === 'medium' ? 'warn' : 'neutral');
    const label = h.severity === 'high' ? '高' : (h.severity === 'medium' ? '中' : '低');
    return `<button class="tr" type="button" data-qc="${i}" title="查看 ${esc(h.nickname || h.uid)} 的会话" style="grid-template-columns:${qcCols}"><div><span class="tag ${level}">${label}</span></div>
      <div class="cell-main"><div class="name" style="font-weight:500">${esc(h.rule_name)}</div>
      <div class="sub" title="${esc(h.snippet || h.detail)}">${esc(h.snippet || h.detail)}</div></div>
      <div class="num">${shopBadge(h.shop_id)}</div></button>`;
  }).join('');
  $('qc').onclick=e=>{
    const button=e.target.closest('button[data-qc]');
    if(button)openCase(hits[Number(button.dataset.qc)]);
  };
}

const SIM_ACTIONS = {
  keyword: ['命中话术', 'good'],
  ai: ['AI 回复', 'good'],
  goods_specific: ['商品话术', 'good'],
  transfer: ['转人工', 'warn'],
  filtered: ['合规拦截', 'bad'],
  risk_blocked: ['风控拦截', 'bad'],
  off_hours: ['非工作时间', 'info'],
  default: ['默认回复', 'info'],
  no_match: ['未命中', 'neutral'],
  blacklisted: ['黑名单', 'bad']
};
const simFmt = v => Array.isArray(v) ? v.join('；') : (v && typeof v === 'object' ? JSON.stringify(v) : String(v ?? ''));

function renderSim(data){
  const out = $('sim-output');
  if(!data || data.error){
    out.innerHTML = '<div class="empty">测试失败：' + esc((data && data.error) || '服务返回为空') + '</div>';
    return;
  }
  const meta = SIM_ACTIONS[data.action] || [data.action || '未知动作', 'neutral'];
  const isTransfer = data.action === 'transfer';
  const should = isTransfer ? '<span class="tag warn">模拟转接</span>' : (data.should_reply
    ? '<span class="tag good">自动回复预览</span>' : '<span class="tag warn">不自动回复</span>');
  const content = String(data.preview ?? data.content ?? '').trim();
  const format = {TEXT:'文字',IMAGE:'图片',TRANSFER:'转接',NO_REPLY:'不回复'}[data.reply_type];
  const reasons = [];
  if(data.reason) reasons.push(data.reason);
  if(isTransfer && !data.violations?.length) reasons.push('售后/投诉/高风险问题会转人工，避免自动承诺。');
  if(data.violations?.length) reasons.push('触发合规规则：' + data.violations.join('；'));
  out.innerHTML = `
    <div class="sim-top">
      <span class="sim-action ${esc(meta[1])}">${esc(meta[0])}</span>
      ${should}
      <span class="tag neutral">${esc(format || data.reply_type || '文字')}</span>
      ${data.rule_id ? '<span class="tag info">规则 ' + esc(data.rule_id) + '</span>' : ''}
    </div>
    <div class="sim-block">
      <div class="label">${content ? '首轮回复预览' : '处理建议'}</div>
      <div class="sim-content">${content ? esc(content) : '<span class="meta">' + (isTransfer ? '建议转人工。实际转接取决于客服权限和在线状态。' : '本次没有自动回复内容。') + '</span>'}</div>
    </div>
    <dl class="sim-kv">
      <dt>原因</dt><dd>${esc(reasons.join(' ') || '无')}</dd>
      <dt>转接对象</dt><dd>${esc(simFmt(data.handoff) || '无')}</dd>
      <dt>命中规则</dt><dd>${esc(data.rule_id || '未命中具体规则')}</dd>
      <dt>合规检查</dt><dd>${esc(simFmt(data.compliance) || '无内容')}</dd>
      <dt>违规项</dt><dd>${esc(simFmt(data.violations) || '无')}</dd>
      <dt>店铺</dt><dd>${esc(data.shop_name || '当前店铺')}${data.shop_id ? '（' + esc(data.shop_id) + '）' : ''}</dd>
    </dl>
    <details class="sim-raw"><summary>查看原始 JSON</summary><pre>${esc(JSON.stringify(data, null, 2))}</pre></details>`;
}

let simulationId=0;
async function simulate(){
  const text = $('sim-input').value.trim();
  if(!text) return;
  const btn = $('sim-btn');
  if(btn.disabled)return;
  const id = ++simulationId;
  btn.disabled = true;
  btn.textContent = '推理中…';
  $('sim-output').innerHTML = '<div class="empty">推理中…</div>';
  try{
    const payload = {text};
    if(selectedShop !== 'all') payload.shop = selectedShop;
    const data = await apiPost('api/simulate', payload);
    if(id===simulationId)renderSim(data);
  }catch(e){
    if(id===simulationId)$('sim-output').innerHTML = '<div class="empty">测试失败，' + esc(e) + '</div>';
  }finally{
    if(id===simulationId){
      btn.disabled = false;
      btn.textContent = '运行测试';
    }
  }
}

$('copy-login-btn')?.addEventListener('click', () => {
  switchView('shops');
  toast('在「店铺与登录」里扫码或粘贴 Cookie，保存后自动生效');
});
$('guide-tips-btn')?.addEventListener('click', () => {
  switchView('testing');
});
$('sim-btn').addEventListener('click', simulate);
$('sim-input').addEventListener('keydown', e => { if(e.key === 'Enter') simulate(); });
document.querySelectorAll('[data-sim-text]').forEach(btn => {
  btn.addEventListener('click', () => {
    $('sim-input').value = btn.dataset.simText || '';
    simulate();
  });
});

// ===================== 网页设置中心 =====================
const $q = (sel) => document.querySelector(sel);
let currentView = 'overview';
let shopsCache = { shops: [], capability: {} };
let settingsCache = null;
let loginState = { shopId: '', mode: 'browser', sessionId: null, timer: null };

async function requestJSON(path, options = {}) {
  const resp = await fetch(path, {cache:'no-store', ...options});
  const data = await resp.json().catch(() => null);
  if (resp.status === 401) {
    location.replace(location.pathname + location.hash);
    throw new Error('会话已过期，请重新登录');
  }
  if (!resp.ok || data === null) {
    throw new Error(data?.message || data?.error || ('请求异常（' + resp.status + '）'));
  }
  return data;
}
function apiGet(path, options) { return requestJSON(path, options); }
function apiPost(path, payload) {
  return requestJSON(path, {method:'POST', headers:{'Content-Type':'application/json'},
                            body:JSON.stringify(payload || {})});
}
let toastTimer = null;
function toast(message, type) {
  const el = $('toast');
  el.textContent = message;
  el.className = 'toast show ' + (type || 'ok');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = 'toast'; }, 4200);
}
// ---------- 店铺与登录 ----------
async function loadShops() {
  try {
    shopsCache = await apiGet('api/shops');
    renderShopCards(shopsCache);
  } catch (e) {
    $('shop-cards').innerHTML = '<div class="empty">加载失败：' + esc(e.message) + '</div>';
  }
}
function renderShopCards(payload) {
  const shops = payload.shops || [];
  const cap = payload.capability || {};
  renderChromeCard(cap);
  const box = $('shop-cards');
  if (!shops.length) {
    box.innerHTML = '<div class="empty">还没有店铺，先在下面添加一个</div>';
    return;
  }
  let loginHint;
  if (cap.qr_login && !cap.browser_login) {
    loginHint = '服务器没有桌面，但已安装 Chrome：点店铺卡片「服务器扫码登录」会显示二维码，' +
      '用手机拼多多商家版 App 扫码即可；也可以本机登录后导出登录态导入。';
  } else if (!cap.chrome_found) {
    loginHint = '当前环境没有检测到 Chrome：可以点右侧「运行环境」安装，' +
      '或在本机登录后「导出登录态」→ 服务器「导入登录态」，也可以粘贴 Cookie。';
  } else {
    loginHint = cap.message || '当前无法直接打开登录窗口：请用粘贴 Cookie 或导入登录态。';
  }
  const noChromeNotice = cap.browser_login || document.body.classList.contains('demo-mode') ? '' :
    '<div class="setup-banner" style="grid-column:1/-1;margin:0 0 4px">' +
    '<div class="txt"><strong>登录提示：</strong>' + loginHint + '</div></div>';
  box.innerHTML = noChromeNotice + shops.map(shop => {
    const runtime = shop.runtime || {};
    const channel = runtime.channel || {};
    const connected = !!channel.connected;
    const online = channel.online;
    const tone = !shop.enabled ? 'neutral'
      : (connected ? (online === false ? 'warn' : 'good') : (shop.cookie_saved ? 'warn' : 'bad'));
    const statusText = !shop.enabled ? '已停用'
      : (connected ? (online === false ? '已连接 · 待授权' : (online === true ? '在线接待' : '已连接'))
        : (shop.cookie_saved ? '等待重连' : '未登录'));
    const loginText = shop.cookie_saved
      ? ('已保存登录态' + (shop.cookie_age_hours != null ? '（' + shop.cookie_age_hours + ' 小时前）' : ''))
      : '还没有登录';
    const browserDisabled = cap.browser_login ? '' : 'disabled title="当前环境没有桌面 Chrome，请用服务器扫码或粘贴 Cookie"';
    const loginButton = cap.browser_login
      ? '<button class="small" data-act="browser" data-shop="' + esc(shop.id) + '">扫码登录</button>'
      : (cap.qr_login
        ? '<button class="small" data-act="qr" data-shop="' + esc(shop.id) + '">服务器扫码登录</button>'
        : '<button class="small" data-act="browser" data-shop="' + esc(shop.id) + '" ' + browserDisabled + '>扫码登录</button>');
    const exportDisabled = shop.cookie_saved ? '' : 'disabled title="先扫码登录或粘贴 Cookie，再导出登录态"';
    const reconnect = connected ? '' : '<button class="ghost small" data-act="reload" data-shop="' + esc(shop.id) + '">重连</button>';
    return '<div class="shop-card ' + (connected ? 'logged' : (shop.enabled ? 'offline' : 'disabled')) + '">' +
      '<div class="row1"><div><h4>' + esc(shop.name) + '</h4><div class="sid">店铺 ID：' + esc(shop.id) + '</div></div>' +
      '<span class="tag ' + tone + '">' + statusText + '</span></div>' +
      '<div class="meta">' + esc(loginText) + '<br/>连接状态：' +
        esc(connected ? (online === false ? '已连接长连接，但客服权限未开通' : (online === true ? '已连接，在线接待' : '已连接长连接'))
          : '未连接') + '</div>' +
      '<div class="actions">' +
      loginButton +
      '<button class="ghost small" data-act="cookie" data-shop="' + esc(shop.id) + '">粘贴 Cookie</button>' +
      '<button class="ghost small" data-act="export" data-shop="' + esc(shop.id) + '" ' + exportDisabled + '>导出登录态</button>' +
      '<button class="ghost small" data-act="import" data-shop="' + esc(shop.id) + '">导入登录态</button>' +
      reconnect +
      '<button class="ghost small" data-act="' + (shop.enabled ? 'disable' : 'enable') + '" data-shop="' + esc(shop.id) + '">' + (shop.enabled ? '停用' : '启用') + '</button>' +
      '<button class="ghost small" data-act="delete" data-shop="' + esc(shop.id) + '">删除</button>' +
      '</div></div>';
  }).join('');
  box.querySelectorAll('button[data-act]').forEach(btn => {
    btn.addEventListener('click', () => shopAction(btn.dataset.act, btn.dataset.shop));
  });
}
async function shopAction(act, shopId) {
  try {
    if (act === 'browser') {
      openLoginModal(shopId, 'browser');
    } else if (act === 'cookie') {
      openLoginModal(shopId, 'cookie');
    } else if (act === 'qr') {
      openLoginModal(shopId, 'qr');
    } else if (act === 'export') {
      openExportModal(shopId);
    } else if (act === 'import') {
      openImportModal(shopId);
    } else if (act === 'reload') {
      const result = await apiPost('api/service/reload', {});
      toast(result.online_shops > 0 ? '已重新连接店铺' : '已重新加载，但店铺还没登录', result.online_shops > 0 ? 'ok' : 'err');
      await loadShops(); load();
    } else if (act === 'enable' || act === 'disable') {
      const result = await apiPost('api/shops/update', {shop_id: shopId, enabled: act === 'enable'});
      renderShopCards({shops: result.shops, capability: shopsCache.capability});
      toast(act === 'enable' ? '店铺已启用' : '店铺已停用');
      load();
    } else if (act === 'delete') {
      if (!confirm('确定删除店铺「' + shopId + '」吗？登录态文件不会自动删除。')) return;
      const result = await apiPost('api/shops/delete', {shop_id: shopId});
      renderShopCards({shops: result.shops, capability: shopsCache.capability});
      toast('店铺已删除');
      load();
    }
  } catch (e) {
    toast(e.message, 'err');
  }
}

// ---------- 退出登录 / 地址栏令牌清理 ----------
$('logout-btn')?.addEventListener('click', async () => {
  try {
    await apiPost('api/auth/logout', {});
    location.replace('./');
  } catch (e) { toast('退出未完成，请重试。'+e.message,'err'); }
});
try {
  const current = new URL(location.href);
  if (current.searchParams.has('token')) {
    current.searchParams.delete('token');
    const query = current.searchParams.toString();
    history.replaceState(null, '', current.pathname + (query ? '?' + query : '') + current.hash);
  }
} catch (e) { /* 老浏览器忽略 */ }

// ---------- 运行环境 · Chrome ----------
function renderChromeCard(cap) {
  const state = $('chrome-state');
  if (!state) return;
  const help = $('chrome-help');
  const installBtn = $('chrome-install-btn');
  const progress = $('chrome-progress');
  if (!cap) return;
  if (cap.browser_login) {
    state.textContent = '可用';
    help.innerHTML = '已检测到 Chrome：<br/><span style="word-break:break-all">' +
      esc(cap.chrome_path || cap.chrome || '') + '</span>' +
      (cap.chrome_version ? '<br/>版本：' + esc(cap.chrome_version) : '');
    installBtn.style.display = 'none';
  } else if (cap.chrome_found) {
    if (cap.qr_login) {
      state.textContent = '可二维码登录';
      help.textContent = '服务器没有桌面，但已安装 Chrome：在店铺卡片点「服务器扫码登录」，' +
        '面板会显示二维码，用手机拼多多商家版 App 扫码即可。';
    } else {
      state.textContent = '已安装 · 不可用';
      help.textContent = cap.message ||
        '已检测到 Chrome，但当前无法启动；请安装运行库或使用导入登录态。';
    }
    installBtn.style.display = 'none';
  } else {
    state.textContent = '未检测到';
    if (cap.display_available === false) {
      help.textContent = '当前服务器没有图形界面（DISPLAY），即使安装 Chrome 也无法弹窗扫码。' +
        '推荐在本机登录后「导出登录态」，再到服务器「导入登录态」；也可以直接粘贴 Cookie。';
      installBtn.style.display = 'none';
    } else {
      help.textContent = '当前电脑没有检测到 Chrome。可以一键下载（约 150MB，无需 root），' +
        '或在本机登录后「导出登录态」到服务器「导入登录态」。';
      installBtn.style.display = cap.install_supported ? '' : 'none';
      installBtn.disabled = false;
      installBtn.textContent = '一键下载 Chrome';
    }
  }
  if (cap.browser_login && progress) progress.style.display = 'none';
}

async function refreshChromeStatus() {
  try {
    const cap = await apiGet('api/login/capability');
    renderChromeCard(cap);
  } catch (e) {
    const state = $('chrome-state');
    if (state) state.textContent = '检测失败';
  }
}

function pollChromeInstall() {
  setTimeout(async () => {
    const progress = $('chrome-progress');
    const installBtn = $('chrome-install-btn');
    try {
      const session = await apiGet('api/login/chrome/session');
      progress.style.display = '';
      progress.textContent = session.message + (session.percent != null ? '（' + session.percent + '%）' : '');
      if (session.state === 'success') {
        toast('Chrome 下载完成，已可以使用扫码登录');
        installBtn.disabled = false;
        await refreshChromeStatus();
        await loadShops();
        return;
      }
      if (session.state === 'failed' || session.state === 'idle') {
        if (session.state === 'failed') toast(session.message || 'Chrome 下载失败', 'err');
        installBtn.disabled = false;
        installBtn.textContent = '重新下载 Chrome';
        return;
      }
      pollChromeInstall();
    } catch (e) {
      progress.textContent = '查询下载进度失败：' + e.message;
      installBtn.disabled = false;
    }
  }, 1500);
}

$('chrome-refresh-btn')?.addEventListener('click', refreshChromeStatus);
$('chrome-install-btn')?.addEventListener('click', async () => {
  const installBtn = $('chrome-install-btn');
  const progress = $('chrome-progress');
  installBtn.disabled = true;
  installBtn.textContent = '正在下载…';
  progress.style.display = '';
  progress.textContent = '正在准备下载 Chrome（约 150MB，请保持页面打开）…';
  try {
    await apiPost('api/login/chrome/install', {});
    pollChromeInstall();
  } catch (e) {
    progress.textContent = '下载失败：' + e.message;
    installBtn.disabled = false;
    installBtn.textContent = '重新下载 Chrome';
    toast(e.message, 'err');
  }
});

// ---------- 登录弹窗 ----------
function openLoginModal(shopId, mode) {
  loginState = { shopId: shopId, mode: mode, sessionId: null, timer: null };
  $('login-title').textContent = '登录店铺：' + shopId;
  $('login-modal').classList.add('show');
  $('login-state').textContent = '等待操作…';
  ['login-step-browser', 'login-step-scan', 'login-step-save'].forEach(id => {
    const el = $(id); if (el) el.className = 'login-step';
  });
  const qrImage = $('login-qr-image');
  if (qrImage) { qrImage.removeAttribute('src'); qrImage.style.display = 'none'; }
  if ($('login-qr-state')) $('login-qr-state').textContent = '还没有生成二维码';
  if ($('start-qr-login-btn')) $('start-qr-login-btn').disabled = false;
  if ($('refresh-qr-login-btn')) $('refresh-qr-login-btn').disabled = false;
  const qrSwitch = $('switch-qr-login');
  if (qrSwitch) qrSwitch.style.display = (shopsCache.capability && shopsCache.capability.qr_login) ? '' : 'none';
  setLoginMode(mode);
}
function closeLoginModal() {
  $('login-modal').classList.remove('show');
  $('login-cookie-text') && ($('login-cookie-text').value = '');
  if (loginState.timer) clearTimeout(loginState.timer);
  loginState.timer = null;
  const sessionId = loginState.sessionId;
  loginState.sessionId = '';
  if (sessionId && loginState.mode === 'qr') {
    apiPost('api/login/qr/cancel', {session_id: sessionId}).catch(() => {});
  }
}
function setLoginMode(mode) {
  loginState.mode = mode;
  $('login-browser-panel').style.display = mode === 'browser' ? '' : 'none';
  $('login-cookie-panel').style.display = mode === 'cookie' ? '' : 'none';
  $('login-qr-panel').style.display = mode === 'qr' ? '' : 'none';
  $('switch-browser-login').classList.toggle('ghost', mode !== 'browser');
  $('switch-cookie-login').classList.toggle('ghost', mode !== 'cookie');
  $('switch-qr-login').classList.toggle('ghost', mode !== 'qr');
}
$('login-close')?.addEventListener('click', closeLoginModal);
$('login-modal')?.addEventListener('click', (e) => { if (e.target === $('login-modal')) closeLoginModal(); });
$('switch-browser-login')?.addEventListener('click', () => setLoginMode('browser'));
$('switch-cookie-login')?.addEventListener('click', () => setLoginMode('cookie'));
$('switch-qr-login')?.addEventListener('click', () => setLoginMode('qr'));
$('start-browser-login-btn')?.addEventListener('click', async () => {
  try {
    const stepBrowser = $('login-step-browser');
    if (stepBrowser) stepBrowser.className = 'login-step active';
    $('login-state').textContent = '正在打开 Chrome 登录窗口…';
    const session = await apiPost('api/login/browser', {shop_id: loginState.shopId});
    loginState.sessionId = session.session_id;
    $('login-state').textContent = '已打开登录窗口，请在 Chrome 中扫码登录（完成后会自动保存）';
    if (stepBrowser) stepBrowser.className = 'login-step done';
    const scan = $('login-step-scan'); if (scan) scan.className = 'login-step active';
    pollLogin();
  } catch (e) {
    $('login-state').textContent = '无法打开浏览器：' + e.message + '。请改用「粘贴 Cookie」。';
    toast(e.message, 'err');
  }
});
function pollLogin() {
  if (!loginState.sessionId) return;
  loginState.timer = setTimeout(async () => {
    try {
      const session = await apiGet('api/login/sessions/' + loginState.sessionId);
      if (session.state === 'success') {
        const scan = $('login-step-scan'); if (scan) scan.className = 'login-step done';
        const save = $('login-step-save'); if (save) save.className = 'login-step active';
        $('login-state').textContent = '登录成功，正在应用登录态…';
        await apiPost('api/service/reload', {});
        const save2 = $('login-step-save'); if (save2) save2.className = 'login-step done';
        toast('登录成功，店铺已上线');
        closeLoginModal();
        await loadShops(); load();
      } else if (session.state === 'failed') {
        const scan = $('login-step-scan'); if (scan) scan.className = 'login-step fail';
        $('login-state').textContent = '登录失败：' + session.message + '。可以重试，或改用粘贴 Cookie。';
      } else {
        $('login-state').textContent = '等待扫码登录…（' + session.elapsed_seconds + ' 秒）';
        pollLogin();
      }
    } catch (e) {
      $('login-state').textContent = '查询登录状态失败：' + e.message;
    }
  }, 1500);
}
async function startQrLogin(force) {
  const button = $('start-qr-login-btn');
  const refreshBtn = $('refresh-qr-login-btn');
  button.disabled = true;
  refreshBtn.disabled = true;
  if (force && loginState.sessionId) {
    try {
      await apiPost('api/login/qr/cancel', {session_id: loginState.sessionId});
    } catch (e) { /* 旧会话可能已结束 */ }
    loginState.sessionId = '';
    if (loginState.timer) clearTimeout(loginState.timer);
  }
  $('login-qr-state').textContent = force ? '正在结束旧会话并生成新二维码…' : '正在启动服务器 Chrome，请稍候…';
  try {
    const session = await apiPost('api/login/qr', {shop_id: loginState.shopId});
    loginState.sessionId = session.session_id;
    if (session.reused) {
      $('login-qr-state').textContent = '已恢复上一次的二维码；如无法扫描请点「重新生成二维码」';
    } else {
      $('login-qr-state').textContent = session.message || '正在生成二维码…';
    }
    pollQrLogin();
  } catch (e) {
    $('login-qr-state').textContent = '启动失败：' + e.message + '；可点「重新生成二维码」重试';
    button.disabled = false;
    refreshBtn.disabled = false;
    toast(e.message, 'err');
  }
}

$('start-qr-login-btn')?.addEventListener('click', () => startQrLogin(false));
$('refresh-qr-login-btn')?.addEventListener('click', () => startQrLogin(true));

function pollQrLogin() {
  if (!loginState.sessionId) return;
  loginState.timer = setTimeout(async () => {
    try {
      const session = await apiGet('api/login/sessions/' + loginState.sessionId);
      const image = $('login-qr-image');
      if (session.qr_image) {
        image.src = 'data:image/png;base64,' + session.qr_image;
        image.style.display = 'block';
      }
      $('login-qr-state').textContent = session.message +
        (session.remaining_seconds != null ? '（剩余 ' + Math.round(session.remaining_seconds) + ' 秒）' : '');
      if (session.state === 'success') {
        $('login-qr-state').textContent = '登录成功，正在应用登录态…';
        loginState.sessionId = '';
        await apiPost('api/service/reload', {});
        toast('扫码登录成功，店铺已上线');
        closeLoginModal();
        await loadShops(); load();
      } else if (session.state === 'failed' || session.state === 'cancelled') {
        $('login-qr-state').textContent = (session.message || '扫码登录未完成') +
          '；点「重新生成二维码」可以重新开始';
        $('start-qr-login-btn').disabled = false;
        $('refresh-qr-login-btn').disabled = false;
        loginState.sessionId = '';
        if (session.state === 'failed') toast(session.message || '扫码登录失败', 'err');
      } else {
        pollQrLogin();
      }
    } catch (e) {
      $('login-qr-state').textContent = '查询二维码状态失败：' + e.message;
      $('start-qr-login-btn').disabled = false;
    }
  }, 1500);
}

$('save-cookie-btn')?.addEventListener('click', async () => {
  const cookie = $('login-cookie-text').value.trim();
  if (!cookie) { toast('请先粘贴 Cookie', 'err'); return; }
  try {
    $('login-state').textContent = '正在校验并保存 Cookie…';
    const result = await apiPost('api/login/cookie', {shop_id: loginState.shopId, cookie: cookie});
    let message = '登录成功，已保存 ' + result.cookies + ' 个 Cookie';
    if (result.warnings && result.warnings.length) message += '（注意：' + result.warnings[0] + '）';
    toast(message);
    closeLoginModal();
    await loadShops(); load();
  } catch (e) {
    $('login-state').textContent = '登录失败：' + e.message;
    toast(e.message, 'err');
  }
});
// ---------- 登录态导出 / 导入（本机登录 → 服务器免 Chrome） ----------
let exportData = null;
let importShopId = '';

async function copyPlainText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) {
    const helper = document.createElement('textarea');
    helper.value = text;
    helper.style.position = 'fixed';
    helper.style.opacity = '0';
    document.body.appendChild(helper);
    helper.select();
    try { return document.execCommand('copy'); } finally { helper.remove(); }
  }
}

function openExportModal(shopId) {
  exportData = null;
  $('export-title').textContent = '导出登录态 · ' + shopId;
  $('export-code').value = '';
  $('export-state').textContent = '正在读取登录态…';
  $('export-modal').classList.add('show');
  apiGet('api/login/export?shop_id=' + encodeURIComponent(shopId))
    .then(result => {
      exportData = result;
      $('export-code').value = result.code;
      $('export-state').textContent =
        '已保存 ' + result.cookies + ' 个 Cookie（' + (result.saved_at || '时间未知') + '）。' +
        '把登录码或文件带到服务器面板的「导入登录态」即可，' + result.warning;
    })
    .catch(err => {
      $('export-state').textContent = '导出失败：' + err.message;
      toast(err.message, 'err');
    });
}

function closeExportModal() {
  $('export-modal').classList.remove('show');
}

$('export-close')?.addEventListener('click', closeExportModal);
$('export-modal')?.addEventListener('click', (event) => {
  if (event.target === $('export-modal')) closeExportModal();
});
$('export-copy-btn')?.addEventListener('click', async () => {
  if (!exportData) { toast('还没有读取到登录态', 'err'); return; }
  const button = $('export-copy-btn');
  const ok = await copyPlainText($('export-code').value);
  if (ok) {
    button.textContent = '已复制 ✓';
    toast('登录码已复制，粘贴到服务器面板即可');
    setTimeout(() => { button.textContent = '复制登录码'; }, 2500);
  } else {
    $('export-code').select();
    toast('复制失败，请手动全选复制', 'err');
  }
});
$('export-download-btn')?.addEventListener('click', () => {
  if (!exportData) { toast('还没有读取到登录态', 'err'); return; }
  const blob = new Blob([exportData.file_text], {type: 'application/json;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = exportData.filename || ('pdd-login-' + exportData.shop_id + '.json');
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
  toast('登录态文件已下载');
});

function openImportModal(shopId) {
  importShopId = shopId;
  $('import-title').textContent = '导入登录态 · ' + shopId;
  $('import-text').value = '';
  $('import-file').value = '';
  $('import-state').textContent = '等待导入…';
  $('import-modal').classList.add('show');
}

function closeImportModal() {
  $('import-modal').classList.remove('show');
}

$('import-close')?.addEventListener('click', closeImportModal);
$('import-modal')?.addEventListener('click', (event) => {
  if (event.target === $('import-modal')) closeImportModal();
});
$('import-file')?.addEventListener('change', (event) => {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    $('import-text').value = String(reader.result || '');
    $('import-state').textContent = '已选择文件：' + file.name;
  };
  reader.onerror = () => { $('import-state').textContent = '读取文件失败，请直接粘贴登录码'; };
  reader.readAsText(file, 'utf-8');
});
$('import-btn')?.addEventListener('click', async () => {
  const text = $('import-text').value.trim();
  if (!text) { toast('请先粘贴登录码，或选择导出的登录态文件', 'err'); return; }
  const button = $('import-btn');
  button.disabled = true;
  $('import-state').textContent = '正在校验并导入登录态…';
  try {
    const result = await apiPost('api/login/import', {shop_id: importShopId, text: text});
    let message = '导入成功，已保存 ' + result.cookies + ' 个 Cookie';
    if (result.session_valid) message += '，登录态有效';
    if (result.warnings && result.warnings.length) message += '（' + result.warnings[0] + '）';
    $('import-state').textContent = message;
    toast('登录态已导入，店铺正在上线');
    closeImportModal();
    await loadShops(); load();
  } catch (e) {
    $('import-state').textContent = '导入失败：' + e.message;
    toast(e.message, 'err');
  } finally {
    button.disabled = false;
  }
});

$('add-shop-btn')?.addEventListener('click', async () => {
  const id = $('new-shop-id').value.trim();
  const name = $('new-shop-name').value.trim();
  if (!id) { toast('填写店铺 ID，例如 shop-a', 'err'); return; }
  try {
    const result = await apiPost('api/shops/add', {id: id, name: name || id});
    $('new-shop-id').value = ''; $('new-shop-name').value = '';
    renderShopCards({shops: result.shops, capability: shopsCache.capability});
    toast('店铺已添加，现在可以登录了');
    load();
  } catch (e) { toast(e.message, 'err'); }
});
$('shops-refresh')?.addEventListener('click', () => { loadShops(); load(); });

// ---------- 系统设置 ----------
async function loadSettings() {
  try {
    const data = await apiGet('api/settings');
    settingsCache = data.settings;
    fillSettings(data.settings);
    $('settings-state').textContent = '修改完记得点「保存并生效」。';
  } catch (e) {
    toast('加载设置失败：' + e.message, 'err');
  }
}
function fillSettings(s) {
  if (!s) return;
  const llm = s.llm || {}, behavior = s.behavior || {}, bh = s.business_hours || {};
  const alerts = s.alerts || {}, server = s.server || {};
  $('set-llm-enabled').checked = !!llm.enabled;
  $('set-llm-base').value = llm.base_url || '';
  $('set-llm-model').value = llm.model || '';
  $('set-llm-key').value = '';
  $('set-llm-key').placeholder = llm.api_key_set ? ('已配置' + (llm.api_key_hint || '') + '，留空不修改') : 'sk-...';
  $('set-llm-tokens').value = llm.max_tokens || 400;
  $('set-llm-temp').value = llm.temperature == null ? 0.6 : llm.temperature;
  $('llm-state').textContent = llm.enabled ? (llm.api_key_set ? 'AI 已启用，Key 已配置' : 'AI 已启用，但还没填 Key') : 'AI 未启用';
  $('set-default-reply').value = behavior.default_reply || '';
  $('set-no-match').value = behavior.no_match || 'human';
  $('set-max-chars').value = behavior.max_reply_chars || 180;
  $('set-delay').value = behavior.reply_delay_seconds == null ? 2 : behavior.reply_delay_seconds;
  $('set-jitter').value = behavior.reply_delay_jitter == null ? 2 : behavior.reply_delay_jitter;
  $('set-takeover').value = behavior.human_takeover_minutes == null ? 15 : behavior.human_takeover_minutes;
  $('set-max-replies').value = behavior.max_auto_replies_per_conversation || 12;
  $('set-bh-enabled').checked = !!bh.enabled;
  $('set-bh-start').value = bh.start || '09:00';
  $('set-bh-end').value = bh.end || '22:00';
  $('set-bh-reply').value = bh.off_hours_reply || '';
  $('set-alerts-enabled').checked = !!alerts.enabled;
  $('set-alert-format').value = alerts.format || 'dingtalk';
  $('set-alert-webhook').value = '';
  $('set-alert-webhook').placeholder = alerts.webhook_set ? ('已配置' + (alerts.webhook_hint || '') + '，留空不修改') : 'https://...';
  $('set-alert-offline').value = alerts.offline_after_seconds || 120;
  $('alert-state').textContent = alerts.enabled ? (alerts.webhook_set ? '告警已启用' : '告警已启用，但还没填 Webhook') : '告警未启用';
  $('set-server-port').value = server.port || 38617;
  $('set-server-host').value = server.host || '127.0.0.1';
  $('set-server-token').value = '';
  $('set-server-token').placeholder = server.auth_required ? '已设置访问令牌，留空不修改' : '未设置（仅本机访问时可不设）';
}
$('reload-settings-btn')?.addEventListener('click', () => loadSettings());
$('save-settings-btn')?.addEventListener('click', async () => {
  const payload = {
    llm: {
      enabled: $('set-llm-enabled').checked,
      base_url: $('set-llm-base').value.trim(),
      model: $('set-llm-model').value.trim(),
      max_tokens: Number($('set-llm-tokens').value || 400),
      temperature: Number($('set-llm-temp').value || 0.6)
    },
    behavior: {
      default_reply: $('set-default-reply').value,
      no_match: $('set-no-match').value,
      max_reply_chars: Number($('set-max-chars').value || 180),
      reply_delay_seconds: Number($('set-delay').value || 0),
      reply_delay_jitter: Number($('set-jitter').value || 0),
      human_takeover_minutes: Number($('set-takeover').value || 0),
      max_auto_replies_per_conversation: Number($('set-max-replies').value || 12)
    },
    business_hours: {
      enabled: $('set-bh-enabled').checked,
      start: $('set-bh-start').value.trim(),
      end: $('set-bh-end').value.trim()
    },
    alerts: {
      enabled: $('set-alerts-enabled').checked,
      format: $('set-alert-format').value,
      offline_after_seconds: Number($('set-alert-offline').value || 120)
    },
    server: {
      port: Number($('set-server-port').value || 38617),
      host: $('set-server-host').value.trim()
    }
  };
  const key = $('set-llm-key').value.trim();
  if (key) payload.llm.api_key = key;
  const webhook = $('set-alert-webhook').value.trim();
  if (webhook) payload.alerts.webhook_url = webhook;
  const token = $('set-server-token').value.trim();
  if (token) payload.server.auth_token = token;
  try {
    $('settings-state').textContent = '正在保存并应用…';
    const result = await apiPost('api/settings', payload);
    settingsCache = result.settings;
    fillSettings(result.settings);
    $('settings-state').textContent = result.restart_required
      ? '已保存。端口/令牌需要重启程序后生效；其它设置已生效。'
      : '已保存并生效 ✅';
    toast(result.restart_required ? '已保存（端口/令牌需重启生效）' : '设置已保存并生效');
    load();
  } catch (e) {
    $('settings-state').textContent = '保存失败：' + e.message;
    toast(e.message, 'err');
  }
});
$('test-llm-btn')?.addEventListener('click', async () => {
  $('llm-state').textContent = '正在测试…';
  try {
    const result = await apiPost('api/settings/test-llm', {});
    $('llm-state').textContent = '连接成功（' + result.model + '）：' + result.reply;
    toast('AI 连接成功');
  } catch (e) {
    $('llm-state').textContent = '连接失败：' + e.message;
    toast(e.message, 'err');
  }
});
$('test-alert-btn')?.addEventListener('click', async () => {
  $('alert-state').textContent = '正在发送…';
  try {
    await apiPost('api/settings/test-alert', {});
    $('alert-state').textContent = '测试告警已发送，请查看群消息';
    toast('测试告警已发送');
  } catch (e) {
    $('alert-state').textContent = '发送失败：' + e.message;
    toast(e.message, 'err');
  }
});

// ---------- 话术与知识库 ----------
let styleOptions = null;
let selectedStyle = 'warm';

let contentLoaded = false;
let loadingContent = false;
async function loadContent() {
  if (loadingContent || contentLoaded) return;
  loadingContent = true;
  try {
    const [persona, knowledge] = await Promise.all([
      apiGet('api/content/persona'), apiGet('api/content/knowledge'),
      loadKeywords(), loadStyleOptions()
    ]);
    if (!unsaved.has('persona')) {
      $('persona-text').value = persona.text || '';
      $('persona-state').textContent = '已加载';
    }
    renderKnowledgeFiles(knowledge.files || []);
    if (knowledge.files?.length && !unsaved.has('knowledge')) {
      await openKnowledgeFile(knowledge.files[0].name);
    }
    contentLoaded = true;
  } catch (e) {
    toast('加载话术 / 知识库失败，' + e.message, 'err');
  } finally { loadingContent = false; }
}

async function loadStyleOptions() {
  try {
    styleOptions = await apiGet('api/content/style/options');
    renderStyleOptions(styleOptions);
  } catch (e) {
    const grid = $('style-grid');
    if (grid) grid.innerHTML = '<div class="empty">风格选项加载失败：' + esc(e.message) + '</div>';
  }
}

function renderStyleOptions(data) {
  const grid = $('style-grid');
  const presets = data.presets || [];
  if (!presets.length) { grid.innerHTML = '<div class="empty">暂时没有可用风格</div>'; return; }
  if (!presets.some(item => item.id === selectedStyle)) selectedStyle = presets[0].id;
  grid.innerHTML = presets.map(item =>
    '<button type="button" class="style-tile ' + (item.id === selectedStyle ? 'active' : '') + '" data-style="' + esc(item.id) + '">' +
    '<span class="name"><span class="dot3" style="background:' + esc(item.color || '#2563eb') + '"></span>' + esc(item.name) + '</span>' +
    '<span class="desc">' + esc(item.tagline || item.description || '') + '</span></button>'
  ).join('');
  grid.querySelectorAll('.style-tile').forEach(btn => {
    btn.setAttribute('aria-pressed', String(btn.classList.contains('active')));
    btn.addEventListener('click', () => {
      selectedStyle = btn.dataset.style;
      grid.querySelectorAll('.style-tile').forEach(item => {
        item.classList.toggle('active', item === btn);
        item.setAttribute('aria-pressed', String(item === btn));
      });
      const preset = (styleOptions.presets || []).find(item => item.id === selectedStyle);
      if (preset) $('style-state').textContent = '已选择「' + preset.name + '」，点下方按钮应用';
    });
  });
  const typeSelect = $('style-shop-type');
  if (typeSelect && !typeSelect.options.length) {
    (data.shop_types || []).forEach(value => typeSelect.add(new Option(value, value)));
  }
  const addressSelect = $('style-address');
  if (addressSelect && !addressSelect.options.length) {
    (data.addresses || []).forEach(item => addressSelect.add(new Option(item.label, item.id)));
  }
  const emojiSelect = $('style-emoji');
  if (emojiSelect && !emojiSelect.options.length) {
    (data.emojis || []).forEach(item => emojiSelect.add(new Option(item.label, item.id)));
    emojiSelect.value = 'some';
  }
  const nameInput = $('style-shop-name');
  if (nameInput && !nameInput.value && currentShops.length) {
    nameInput.value = currentShops[0].shop_name || currentShops[0].name || '';
  }
  const preset = (styleOptions.presets || []).find(item => item.id === selectedStyle);
  if (preset && $('style-state').textContent === '选择一种风格即可') {
    $('style-state').textContent = '已选择「' + preset.name + '」，点下方按钮应用';
  }
}

$('style-apply-btn')?.addEventListener('click', async () => {
  if (unsaved.has('persona') && !confirm('应用风格会替换未保存的人设，确定继续？')) return;
  const button = $('style-apply-btn');
  const resultBox = $('style-result');
  if (!styleOptions) { toast('风格选项还没加载完，请稍后再试', 'err'); return; }
  button.disabled = true;
  button.textContent = '正在生成…';
  $('style-state').textContent = '正在生成客服人设和默认回复…';
  try {
    const result = await apiPost('api/content/style/apply', {
      style: selectedStyle,
      shop_name: $('style-shop-name').value.trim(),
      shop_type: $('style-shop-type').value,
      address: $('style-address').value,
      emoji: $('style-emoji').value,
      examples: $('style-examples').value
    });
    $('persona-text').value = result.persona || '';
    $('persona-state').textContent = '已由一键风格更新';
    unsaved.delete('persona');
    $('style-state').textContent = '✅ 已应用「' + result.style_name + '」' +
      (result.backup ? '（原人设已备份）' : '');
    resultBox.style.display = '';
    resultBox.innerHTML = '<b>已自动完成：</b><br/>' +
      '· 生成并保存客服人设（' + (result.persona || '').length + ' 字）<br/>' +
      '· 默认回复：' + esc(result.default_reply || '') + '<br/>' +
      '· 单条字数上限：' + (result.max_chars || '') + ' 字' +
      (result.warnings && result.warnings.length ? '<br/>⚠️ ' + esc(result.warnings.join('；')) : '') +
      '<div class="style-preview" style="margin-top:10px">' + esc((result.persona || '').slice(0, 600)) + '</div>';
    toast('AI 客服风格已一键适配');
  } catch (e) {
    $('style-state').textContent = '应用失败：' + e.message;
    toast(e.message, 'err');
  } finally {
    button.disabled = false;
    button.textContent = '一键适配并保存';
  }
});

$('guide-style-btn').addEventListener('click', () => switchView('content'));
function renderKnowledgeFiles(files) {
  const box = $('knowledge-files');
  if (!files.length) { box.innerHTML = '<div class="empty">还没有知识库文件</div>'; return; }
  box.innerHTML = files.map(file => '<button class="file-item plain" data-file="' + esc(file.name) + '">' +
    '<span>' + esc(file.name) + '</span><span class="meta">' + file.size + ' 字节 · ' + esc(file.modified_at) + '</span></button>').join('');
  box.querySelectorAll('.file-item').forEach(item => {
    item.addEventListener('click', () => openKnowledgeFile(item.dataset.file));
  });
}
let knowledgeRequest = 0;
async function openKnowledgeFile(name) {
  if (unsaved.has('knowledge') && !confirm('切换文件会丢弃当前知识库中未保存的修改，确定继续？')) return;
  const request = ++knowledgeRequest;
  try {
    const data = await apiGet('api/content/knowledge?file=' + encodeURIComponent(name));
    if (request !== knowledgeRequest) return;
    unsaved.delete('knowledge');
    $('knowledge-name').value = data.name;
    $('knowledge-text').value = data.text || '';
    $('knowledge-state').textContent = '正在编辑：' + data.name;
    document.querySelectorAll('.file-item').forEach(item => {
      item.classList.toggle('active', item.dataset.file === name);
    });
  } catch (e) { toast(e.message, 'err'); }
}
$('knowledge-save-btn')?.addEventListener('click', async () => {
  const name = $('knowledge-name').value.trim();
  if (!name) { toast('先填写文件名，例如 shipping.md', 'err'); return; }
  try {
    const text = $('knowledge-text').value;
    await apiPost('api/content/knowledge', {name, text});
    if (name !== $('knowledge-name').value.trim() || text !== $('knowledge-text').value) return;
    unsaved.delete('knowledge');
    $('knowledge-state').textContent = '已保存：' + name;
    toast('知识库已保存并生效');
    const knowledge = await apiGet('api/content/knowledge');
    renderKnowledgeFiles(knowledge.files || []);
  } catch (e) { toast(e.message, 'err'); }
});
$('knowledge-template-btn')?.addEventListener('click', async () => {
  const button = $('knowledge-template-btn');
  button.disabled = true;
  $('knowledge-state').textContent = '正在生成商品/售后标准模板…';
  try {
    const result = await apiPost('api/content/knowledge/templates', {});
    const created = result.created || [];
    const skipped = result.skipped || [];
    const knowledge = await apiGet('api/content/knowledge');
    renderKnowledgeFiles(knowledge.files || []);
    if (created.length) {
      await openKnowledgeFile(created[0]);
      $('knowledge-state').textContent = '已生成：' + created.join('、') + '（请按真实商品/政策填写）';
      toast('已生成商品/售后模板，请替换里面的占位内容');
    } else {
      $('knowledge-state').textContent = '模板已存在：' + skipped.join('、') + '，未覆盖原文件';
      toast('模板文件已存在，未覆盖');
    }
  } catch (e) {
    $('knowledge-state').textContent = '生成失败：' + e.message;
    toast(e.message, 'err');
  } finally {
    button.disabled = false;
  }
});

$('persona-save-btn')?.addEventListener('click', async () => {
  try {
    const text = $('persona-text').value;
    await apiPost('api/content/persona', {text});
    if (text !== $('persona-text').value) return;
    unsaved.delete('persona');
    $('persona-state').textContent = '已保存并生效';
    toast('人设已保存并生效');
  } catch (e) { toast(e.message, 'err'); }
});
$('lint-btn')?.addEventListener('click', async () => {
  try {
    const result = await apiGet('api/service/lint');
    renderLint(result);
  } catch (e) { toast(e.message, 'err'); }
});
function renderLint(report) {
  const box = $('lint-state');
  let html = '检查结果：<b>' + (report.ok ? '通过 ✅' : '发现风险 ❌') + '</b><br/>';
  if (report.issues && report.issues.length) {
    html += report.issues.slice(0, 8).map(issue =>
      '· [' + esc(issue.category) + '] ' + esc(issue.matched) + '（' + esc(issue.source) + '）').join('<br/>');
  } else {
    html += '本次检查未命中内置风险规则。';
  }
  box.innerHTML = html;
}
