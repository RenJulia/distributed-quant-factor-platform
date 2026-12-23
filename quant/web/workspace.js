const paths={
menu:'M3 4h18v16H3z M9 4v16',graph:'M3 10h5v5H3z M16 3h5v5h-5z M16 16h5v5h-5z M8 12h4V6h4 M12 12v6h4',cpu:'M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3',logs:'M4 4h16v16H4z M8 9l3 3-3 3m5 0h3',fit:'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',plus:'M5 12h14M12 5v14',minus:'M5 12h14',close:'M6 6l12 12M6 18L18 6',arrow:'M5 12h14m-6-6 6 6-6 6',time:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l4 2',full:'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5 M4 4l5 5m6 6 5 5',refresh:'M20 10a8 8 0 1 0-1 7M20 4v6h-6'}
const icon=(k,size=17)=>'<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[k]+'"/></svg>'
const glyph={
db:'<ellipse cx="18" cy="8" rx="13" ry="5"/><path d="M5 9v18c0 7 26 7 26 0V9"/><path stroke="white" stroke-width="2" fill="none" d="M5 9c0 7 26 7 26 0M5 17c0 7 26 7 26 0"/>',
fx:'<path d="M26 5c-9-4-10 3-12 14S11 33 5 30M8 14h14M22 20l9 11m0-11-9 11" stroke="currentColor" stroke-width="3.4" stroke-linecap="round" fill="none"/>',
rank:'<rect x="4" y="18" width="6" height="13" rx="1.6"/><rect x="15" y="11" width="6" height="20" rx="1.6"/><rect x="26" y="4" width="6" height="27" rx="1.6"/>',
turn:'<path d="M5 16A13 13 0 0128 10l2 3m0-9v9h-9m10 7A13 13 0 018 26l-2-3m0 9v-9h9" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" fill="none"/>',
report:'<path d="M5 3h17l8 8v22H5Z" opacity=".17"/><path d="M6 3h16l8 8v22H6ZM21 3v10h9M11 26l5-6 4 3 5-6" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round" fill="none"/>',
layers:'<path d="M18 2 35 11 18 20 1 11ZM1 18l4-2 13 7 13-7 4 2-17 9zM1 25l4-2 13 7 13-7 4 2-17 9z"/>',
trend:'<path d="M3 27l10-12 6 6L32 6m-10 0h10v10" stroke="currentColor" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round" fill="none"/>',
split:'<path d="M4 18h8c7 0 4-11 12-11h7m-6-5 6 5-6 5M11 18c7 0 6 11 13 11h7m-6-5 6 5-6 5" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>',
pie:'<path d="M16 4a14 14 0 1016 16H16Z"/><path d="M20 2v14h14A14 14 0 0020 2" opacity=".6"/>',
filter:'<path d="M3 5h30L21 19v10l-6 3V19Z"/>'}
const tones={db:'#4588dd',fx:'#8460d2',rank:'#eb9232',turn:'#3d8bdc',report:'#259c7d',layers:'#9766db',trend:'#28a084',split:'#e58138',pie:'#547fda',filter:'#d78237'}

function glyphSvg(key,size=24) {
  return '<svg width="'+size+'" height="'+size+'" viewBox="0 0 36 36" color="'+tones[key]+'" fill="currentColor">'+glyph[key]+'</svg>'
}

function symbolFor(name) {
  return glyphSvg(/topk/i.test(name)?'turn':/regime/i.test(name)?'split':'fx')
}

function onPage(section) {
  return !el('reports').hidden && el('reports').dataset.section === section
}

function showReports(show,section='topology',worker='') {
  el('reports').hidden = !show
  el('reports').dataset.section = section
  el('submit-research').hidden = show
  for (const button of el('side').querySelectorAll(':scope > button')) {
    const selected = show ? button.dataset.section === section : button.id === 'edit-tab'
    button.setAttribute('aria-current',selected)
    if (selected) el('page-name').textContent = el('crumb').textContent = button.textContent
  }
  if (show && latestGraph) {
    if (section==='topology') renderGraph(latestGraph,currentRun)
    if (section==='monitor') loadSamples(worker)
  }
  window.scrollTo(0,0)
}

function runLabel(run) {
  const names = (run.titles || [run.title || '']).map(t => t.replace(/（故障演练）$/, ''))
  const matches = list => list.length === names.length && list.every(t => names.includes(t))
  const independent = ['成交额放大','低下行风险','上涨频率']
  const topk = 'Topk-Dropout 轮换'
  const alpha = '日频 Alpha158 · 多周期轮动'
  const regime = '市场风格轮动 · 15 条因子分支'
  const mixed = matches([...independent,'动量','低风险','反转','多因子',topk])
  let label = names.filter(Boolean).join('、') || '未命名策略'
  if (matches(independent)) label = 'A 独立并行 · ' + label
  else if (matches([alpha])) label = 'B1 子任务 · ' + alpha
  else if (matches([regime])) label = 'B2 子任务 · ' + regime
  else if (mixed)
    label = 'C1 八策略混合 · 独立三项与五种选股策略'
  else if (matches([alpha,topk,regime])) label = 'C2 联合轮动 · Alpha158、TopK、市场风格'
  const status = run.state === 'failed' ? '有失败 · ' : ''
  const prefix = run.reused ? '续算 · ' : run.titles?.some(t => t.endsWith('（故障演练）')) ? '故障演练 · ' : ''
  if (prefix && mixed) label = 'D 八策略混合'
  return status + prefix + label
}

function recentRuns(runs) {
  el('recent').replaceChildren(...runs.slice(0,6).map(run=>{
    const title = run.strategy_count>1 ? run.strategy_count+' 策略联合回测' : run.title || run.dataset
    const btn = node('button',title)
    btn.dataset.state = run.state || ''
    btn.value = run.id
    btn.title = run.dataset+' · '+run.created+' · '+run.id
    btn.append(node('small',run.created.slice(5,16)+' · '+run.id.slice(0,6)))
    btn.onclick = () => {
      el('runs').value = run.id
      el('runs').onchange()
      if (el('reports').hidden) showReports(true)
    }
    return btn
  }))
}

function markRun(state) {
  for (const button of el('recent').children) {
    button.setAttribute('aria-current',button.value === currentRun)
    if (button.value === currentRun) button.dataset.state = state
  }
}

function bindWorkspace() {
  el('db-icon').innerHTML = glyphSvg('db',21)
  for (const btn of document.querySelectorAll('[data-icon]')) {
    const key = btn.dataset.icon
    btn.insertAdjacentHTML('afterbegin',key==='report' ? glyphSvg('report',17) : icon(key))
    if (btn.dataset.section) btn.onclick = () => showReports(true,btn.dataset.section)
  }
  el('collapse').onclick = () => document.querySelector('.shell').classList.toggle('collapsed')
  el('edit-tab').onclick = () => showReports(false)
}

const strokes = {failed:'#d24641',done:'#13a279',running:'#377efa',blocked:'#df8928',memory:'#c88921'}
function stageArt(task) {
  const name = task.stage_label
  const key = /报告|结果/.test(name) ? 'report' : /读取|行情|数据源/.test(name) ? 'db' :
    /回测|组合|权重/.test(name) ? 'pie' : /排序|排名|标准化/.test(name) ? 'rank' :
    /过滤|选股|筛选/.test(name) ? 'filter' : /换仓|轮动/.test(name) ? 'turn' :
    /清洗|合成|合并/.test(name) ? 'layers' : /趋势|收益/.test(name) ? 'trend' : task.members ? 'split':'fx'
  const color = strokes[task.state] || '#b9c3ce'
  const mark = {done:'M50 54l3 3 6-7',failed:'M51 51l6 6m0-6-6 6',running:'M50 54a4 4 0 1 1 4 4'}[task.state]
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="68" height="68"><g transform="translate(16 15)" color="'+tones[key]+'" fill="currentColor">'+glyph[key]+'</g>'+
    (mark?'<path d="'+mark+'" fill="none" stroke="'+color+'" stroke-width="2.5" stroke-linecap="round"/>':'')+'</svg>'
  const title = Array.from(name)
  const label = (title.length>11 ? title.slice(0,10).join('')+'…':name)+'\n'+task.label.split('\n').pop()
  return {color,label,task,image:'data:image/svg+xml;base64,'+btoa(svg)}
}

function compareReturns(reports) {
  const rows = reports.filter(r=>Number.isFinite(r.result?.cumulative))
  const chart = node('div','')
  chart.className = 'returns'
  chart.append(node('h3','累计收益'))
  const max = Math.max(.00001,...rows.map(r=>Math.abs(r.result.cumulative)))
  for (const {title,result} of rows) {
    const row = node('div',''), track = node('div',''), bar = node('div','')
    const v = result.cumulative
    bar.style.width = Math.abs(v)/max*50+'%'
    bar.style[v<0?'right':'left'] = '50%'
    if (v<0) bar.style.background = '#db635a'
    track.append(bar)
    row.append(node('span',title),track,node('b',(100*v).toFixed(2)+'%'))
    chart.append(row)
  }
  return chart
}
