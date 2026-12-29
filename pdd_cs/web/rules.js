// 只在当前标签页保留编辑中的内容，不把话术、买家资料或密钥写入浏览器存储。
const unsaved = new Set();
const library = {rows:[], revision:null, page:0, size:5, undo:null, busy:false};
const ruleNumber = index => '#' + String(index+1).padStart(3, '0');
const keywordText = row => {
  const raw = row.keywords ?? row.keyword ?? '';
  return Array.isArray(raw) ? raw.join('|') : String(raw);
};

function editSection(name) {
  for (const btn of document.querySelectorAll('[data-content]')) {
    const selected = btn.dataset.content === name;
    btn.setAttribute('aria-pressed', String(selected));
    $(btn.getAttribute('aria-controls')).hidden = !selected;
  }
}

document.querySelectorAll('[data-content]').forEach(btn => {
  btn.onclick = () => editSection(btn.dataset.content);
});
$('try-rule').onclick = () => switchView('testing');
for (const id of ['knowledge-name','knowledge-text','persona-text']) {
  $(id).addEventListener('input', () => {
    const section = id.split('-')[0];
    if (section === 'knowledge') knowledgeRequest++;
    unsaved.add(section);
    $(section+'-state').textContent = '有未保存的修改';
  });
}
window.addEventListener('beforeunload', event => {
  if (!unsaved.size) return;
  event.preventDefault();
  event.returnValue = '';
});

function setRulesBusy(busy) {
  library.busy = busy;
  $('kw-save-btn').disabled = busy || library.revision == null || document.body.classList.contains('demo-mode');
  $('kw-add-btn').disabled = busy || library.revision == null;
  $('kw-reload-btn').disabled = busy;
  $('kw-undo-btn').disabled = busy;
  $('kw-list').inert = busy;
  $('kw-list').setAttribute('aria-busy', String(busy));
}
function ruleState(message) {
  $('kw-state').textContent = message;
  $('kw-state').classList.toggle('changed',unsaved.has('rules'));
}
function markRuleChange() {
  unsaved.add('rules');
  ruleState(document.body.classList.contains('demo-mode') ? '演示修改，不会保存' : '有未保存的修改');
}
async function loadKeywords() {
  if (library.busy) return;
  if (unsaved.has('rules') && !confirm('重新加载会覆盖未保存的话术修改，确定继续？')) return;
  setRulesBusy(true);
  try {
    const data = await apiGet('api/rules/keywords');
    library.rows = data.rules;
    library.revision = data.revision;
    library.undo = null;
    unsaved.delete('rules');
    ruleState('已加载');
    filterRules();
  } catch (error) {
    ruleState('加载失败，请重试');
    toast(error.message, 'err');
  } finally { setRulesBusy(false); }
}

function ruleCard(row, index) {
  const number = ruleNumber(index);
  const match = row.match || 'fuzzy';
  const options = [['fuzzy','包含关键词'],['exact','精确匹配'],['regex','正则表达式']];
  const type = String(row.reply_type || 'TEXT').toUpperCase();
  const id = row.id || 'kw-'+(index+1);
  return `<article class="rule-row" data-row="${index}" aria-label="话术 ${number}">
    <div class="rule-meta">
      <span class="rule-number">${number}</span>
      <strong class="rule-id" title="${esc(id)}">${esc(id)}</strong>
      <span class="rule-type">${type==='IMAGE'?'图片回复':'文字回复'}</span>
      <label class="rule-enabled"><input type="checkbox" data-k="enabled" ${row.enabled===false?'':'checked'}>启用</label>
      <button class="plain small rule-del" data-del="${index}" aria-label="删除话术 ${number}">删除</button>
    </div>
    <div class="rule-fields">
      <label class="field"><span>关键词</span>
        <textarea data-k="keywords" rows="3" placeholder="例如 发货|几天发">${esc(keywordText(row))}</textarea></label>
      <label class="field"><span>${type==='IMAGE'?'图片地址':'回复内容'}</span>
        <textarea data-k="reply" rows="3" placeholder="输入回复内容">${esc(row.reply)}</textarea></label>
    </div>
    <div class="rule-options">
      <select data-k="match" aria-label="匹配方式 ${number}">${options.map(([value,label])=>
        `<option value="${value}" ${match===value?'selected':''}>${label}</option>`).join('')}</select>
      <label>优先级 <input type="number" data-k="priority" step="1" value="${esc(row.priority??100)}"></label>
      <details><summary>更多设置</summary>
        <div class="rule-extra">
          <label class="field"><span>规则 ID</span><input data-k="id" value="${esc(row.id)}" placeholder="${esc(id)}"></label>
          <label class="field"><span>备注</span><input data-k="note" value="${esc(row.note)}"></label>
          <label class="field"><span>跟进话术</span><textarea rows="2" data-k="followup">${esc(row.followup)}</textarea></label>
        </div>
      </details>
    </div>
  </article>`;
}

