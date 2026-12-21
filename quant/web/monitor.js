// Match the worker identity used by task detail, including a restarted process's PID.
const clientOf = id => id.slice(0,id.lastIndexOf('/'))
const processId = ex => ex.host+'/'+ex.slot+'-'+ex.pid
const mib = bytes => bytes/1048576
let sampleRevision = 0

// Assign once per batch, before filtering. A restarted slot has a new PID.
const workerColors = new Map()
const workerPalette = ['#2174d4','#00a67d','#9653d9','#df792a','#ba4464','#1598ae','#91812f','#435396']
function registerWorkers(ids) {
  for (const id of [...ids].sort((a,b)=>a.localeCompare(b,'en',{numeric:true}))) {
    const i = workerColors.size
    if (!workerColors.has(id)) workerColors.set(id,workerPalette[i] || 'hsl('+i*137+' 65% 45%)')
  }
}

function workerLabel(id) {
  const slot = id.slice(0,id.lastIndexOf('-'))
  const duplicate = [...workerColors.keys()].some(k=>k!==id && k.startsWith(slot+'-'))
  return slot.replace(/\/(\d+)$/,' / W$1') + (duplicate ? ' · PID '+id.split('-').pop() : '')
}

function workerLink(id,action) {
  const button = node('button',workerLabel(id))
  button.className = 'worker-link'
  button.style.setProperty('--key',workerColors.get(id))
  button.title = 'PID '+id.split('-').pop()+' · 查看资源曲线'
  button.onclick = action
  return button
}

function pickOptions(select,all,values,value=select.value,label=v=>v) {
  select.replaceChildren(new Option(all,''),...values.map(v=>new Option(label(v),v)))
  if (values.includes(value)) select.value = value
}

function workerTable(ids,tasks,series) {
  const workers = new Map(ids.map(id=>[id,{done:0,total:0,failed:0,active:[]}]))
  for (const task of tasks) {
    const w = workers.get(processId(task))
    w.total++
    if (task.state==='done') w.done++
    if (task.state==='failed') w.failed++
    if (task.state==='running') w.active.push(task.stage_label+' · '+task.name)
  }
  const hosts = new Set(ids.map(clientOf))
  el('execution-count').textContent = hosts.size+' 个 Client · '+ids.length+' 个 Worker'
  const grid = table(['Worker','当前任务','末次 CPU','末次常驻内存','完成 / 分配','失败','状态'],ids.map(id=>{
    const w = workers.get(id), last = series.get(id)?.at(-1)
    return ['',w.active.join('、') || '—',last ? Math.round(last.cpu)+'%':'—',
      last ? Math.round(mib(last.rss))+' MiB':'—',w.done+' / '+w.total,w.failed,
      w.active.length ? '计算中':running ? '本批暂无在算任务':'已结束']
  }))
  Array.from(grid.tBodies[0].rows).forEach((row,i)=>{
    const id = ids[i]
    row.cells[0].append(workerLink(id,()=>{
      const select = el('worker-pick')
      select.value = select.value===id ? '' : id
      select.onchange()
    }))
  })
  el('machines').replaceChildren(ids.length ? grid : node('p','暂无 Worker 分配记录'))
  el('capacity').textContent = running ? latestGraph.hosts.filter(h=>!el('client-pick').value || h.host===el('client-pick').value)
    .map(h=>h.host+' · '+h.slots+' 个槽位 · 调度可用 '+h.memory_mb+' MiB').join('　') : ''
}

async function loadSamples(focus='') {
  const run = currentRun, revision = ++sampleRevision
  const client = el('client-pick'), worker = el('worker-pick'), period = el('period')
  const panel = el('monitor')
  if (panel.dataset.run !== run) {
    client.onchange = worker.onchange = period.onchange = el('reset-monitor').onclick = null
    panel.dataset.run = run
    client.replaceChildren()
    worker.replaceChildren()
    period.value = '0'
    for (const id of ['machines','execution-count','capacity','summary']) el(id).replaceChildren()
    el('plots').replaceChildren()
    el('sample-note').textContent = '正在读取进程采样…'
  }
  let rows = [], error = ''
  try {
    rows = await get('/runs/'+run+'/samples')
  } catch (e) {
    error = '采样读取失败，'+e.message
  }
  if (revision!==sampleRevision || currentRun!==run || !onPage('monitor')) return
  const tasks = latestGraph.tasks.map(t=>({...latestGraph.execution[t.name],state:t.state,name:t.name,stage_label:t.stage_label})).filter(t=>t.host)
  const ids = [...new Set([...tasks.map(processId),...rows.map(r=>r.worker)])].sort()
  registerWorkers(ids)
  pickOptions(client,'全部 Client',[...new Set(ids.map(clientOf))],focus ? clientOf(focus):client.value)
  if (focus) period.value = '0'
  function draw() {
    const list = ids.filter(id=>!client.value || clientOf(id)===client.value)
    pickOptions(worker,'全部 Worker',list,focus || worker.value,workerLabel)
    focus = ''
    const matches = id => worker.value ? id===worker.value : list.includes(id)
    const selected = tasks.filter(t=>matches(processId(t)))
    const end = Number(rows.at(-1)?.ms || 0)
    const start = Math.max(Number(rows.length===12000 ? rows[0].ms:0),period.value==='0'?0:end-period.value*1000)
    const series = new Map()
    for (const row of rows) {
      if (!matches(row.worker) || row.ms<start) continue
      if (!series.has(row.worker)) series.set(row.worker,[])
      series.get(row.worker).push(row)
    }
    const latest = [...series.values()].map(s=>s.at(-1)).filter(s=>end-s.ms<2500)
    const mean = (key,scale,suffix) => latest.length ?
      Math.round(latest.reduce((sum,r)=>sum+Number(r[key]),0)/latest.length/scale)+suffix:'—'
    const metrics = [['末次平均 CPU',mean('cpu',1,'%')],['末次平均常驻内存',mean('rss',1048576,' MiB')],
      ['已完成任务',selected.filter(t=>t.state==='done').length],['执行中任务',selected.filter(t=>t.state==='running').length]]
    el('summary').replaceChildren(...metrics.map(([label,value])=>{
      const box = node('div',label)
      box.append(node('strong',value))
      return box
    }))
    el('plots').replaceChildren()
    if (series.size) {
      el('plots').append(plot(series,start,end,'cpu','进程 CPU','%'),plot(series,start,end,'rss','常驻内存','MiB'))
    }
    el('sample-note').textContent = error || (series.size ?
      '横轴为批次开始后的秒数。100% CPU 表示占用一个逻辑核心。'+
      (rows.length===12000?'当前显示最近 12,000 条采样。':'') :
      '此范围暂无进程采样。旧批次或短于采样间隔的任务仍可查看执行记录。')
    workerTable(list.filter(matches),selected,series)
  }
  client.onchange = () => {worker.value='';draw()}
  worker.onchange = period.onchange = draw
  el('reset-monitor').onclick = () => {client.value=worker.value='';period.value='0';draw()}
  draw()
}

function plot(series,start,end,key,title,unit) {
  const panel = node('div',''), head = node('div',''), legend = node('div','')
  head.className = 'row'
  head.append(node('h3',title+' ('+unit+')'),legend)
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg')
  svg.setAttribute('viewBox','0 0 500 200')
  const value = r => key==='cpu'? Number(r.cpu):mib(r.rss)
  const max = Math.max(key==='cpu'?100:4,Math.ceil(Math.max(...[...series.values()].flat().map(value))/40)*40)
  const x = ms => 45+428*(ms-start)/Math.max(1,end-start)
  const y = r => 170-150*value(r)/max
  function mark(tag,attrs,text='') {
    const element = document.createElementNS(svg.namespaceURI,tag)
    for (const [k,v] of Object.entries(attrs)) element.setAttribute(k,v)
    element.textContent = text
    svg.append(element)
    return element
  }
  for (let i=0;i<=4;i++) {
    const h=170-37.5*i
    mark('path',{d:'M45 '+h+'H473',stroke:'#e6e9ee'})
    mark('text',{x:37,y:h+4,'text-anchor':'end'},max*i/4)
    mark('text',{x:45+i*107,y:191,'text-anchor':'middle'},Number(((start+(end-start)*i/4)/1000).toFixed(1))+'s')
  }
  const firstSamples = new Map()
  for (const [id,points] of series) {
    const host = clientOf(id)
    firstSamples.set(host,Math.min(firstSamples.get(host) ?? Infinity,points[0].ms))
  }
  if (start===0 && firstSamples.size===2) {
    const [[,first],[name,time]] = [...firstSamples].sort((a,b)=>a[1]-b[1])
    if (time-first>1500) {
      mark('path',{d:'M'+x(time)+' 18V170',stroke:'#aab4c3','stroke-dasharray':'3 3'})
      mark('text',{x:x(time),y:12,'text-anchor':x(time)>340?'end':'start'},name.slice(0,18)+' 首次采样')
    }
  }
  for (const [id,points] of [...series].sort(([a],[b])=>a.localeCompare(b))) {
    const color = workerColors.get(id)
    const label = node('span',workerLabel(id))
    label.title = id
    label.style.setProperty('--key',color)
    legend.append(label)
    const d = points.map((r,j)=>(!j || r.ms-points[j-1].ms>2500?'M':'L')+x(r.ms).toFixed(2)+' '+y(r).toFixed(2)).join('')
    mark('path',{d,fill:'none',stroke:color,'stroke-width':1.65})
    const last = points.at(-1)
    mark('circle',{cx:x(last.ms),cy:y(last),r:3,fill:color})
  }
  const cursor = mark('path',{stroke:'#919baa','stroke-dasharray':'3 3'})
  const tip = node('small','')
  svg.onpointermove = event => {
    const px = new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM().inverse()).x
    const ms = start+Math.max(0,Math.min(1,(px-45)/428))*(end-start)
    cursor.setAttribute('d','M'+x(ms)+' 20V170')
    const lines = [(ms/1000).toFixed(1)+'s']
    for (const [id,points] of series) {
      const nearest = points.reduce((a,b)=>Math.abs(a.ms-ms)<Math.abs(b.ms-ms)?a:b)
      if (Math.abs(nearest.ms-ms)<1100) lines.push(workerLabel(id)+'  '+value(nearest).toFixed(1)+unit)
    }
    tip.textContent = lines.join('\n')
    tip.style.left = px<250?'49%':'4%'
  }
  svg.onpointerleave = () => {cursor.removeAttribute('d');tip.textContent=''}
  panel.append(head,svg,tip)
  return panel
}