function renderKeywords() {
  const query = $('kw-search').value.trim().toLowerCase();
  const state = $('kw-filter').value;
  const found = [];
  let enabled = 0;
  library.rows.forEach((row,index) => {
    const active = row.enabled !== false;
    if (active) enabled++;
    if (state!=='all' && active!==(state==='enabled')) return;
    if (query && ![ruleNumber(index),row.id||'kw-'+(index+1),keywordText(row),row.reply,row.note,row.followup]
        .some(v=>String(v??'').toLowerCase().includes(query))) return;
    found.push(index);
  });
  const last = Math.max(0,Math.ceil(found.length/library.size)-1);
  library.page = Math.min(last,Math.max(0,library.page));
  const start = library.page*library.size;
  const current = found.slice(start,start+library.size);
  $('kw-count').textContent = enabled+' 启用 / 共 '+library.rows.length+' 条';
  $('kw-list').innerHTML = current.map(index=>ruleCard(library.rows[index],index)).join('') ||
    '<div class="empty">没有符合条件的话术</div>';
  $('kw-prev').disabled = library.page===0;
  $('kw-next').disabled = library.page===last;
  $('kw-undo-btn').hidden = !library.undo;
  $('kw-page').textContent = found.length ?
    '第 '+(start+1)+'–'+(start+current.length)+' 条 / 共 '+found.length+' 条' : '0 条';
}
function filterRules() {
  library.page = 0;
  renderKeywords();
}
function showRule(index) {
  $('kw-search').value = '';
  $('kw-filter').value = 'all';
  library.page = Math.floor(index/library.size);
  renderKeywords();
  const field = $('kw-list').querySelector(`[data-row="${index}"] [data-k="keywords"]`);
  if (field) field.focus();
}

$('kw-list').addEventListener('input', event => {
  const field = event.target;
  if (!field.dataset.k || library.busy) return;
  const index = Number(field.closest('[data-row]').dataset.row);
  const row = library.rows[index];
  row[field.dataset.k] = field.type==='checkbox' ? field.checked : field.value;
  markRuleChange();
  if (field.dataset.k==='enabled') renderKeywords();
  if (field.dataset.k==='id') {
    const label = field.closest('.rule-row').querySelector('.rule-id');
    label.title = label.textContent = field.value || 'kw-'+(index+1);
  }
});
$('kw-list').addEventListener('click', event => {
  const del = event.target.closest('[data-del]');
  if (!del || library.busy) return;
  const index = Number(del.dataset.del);
  const [row] = library.rows.splice(index,1);
  library.undo = {index, row};
  markRuleChange();
  renderKeywords();
});
$('kw-undo-btn').onclick = () => {
  if (!library.undo) return;
  const {index,row} = library.undo;
  library.rows.splice(index,0,row);
  library.undo = null;
  markRuleChange();
  showRule(index);
};
$('kw-add-btn').onclick = () => {
  library.rows.push({keywords:'',reply:'',enabled:true,match:'fuzzy',priority:100});
  markRuleChange();
  showRule(library.rows.length-1);
};
$('kw-search').oninput = filterRules;
$('kw-filter').onchange = filterRules;
$('kw-reload-btn').onclick = loadKeywords;
for (const [id,delta] of [['kw-prev',-1],['kw-next',1]]) {
  $(id).onclick = () => {
    library.page += delta;
    renderKeywords();
    $('content-rules').scrollIntoView({block:'start'});
  };
}
$('kw-save-btn').onclick = async () => {
  if (library.busy || !library.revision) return;
  const index = library.rows.findIndex(row => !keywordText(row).trim() || !String(row.reply??'').trim()
    || !/^-?\d+$/.test(String(row.priority??100)));
  if (index!==-1) {
    showRule(index);
    ruleState('请补齐 '+ruleNumber(index)+' 的关键词、回复和整数优先级');
    return;
  }
  setRulesBusy(true);
  try {
    const result = await apiPost('api/rules/keywords', {rules:library.rows,revision:library.revision});
    library.revision = result.revision;
    library.undo = null;
    unsaved.delete('rules');
    ruleState('已保存 '+result.count+' 条话术');
    renderKeywords();
    toast('话术已保存并生效');
    if (result.lint) renderLint(result.lint);
    load();
  } catch (error) {
    ruleState('保存失败，'+error.message);
    toast(error.message,'err');
  } finally { setRulesBusy(false); }
};
