const stateLabel = {
  preview:'待提交', waiting:'等待上游', pending:'排队', ready:'排队', offline:'等待计算资源',
  memory:'等待可用资源', running:'计算中', done:'已完成', failed:'失败', blocked:'受阻'
}
const stateColor = {
  preview:'#e1f3ef', waiting:'#e5eceb', pending:'#e5eceb', ready:'#e5eceb', offline:'#e5eceb',
  memory:'#f8dfac', running:'#badcf8', done:'#bce6d4', failed:'#f4c9c6', blocked:'#ffdfb9'
}
let view

// Read only the declared JSON literal. Selecting a file never runs its Python code.
function parameterSchema(source, name) {
  const declaration = source.match(/^PARAMETER_SCHEMA[ \t]*=[ \t]*/m)
  if (!declaration) return null
  const literal = source.slice(declaration.index + declaration[0].length)
  const invalid = reason => { throw Error(name+' 的 PARAMETER_SCHEMA '+reason) }
  let schema
  try {
    const block = literal.match(/^\{[^\r\n]*\}[ \t]*\r?$|^\{[\s\S]*?\n\}[ \t]*\r?$/m)
    if (!block || block.index !== 0) throw Error()
    schema = JSON.parse(block[0])
  } catch {
    invalid('须为 JSON 格式的字典，多行时最后的 } 须顶格。')
  }
  const fields = schema.fields
  if (!fields || typeof fields !== 'object' || Array.isArray(fields) || !Object.keys(fields).length)
    invalid('缺少 fields 参数定义')
  for (const [key,f] of Object.entries(fields)) {
    if (!key || !f || typeof f.label !== 'string' || !f.label.trim() ||
        !['integer','integers','number','text'].includes(f.type)) invalid('字段 '+key+' 缺少名称或类型不支持')
    if (f.type === 'text') {
      if (typeof f.default !== 'string' || !f.default) invalid(key+' 需要文本默认值')
      continue
    }
    const values = f.type === 'integers' ? f.default : [f.default]
    if (!Array.isArray(values) || !values.length ||
        [f.min,f.max].some(n => n !== undefined && !Number.isFinite(n)) ||
        values.some(n => !(f.type === 'number' ? Number.isFinite(n) : Number.isSafeInteger(n)) ||
          n < f.min || n > f.max)) invalid(key+' 的默认值或范围无效')
  }
  return schema
}

function renderParameters(card, schema) {
  const grid = card.querySelector('.params-grid')
  for (const [key,f] of Object.entries(schema.fields)) {
    const label = node('label',f.label)
    const input = document.createElement('input')
    input.name = key
    input.required = true
    const list = f.type === 'integers'
    if (!list && f.type !== 'text') {
      input.type = 'number'
      input.step = f.type === 'integer' ? '1' : 'any'
      if (f.min !== undefined) input.min = f.type === 'integer' ? Math.ceil(f.min) : f.min
      if (f.max !== undefined) input.max = f.max
    }
    input.value = list ? f.default.join(', ') : f.default
    label.append(input)
    const help = [f.help, list && '多个整数用逗号分隔。'].filter(Boolean).join(' ')
    if (help) label.append(node('small',help))
    grid.append(label)
  }
}

function formParams(card, schema, name) {
  const params = Object.fromEntries(Array.from(card.querySelectorAll('input'), input => {
    const f = schema.fields[input.name]
    let value = input.value
    if (f.type === 'integers') {
      const items = value.split(/[,，]/).map(item => item.trim())
      value = items.map(Number)
      if (items.includes('') || value.some(n => !Number.isSafeInteger(n) || n < f.min || n > f.max))
        throw Error(name+' 的「'+f.label+'」请填写范围内的整数，用逗号分隔')
    } else if (f.type !== 'text') value = input.valueAsNumber
    return [input.name,value]
  }))
  return params
}

function renderFields() {
  const fields = el('field-market').selectedOptions[0]?.fields || []
  const search = el('field-search').value.trim().toLowerCase()
  const rows = fields.filter(f => (f.name+' '+f.description).toLowerCase().includes(search))
  el('field-count').textContent = fields.length ? rows.length+' / '+fields.length+' 个字段' : ''
  el('field-info').textContent = !fields.length ? (el('field-market').value ?
    '该版本未提供完整行情字典。' : '连接平台后即可浏览各市场的行情字段。') :
    rows.length ? '原始行情和 clean 清洗结果中，volume 表示成交量，amount 表示成交额。' : '没有匹配的字段，请更换关键词。'
  const list = el('field-list')
  list.replaceChildren()
  if (rows.length) list.append(table(['字段名','类型','含义与单位'],
    rows.map(f => [f.name, f.type, f.description])))
  list.scrollTop = 0
}

function fillDatasets(datasets) {
  el('field-market').replaceChildren(...datasets.map(d => {
    const opt = new Option(d.id, d.id)
    opt.fields = d.fields
    return opt
  }))
  el('open-fields').disabled = !datasets.length
  const select = el('datasets')
  const previous = select.value
  select.replaceChildren(...datasets.map(d => {
    const option = new Option(d.id+' · '+d.stocks+' 个标的',d.id)
    option.dataset.asof = d.asof
    return option
  }))
  if (datasets.some(d => d.id === previous)) select.value = previous
  if (!datasets.length) select.add(new Option('暂无行情数据',''))
  select.dispatchEvent(new Event('change'))
}

function readParams(input, label) {
  let params
  try {
    params = JSON.parse(input.value)
  } catch {
    throw Error(label+' 的 JSON 格式有误')
  }
  const configs = Array.isArray(params) ? params : [params]
  if (!configs.length || configs.some(p => !p || typeof p !== 'object' || Array.isArray(p))) {
    throw Error(label+' 须填写 JSON 对象或非空对象数组')
  }
  return params
}

function collectStrategies(entries) {
  if (!entries.length) throw Error('请先添加策略文件')
  if (el('bulk-mode').checked) {
    const params = readParams(el('strategy-params'),'批量参数')
    if (entries.length === 1 && Array.isArray(params))
      return params.map(config => ({source:entries[0].source,params:config}))
    if (Array.isArray(params) && params.length !== entries.length) throw Error('请为每份策略填写一组参数')
    return entries.map(({source},i) => ({source,params:Array.isArray(params) ? params[i] : params}))
  }
  return entries.flatMap(({source,card,name,schema}) => {
    const params = schema ? formParams(card,schema,name) : readParams(card.querySelector('textarea'),name)
    return (Array.isArray(params) ? params : [params]).map(config => ({source,params:config}))
  })
}

function bindResearchForm() {
  const legend = [
    ['waiting','未开始（含排队）'], ['running','计算中'], ['done','已完成'],
    ['memory','等待可用资源'], ['failed','计算失败'], ['blocked','受阻（上游失败，未执行）']
  ]
  el('graph-legend').replaceChildren(...legend.map(([state,label]) => {
    const item = node('li','')
    const swatch = node('span','')
    swatch.className = 'swatch'
    swatch.style.backgroundColor = stateColor[state]
    item.append(swatch,document.createTextNode(label))
    return item
  }))
  const entries = []
  const bulk = el('bulk-mode')
  const status = el('submit-status')
  let busy = false
  function updateActions() {
    const disabled = busy || !entries.length || !el('datasets').value
    el('preview').disabled = el('submit-button').disabled = disabled
    el('empty').hidden = !!entries.length
    el('count').textContent = entries.length+' / 8 份文件'
  }
  el('datasets').onchange = () => {
    const note = el('market-note')
    const selected = el('datasets').selectedOptions[0]
    note.hidden = !selected?.value
    note.textContent = note.hidden ? '' : '行情截至 ' + selected.dataset.asof +
      (selected.value.includes('固定池') ? '。固定池日期为名单快照日。历史回测沿用同一名单，可能有幸存者偏差。' : '')
    updateActions()
  }
  function showParams() {
    updateActions()
    el('bulk-label').hidden = entries.length < 2 && !entries[0]?.schema
    el('bulk-params').hidden = !bulk.checked
    entries.forEach(({card,name,schema},i) => {
      card.querySelector('strong').textContent = (i+1)+'　'+(schema?.title || name)
      card.querySelector('summary span').textContent = schema?.title ? name : ''
      card.querySelector('.visual-params').hidden = bulk.checked || !schema
      card.querySelector('.json-params').hidden = bulk.checked || !!schema
      for (const input of card.querySelectorAll('input')) input.disabled = bulk.checked || !schema
    })
    status.textContent = ''
  }
  bulk.onchange = showParams
  function appendStrategy({name,source,schema}) {
    const card = el('strategy-template').content.firstElementChild.cloneNode(true)
    const entry = {name,source,schema,card}
    card.open = !entries.length
    card.addEventListener('invalid', () => { card.open = true }, true)
    entries.push(entry)
    card.querySelector('button').onclick = () => {
      entries.splice(entries.indexOf(entry),1)
      card.remove()
      bulk.checked = false
      showParams()
    }
    el('strategy-list').append(card)
    if (schema) renderParameters(card,schema)
  }
  const files = el('strategy-files')
  const example = el('demo-strategy')
  async function addStrategies(selected) {
    if (files.disabled || busy) return
    if (entries.length + selected.length > 8) {
      status.textContent = '每批最多 8 组配置，本次未添加。'
      return
    }
    files.disabled = example.disabled = true
    try {
      const additions = selected.length
        ? await Promise.all(selected.map(async file => {
            if (!/\.py$/i.test(file.name)) throw Error(file.name+' 请上传 .py 文件')
            if (!file.size || file.size > 256*1024) throw Error(file.name+' 不能为空，大小不能超过 256 KiB')
            const source = (await file.text()).replace(/\r\n/g,'\n')
            if (!source.trim()) throw Error(file.name+' 没有策略代码')
            return [file.name,source]
          }))
        : await get('/'+el('example-group').value+'-examples')
      if (entries.length + additions.length > 8) throw Error('每批最多 8 组配置，请先移除部分策略')
      additions.map(([name,source]) => ({name,source,schema:parameterSchema(source,name)}))
        .forEach(appendStrategy)
      bulk.checked = false
      showParams()
    } catch (error) {
      status.textContent = error.message
    } finally {
      files.disabled = false
      example.disabled = el('connected').hidden
    }
  }
  files.onchange = () => {
    const selected = Array.from(files.files)
    files.value = ''
    if (selected.length) addStrategies(selected)
  }
  const drop = el('drop')
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('over') }
  drop.ondragleave = () => drop.classList.remove('over')
  drop.ondrop = e => {
    e.preventDefault()
    drop.classList.remove('over')
    if (e.dataTransfer.files.length) addStrategies(Array.from(e.dataTransfer.files))
  }
  example.onclick = () => addStrategies([])
  el('submit-research').onsubmit = async event => {
    event.preventDefault()
    if (files.disabled) {
      status.textContent = '正在读取策略文件，请稍后提交'
      return
    }
    if (busy) return
    busy = true
    updateActions()
    status.textContent = ''
    const preview = event.submitter === el('preview')
    const button = preview ? el('preview') : el('submit-button')
    const original = button.textContent
    button.textContent = preview ? '检查中…' : '提交中…'
    try {
      const strategies = collectStrategies(entries)
      if (strategies.length > 8) throw Error('每批最多 8 组配置，请减少文件或参数组数')
      const request = {dataset:el('datasets').value,strategies}
      if (preview) {
        showPreview(await get('/research/preview',request))
        return
      }
      const {run} = await get('/runs',request)
      showReports(true)
      window.scrollTo(0,0)
      el('live').checked = true
      await refresh(true,run)
    } catch (error) {
      el('submit-status').textContent = error.message
    } finally {
      busy = false
      button.textContent = original
      updateActions()
    }
  }
}

function showPreview(data) {
  const modal = el('preview-modal')
  const panel = el('graph-template').content.firstElementChild.cloneNode(true)
  panel.querySelector('h3').textContent = data.strategies.length+' 个策略'
  el('preview-grid').replaceChildren(panel)
  const preview = {panel,titles:data.strategies,preview:true}
  modal.showModal()
  modal.onclose = () => {
    preview.observer.disconnect()
    preview.graph.destroy()
    panel.remove()
  }
  el('close-preview').onclick = () => modal.close()
  drawGraph(preview,data.tasks,data.edges)
}

function renderGraph(data, run) {
  el('topology').hidden = !data.edges
  if (!data.edges || view?.run !== run) {
    view?.observer.disconnect()
    view?.graph.destroy()
    view = null
    const grid = el('graph-grid')
    grid.replaceChildren()
    if (!data.edges) return
    const panel = el('graph-template').content.firstElementChild.cloneNode(true)
    panel.querySelector('h3').textContent = data.strategies.length+' 个策略 · 双边框为共享阶段'
    panel.querySelector('.graph-canvas').setAttribute('aria-label','全局任务依赖图')
    grid.append(panel)
    view = {panel,run,titles:data.strategies}
  }
  view.execution = data.execution
  drawGraph(view,data.tasks,data.edges)
}

function zoomGraph(graph,factor) {
  const level = Math.max(graph.minZoom(), Math.min(graph.maxZoom(), graph.zoom()*factor))
  graph.zoom({level, renderedPosition:{x:graph.width()/2,y:graph.height()/2}})
}

function fitGraph(graph) {
  graph.resize()
  graph.fit(graph.elements(), 22)
  if (graph.zoom() > 1.35) zoomGraph(graph,1.35/graph.zoom())
}

function stageGraph(tasks, edges) {
  const groups = new Map()
  const kinds = new Map()
  for (const task of tasks) {
    if (!groups.has(task.kind)) groups.set(task.kind,[])
    groups.get(task.kind).push(task)
    kinds.set(task.name,task.kind)
  }
  const links = new Map()
  for (const edge of edges) {
    const source = kinds.get(edge.parent), target = kinds.get(edge.child)
    if (source && target) links.set(source+'/'+target,{source,target})
  }
  const stages = Array.from(groups, ([kind,items]) => {
    const done = items.filter(t => t.state === 'done').length
    const state = ['preview','failed','blocked','running','memory','ready','offline','pending','waiting']
      .find(state => items.some(t => t.state === state)) || 'done'
    const label = items[0].stage_label
    const issue = state === 'failed' || state === 'blocked'
    return {name:kind,kind,state,items,stage_label:label,
      label:label+'\n'+(state==='preview' ? items.length+' 个任务' : issue ? stateLabel[state] : done+' / '+items.length)}
  })
  return {stages,links:Array.from(links.values())}
}

function stageElements({stages,links}) {
  const depth = new Map()
  function distance(id) {
    if (!depth.has(id)) {
      const children = links.filter(link => link.source === id)
      depth.set(id,Math.max(0,...children.map(link => 1+distance(link.target))))
    }
    return depth.get(id)
  }
  const columns = new Map()
  for (const stage of stages) {
    const d = distance(stage.name)
    if (!columns.has(d)) columns.set(d,[])
    columns.get(d).push(stage)
  }
  const elements = []
  const height = Math.max(...Array.from(columns.values(),c => c.length))
  for (const [d,column] of columns) {
    column.sort((a,b) => a.items[0].selection_no-b.items[0].selection_no)
    // Keep intermediate reductions above direct edges that span several columns.
    const isolated = column.length===1 && height>1 && d>0 && d<columns.size-1
    const offset = isolated ? -height/2 : -(column.length-1)/2
    column.forEach((task,i) => elements.push({
      classes:task.items[0].uses.length>1 ? 'shared' : '',
      position:{x:-d*174,y:(i+offset)*104},
      data:{id:task.name,label:task.label,color:stateColor[task.state],task}
    }))
  }
  const positions = new Map(elements.map(e => [e.data.id,e.position]))
  const top = Math.min(...elements.map(e => e.position.y))-90
  for (const [i,link] of links.entries()) {
    const a = positions.get(link.source), b = positions.get(link.target)
    const dx = b.x-a.x, dy = b.y-a.y
    const data = {id:'link-'+i,...link}
    // Route long bypasses above the intermediate columns, in Cytoscape edge coordinates.
    if (distance(link.source)-distance(link.target)>3) {
      const bends = [[0,top-a.y+35],[dx,top-a.y+35]]
      data.weights = bends.map(([x,y]) => (x*dx+y*dy)/(dx*dx+dy*dy))
      data.distances = bends.map(([x,y]) => (y*dx-x*dy)/Math.hypot(dx,dy))
      elements.push({classes:'long',data})
    } else {
      elements.push({data})
    }
  }
  return elements
}

function drawGraph(view,tasks,edges) {
  const {panel} = view
  const total = tasks.reduce((n,t) => n+t.uses.length,0)
  const saved = total-tasks.length
  const plan = stageGraph(tasks,edges)
  panel.querySelector('.graph-summary').textContent = '独立计算 '+total+' → 合并后 '+tasks.length+
    ' 个任务 · 减少 '+saved+' 个（'+(100*saved/total).toFixed(1)+'%）'
  panel.querySelector('.stage-counts').textContent = plan.stages.length+' 个阶段 · '+
    plan.stages.filter(t => t.items[0].uses.length>1).length+' 个共享'+
    (view.preview ? '' : ' · '+tasks.filter(t => t.state==='running').length+' 组数据计算中')
  if (!view.graph) {
    const canvas = panel.querySelector('.graph-canvas')
    const graph = view.graph = cytoscape({
      container:canvas,
      elements:stageElements(plan), selectionType:'single',
      layout:{name:'preset',fit:false}, minZoom:.025,maxZoom:5,
      style:[
        {selector:'node',style:{shape:'round-rectangle',width:133,height:64,label:'data(label)',
          'text-valign':'center','font-size':17,'text-wrap':'wrap','text-max-width':124,
          color:'#173b33','background-color':'data(color)','border-width':1,'border-color':'#7fa49a'}},
        {selector:'node.shared',style:{'border-style':'double','border-width':6,'border-color':'#368779'}},
        {selector:'edge',style:{width:1.6,'curve-style':'bezier','target-arrow-shape':'triangle',
          'line-color':'#82a49a','target-arrow-color':'#82a49a',opacity:.65}},
        {selector:'edge.long',style:{'curve-style':'segments','edge-distances':'endpoints',
          'source-endpoint':'0% -50%','target-endpoint':'0% -50%',
          'segment-distances':'data(distances)','segment-weights':'data(weights)'}},
        {selector:'node:selected',style:{'border-color':'#1048ab','border-width':6}},
        {selector:'edge.highlight',style:{width:3,'line-color':'#176c5e',
          'target-arrow-color':'#176c5e',opacity:1}},
        {selector:'.muted',style:{opacity:.15}}
      ]
    })
    panel.querySelector('.expand').onclick = () => document.fullscreenElement
      ? document.exitFullscreen() : panel.requestFullscreen()
    panel.querySelector('.graph-zoom-in').onclick = () => zoomGraph(graph,1.3)
    panel.querySelector('.graph-zoom-out').onclick = () => zoomGraph(graph,1/1.3)
    panel.querySelector('.graph-fit').onclick = () => fitGraph(graph)
    graph.on('select unselect','node',() => showNode(view))
    view.observer = new ResizeObserver(() => fitGraph(graph))
    view.observer.observe(canvas)
    fitGraph(graph)
  }
  const {graph} = view
  graph.batch(() => plan.stages.forEach(task => {
    const item = graph.getElementById(task.name)
    item.data('color',stateColor[task.state])
    item.data('label',task.label)
    item.data('task',task)
  }))
  showNode(view)
}

function showNode(context) {
  const {graph,panel,titles} = context
  const selected = graph.$('node:selected').first()
  const task = selected.length ? selected.data('task') : null
  graph.batch(() => {
    graph.elements().removeClass('muted highlight')
    if (!task) return
    const branch = selected.predecessors().union(selected)
    branch.edges().addClass('highlight')
    graph.elements().difference(branch).addClass('muted')
  })
  const detail = panel.querySelector('.node-detail')
  detail.hidden = !task
  if (task?.items) {
    const items = task.items
    const top = detail.scrollTop
    const summary = node('strong',task.stage_label+' · '+items[0].uses.map(i => titles[i]).join('、'))
    const counts = new Map()
    for (const {state} of items) counts.set(stateLabel[state],(counts.get(stateLabel[state]) || 0)+1)
    detail.replaceChildren(summary,node('p',Array.from(counts,([label,n]) => label+' '+n+' 组').join(' · ')))
    showShards(context,detail,items)
    detail.scrollTop = top
    return
  }
}

// Unknown strategy outputs keep their own field names and units.
function reportValue(value) {
  if (value === null) return node('span','—')
  if (typeof value === 'boolean') return node('span',value ? '是' : '否')
  if (typeof value !== 'object') return node('span',String(value))
  const entries = Object.entries(value)
  if (!entries.length) return node('span','无数据')
  const fields = node('dl','')
  fields.className = 'fields'
  let displayed = 0
  const more = node('button','显示更多')
  function appendPage() {
    for (const [key,item] of entries.slice(displayed,displayed+50)) {
      const cell = node('dd','')
      cell.append(reportValue(item))
      fields.append(node('dt',Array.isArray(value) ? '第 '+(Number(key)+1)+' 项' : key),cell)
    }
    displayed += 50
    more.hidden = displayed >= entries.length
  }
  more.onclick = appendPage
  appendPage()
  const container = node('div','')
  container.append(fields,more)
  return container
}

function renderResearchResults(data) {
  const target = el('groups')
  const rows = [], details = []
  const pct = n => Number.isFinite(n) ? (100*n).toFixed(2)+'%' : '—'
  const metrics = ['days','cumulative','max_drawdown','sharpe','turnover','asof','holdings']
  const open = new Set(Array.from(target.querySelectorAll('details[open]'),d => d.dataset.id))
  const reports = data.strategies.map((title,i) => {
    const id = 's'+(i+1)+'/report'
    const task = data.tasks.find(t => t.name === id)
    const failures = new Map()
    for (const t of data.tasks) {
      if (t.state !== 'failed' || !t.uses.includes(i)) continue
      if (!failures.has(t.kind)) failures.set(t.kind, {label:t.stage_label, count:0, uses:t.uses.length})
      failures.get(t.kind).count++
    }
    return {id,title:(i+1)+' · '+title,result:data.results[id],state:task?.state,errors:[...failures.values()]}
  })
  const key = JSON.stringify([el('runs').value,reports])
  if (lastRanking === key) return
  lastRanking = key
  for (const {id,title,result,state,errors} of reports) {
    const group = node('details','')
    group.dataset.id = id
    group.open = open.has(id)
    if (result === undefined) {
      const pending = node('p',title+'　'+(stateLabel[state] || '等待报告'))
      if (errors.length) {
        pending.className = 'issue'
        const reasons = errors.map(({label,count,uses}) =>
          '「'+label+'」有 '+count+' 个任务失败'+(uses > 1 ? '（共享步骤，影响 '+uses+' 份策略）' : ''))
        pending.textContent = title+'　'+(state === 'failed' ? '报告生成失败' : '报告受阻')+' · '+reasons.join('、')
      }
      details.push(pending)
      continue
    }
    if (Array.isArray(result?.holdings) && Number.isFinite(result.cumulative) &&
        metrics.every(k => Object.hasOwn(result,k))) {
      rows.push([title,pct(result.cumulative),pct(result.max_drawdown),
        Number.isFinite(result.sharpe) ? result.sharpe.toFixed(2) : '—',
        pct(result.turnover),result.days])
      group.append(node('summary',title+'　'+result.asof+' 持仓 · '+result.holdings.length+' 只'))
      for (const ticker of result.holdings) {
        const chip = node('span',ticker)
        chip.className = 'chip'
        group.append(chip)
      }
      const extra = Object.fromEntries(Object.entries(result).filter(([k]) => !metrics.includes(k)))
      if (Object.keys(extra).length) group.append(reportValue(extra))
    } else {
      group.append(node('summary',title+'　计算结果'),reportValue(result))
      if (!target.querySelector('[data-id="'+id+'"]')) group.open = true
    }
    details.push(group)
  }
  el('metrics').hidden = !rows.length
  target.replaceChildren()
  if (rows.length) {
    const wrap = node('div','')
    wrap.className = 'scroll'
    wrap.append(table(['策略','累计收益','最大回撤','年化夏普','日均换手','回测天数'],rows))
    target.append(wrap)
  }
  target.append(...details)
}

// Use the downloadable strategy itself for every excerpt in the walkthrough.
function bindStrategyGuide() {
  const guide = el('strategy-guide')
  const tabs = guide.querySelectorAll('[data-page]')
  const steps = guide.querySelectorAll('[data-step]')
  const source = el('custom-sample').textContent
  el('starter-code').append(codeExample('my_strategy.py',el('field-example').textContent))
  el('starter-download').onclick = () => downloadTemplate('field-example','my_strategy.py')
  el('full-source').append(codeExample('标准策略模板.py',source))
  el('portfolio-code').append(codeExample('因子选股示例.py',el('strategy-sample').textContent))
  const method = name => {
    const start = source.indexOf('    def '+name+'(')
    const body = source.slice(start).split('\n')
    const end = body.findIndex((line,i) => i > 0 && line.trim() && !line.startsWith('        '))
    return body.slice(0,end < 0 ? undefined : end).join('\n').trimEnd().replace(/^    /gm,'')
  }
  const lines = method('workflow').split('\n').map(line => node('span',line))
  el('guide-code').replaceChildren(...lines)
  el('guide-methods').textContent = method('count')+'\n\n'+method('summary')
  el('guide-params').textContent = source.slice(source.indexOf('PARAMETER_SCHEMA ='),source.indexOf('class MyStrategy')).trim()
  const notes = [
    ['prices =','行情 → 日收益率','clean 由平台提供。按股票分组清洗行情，保留每只股票的历史。prices 代表清洗结果。'],
    ['m =','清洗后的行情 → 动量表 m','n 取自网页填写的窗口。momentum 用最近 n 个交易日的收益计算动量。它和波动率用同一份 prices，可以同时计算。'],
    ['v =','清洗后的行情 → 波动率表 v','volatility 对最近 n 个交易日的收益计算标准差。它直接使用 prices，无需等待动量结果。'],
    ['both =','动量表 m ＋ 波动率表 v → 每段的有效记录数','combine 把 m 交给 mom，把 v 交给 vol。两份结果都到齐后，自己编写的 count 按股票和日期匹配，返回这一段的记录数。'],
    ['return counts','各段记录数 → 一份报告','summary 收到所有日期段的计数。假设两段分别有 120、80 条记录，报告就会显示「有效记录数 200」。']
  ]
  function selectStep(index) {
    const [prefix,title,explanation] = notes[index]
    steps.forEach((button,i) => button.setAttribute('aria-pressed',String(i===index)))
    for (const line of lines) {
      const text = line.textContent.trim()
      line.classList.toggle('chosen',text.startsWith(prefix) || (index===3 && text.startsWith('counts =')))
    }
    el('step-note').replaceChildren(node('strong',title),node('p',explanation))
  }
  steps.forEach((button,i) => button.onclick = () => selectStep(i))
  selectStep(0)
  function showPage(name) {
    if (name === 'dictionary') {
      el('field-market').value = el('datasets').value
      el('field-search').value = ''
      renderFields()
    }
    tabs.forEach(tab => {
      const current = tab.dataset.page === name
      el(tab.dataset.page).hidden = !current
      tab.setAttribute('aria-current',String(current))
    })
    guide.scrollTop = 0
  }
  tabs.forEach(tab => tab.onclick = () => showPage(tab.dataset.page))
  for (const button of guide.querySelectorAll('[data-goto]')) {
    button.onclick = () => showPage(button.dataset.goto)
  }
  el('field-search').oninput = renderFields
  el('field-market').onchange = renderFields
  el('open-fields').onclick = () => {
    guide.showModal()
    showPage('dictionary')
  }
  el('open-guide').onclick = () => {
    guide.showModal()
    showPage('start')
  }
  el('close-guide').onclick = () => guide.close()
  el('guide-download').onclick = () => el('download-custom').click()
  bindFunctionLibrary(JSON.parse(el('functions-data').textContent))
}

function codeExample(title, source) {
  const block = node('div','')
  const row = node('div','')
  row.className = 'row'
  const copy = node('button','复制')
  const code = node('pre',source)
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(source)
      copy.textContent = '已复制'
    } catch {
      const range = document.createRange()
      range.selectNodeContents(code)
      window.getSelection().removeAllRanges()
      window.getSelection().addRange(range)
      copy.textContent = '已选中，请手动复制'
    }
  }
  row.append(node('strong',title),copy)
  block.append(row,code)
  return block
}

function bindFunctionLibrary(entries) {
  const scopes = {partition:'按股票分组',date:'按日期分段',all:'整体汇总'}
  const cards = entries.map(item => {
    const card = node('details','')
    const heading = node('summary',item.title)
    const scope = node('span',scopes[item.scope])
    scope.className = 'badge'
    heading.append(scope,node('code',item.name))
    const fields = node('dl','')
    fields.className = 'fields'
    const field = (key,value) => fields.append(node('dt',key),node('dd',value))
    field('函数',item.name+'('+item.params.join(', ')+')')
    if (item.inputs) field('输入',item.inputs)
    if (item.params.includes('window')) field('窗口','window 是交易日数量。示例用 60，也可改为 params["window"]。')
    if (item.output) field('输出',item.output)
    field('分组','by="'+item.scope+'"')
    card.append(heading,node('p',item.description),fields)
    if (item.example) card.append(codeExample('文件开头',item.imports),codeExample('workflow 内的步骤',item.example))
    return card
  })
  el('function-list').replaceChildren(...cards)
  const search = el('function-search')
  function filter() {
    const term = search.value.trim().toLowerCase()
    let found = 0
    cards.forEach((card,i) => {
      const item = entries[i]
      card.hidden = ![item.name,item.title,item.description,scopes[item.scope]].join(' ').toLowerCase().includes(term)
      if (!card.hidden) found++
    })
    el('function-count').textContent = !entries.length ? '函数库暂不可用，请刷新页面' :
      found ? found+' 个函数' : '没有匹配的函数，请换个关键词'
  }
  search.oninput = filter
  filter()
}

// Group only the last assignment of each task. A retry can move between machines.
function renderExecution(data, run, live) {
  const panel = el('execution')
  panel.hidden = !data.execution
  if (panel.hidden) return
  const workerFilter = el('execution-worker'), stateFilter = el('execution-state')
  const search = el('execution-search'), log = el('execution-log')
  if (panel.dataset.run !== run) {
    panel.dataset.run = run
    workerFilter.value = stateFilter.value = search.value = ''
    log.scrollTop = 0
  }
  const hosts = new Map()
  function machine(host) {
    if (!hosts.has(host)) hosts.set(host,{workers:new Map(), done:0, total:0})
    return hosts.get(host)
  }
  if (live) for (const h of data.hosts) machine(h.host).capacity = h
  const records = data.tasks.map(task => {
    const {host,slot,pid,attempts,reason} = data.execution[task.name]
    const process = host ? 'Worker '+slot+' · PID '+pid : '—'
    const id = host ? host+'/'+slot+'-'+pid : ''
    if (host) {
      const m = machine(host)
      if (!m.workers.has(id)) m.workers.set(id,{process,slot,done:0,failed:0,active:[],total:0})
      const w = m.workers.get(id)
      m.total++
      w.total++
      if (task.state==='done') {w.done++; m.done++}
      if (task.state==='failed') w.failed++
      if (task.state==='running') w.active.push(task.stage_label+' · '+task.name)
    }
    const strategies = task.uses.map(i=>data.strategies[i]).join('、')
    return {task,host,process,id,attempts,reason,strategies}
  })
  const options = [new Option('全部机器与 Worker','')]
  const cards = []
  let count = 0
  for (const [host,m] of hosts) {
    const card = node('div',''), head = node('div','')
    card.className = 'machine'
    head.className = 'row'
    const capacity = m.capacity
    const info = live ? (capacity ? '在线 · '+capacity.slots+' 个槽位 · 可用 '+capacity.memory_mb+' MiB' : '未收到近期资源上报') : '历史批次'
    head.append(node('strong',host),node('span',info+'　已完成 '+m.done+' / '+m.total))
    card.append(head)
    options.push(new Option(host+' · 全部进程',host))
    const rows = []
    const workers = [...m.workers].sort((a,b)=>a[1].slot-b[1].slot)
    for (const [id,w] of workers) {
      count++
      options.push(new Option(host+' · '+w.process,id))
      const status = w.active.length ? '计算中' : live ? '本批次无在算任务' : '已结束'
      rows.push([w.process,status,w.active.join('、') || '—',w.done+' / '+w.total,w.failed])
    }
    if (rows.length) {
      const wrap = node('div','')
      wrap.className = 'scroll'
      const grid = table(['执行进程','本批次状态','当前任务','完成 / 分配','失败'],rows)
      Array.from(grid.tBodies[0].rows).forEach((row,i)=>{
        const bar = document.createElement('progress')
        const {done,total} = workers[i][1]
        bar.max = total
        bar.value = done
        bar.setAttribute('aria-label',rows[i][0]+' 完成任务')
        row.cells[3].append(bar)
      })
      wrap.append(grid)
      card.append(wrap)
    }
    cards.push(card)
  }
  el('execution-count').textContent = hosts.size+' 台机器 · '+count+' 个进程有任务记录'
  el('machines').replaceChildren(...cards)
  const selected = workerFilter.value
  workerFilter.replaceChildren(...options)
  if (options.some(o=>o.value===selected)) workerFilter.value = selected
  function filter() {
    const q = search.value.trim().toLowerCase(), state = stateFilter.value, target = workerFilter.value
    const items = records.filter(({task,host,id,attempts,strategies})=>
      (!target || target===host || target===id) &&
      (!state || (state==='retry' ? attempts>1 : state===task.state)) &&
      (!q || [task.name,task.stage_label,strategies].join(' ').toLowerCase().includes(q)))
    el('execution-total').textContent = items.length+' / '+records.length+' 个任务'
    const grid = table(['任务编号','计算阶段','机器','执行进程','状态','尝试次数','说明'],
      items.map(({task,host,process,attempts,reason})=>
        [task.name,task.stage_label,host || '—',process,stateLabel[task.state],attempts,reason || '—']))
    Array.from(grid.tBodies[0].rows).forEach((row,i)=>row.dataset.state=items[i].task.state)
    const top = log.scrollTop
    log.replaceChildren(items.length ? grid : node('p','没有符合条件的任务'))
    log.scrollTop = top
  }
  workerFilter.onchange = stateFilter.onchange = search.oninput = ()=>{log.scrollTop=0;filter()}
  filter()
}

function showShards(context, detail, items) {
  const grid = node('div',''), info = node('div','')
  grid.className = 'shards'
  info.className = 'shard-info'
  const split = items[0].split_by
  const label = split==='date' ? '日期段' : split==='partition' ? '股票分区' : '整体计算'
  const done = items.filter(t=>t.state==='done').length
  detail.append(node('p',label+' · '+(context.preview ? '计划执行 '+items.length :
    '已成功 '+done+' / '+items.length)+' 个任务。点击下方小节点查看详情。'),grid,info)
  function select(t) {
    context.shard = t.name
    for (const button of grid.children) button.setAttribute('aria-pressed',button.dataset.name===t.name)
    const ex = context.execution?.[t.name]
    info.replaceChildren(node('strong',t.name+' · '+(t.shard || label)+' · '+stateLabel[t.state]))
    if (!ex) return
    const assigned = ex.host ? ex.host+' / Worker '+ex.slot+' · PID '+ex.pid : '未分配'
    info.append(node('p',assigned+' · 尝试 '+ex.attempts+' 次'+(ex.reason ? ' · '+ex.reason : '')))
    if (t.state==='blocked') {
      const causes = context.graph.getElementById(t.kind).predecessors('node')
        .filter(n=>n.data('task').state==='failed')
      for (const cause of causes) {
        const link = node('button','查看上游失败 · '+cause.data('task').stage_label)
        link.onclick=()=>{context.graph.$(':selected').unselect(); cause.select()}
        info.append(link)
      }
    }
    if (t.state==='failed') {
      const resume = node('button',running ? '等待本批结束后续算' : '查看修正选项并续算')
      resume.className='primary'
      resume.disabled=running
      resume.onclick=()=>openResume(context.run)
      info.append(resume)
    }
  }
  for (const t of items) {
    const name = split==='partition' ? '股票分区 '+t.shard.replace('stock-','') :
      split==='date' ? t.shard.replace('..',' 至 ') : label
    const btn=node('button',name+' · '+stateLabel[t.state])
    btn.dataset.name=t.name
    btn.style.backgroundColor=stateColor[t.state]
    btn.onclick=()=>select(t)
    grid.append(btn)
  }
  select(items.find(t=>t.name===context.shard) || items.find(t=>t.state==='failed') || items[0])
}

async function openResume(run) {
  const dialog=el('resume-dialog'), files=el('resume-files'), confirm=el('resume-confirm')
  const data=latestGraph
  const failed=data.tasks.filter(t=>t.state==='failed')
  const affected=[...new Set(failed.flatMap(t=>t.uses))].sort((a,b)=>a-b)
  el('resume-scope').textContent='原批次 '+run.slice(0,8)+' · '+failed.length+' 个失败任务 · '+
    data.tasks.filter(t=>t.state==='blocked').length+' 个受阻任务'
  el('resume-error').textContent=''
  files.replaceChildren()
  confirm.disabled=true
  dialog.showModal()
  el('resume-close').onclick=()=>dialog.close()
  const inputs=affected.map(i=>{
    const group=node('label',(i+1)+' · '+data.strategies[i])
    const row=node('div',''), select=node('select',''), file=node('input','')
    row.className='toolbar'
    select.add(new Option('沿用原代码',''))
    file.type='file'
    file.accept='.py'
    file.onchange=()=>{if (file.files.length) select.value=''}
    select.onchange=()=>{file.value=''}
    row.append(select,file)
    group.append(row)
    files.append(group)
    return {i,select,file}
  })
  let examples=[]
  try {
    examples=(await Promise.all([get('/independent-examples'),get('/stock-examples')])).flat()
    for (const {select} of inputs) examples.forEach(([name],index)=>select.add(new Option(name,index)))
  } catch {
    el('resume-error').textContent='示例未加载，可手动上传修正文件。'
  }
  confirm.disabled=false
  confirm.onclick=async()=>{
    confirm.disabled=true
    el('resume-close').disabled=true
    dialog.oncancel=e=>e.preventDefault()
    try {
      const replacements={}
      for (const {i,select,file} of inputs) {
        if (file.files.length) {
          const src=file.files[0]
          if (!/\.py$/i.test(src.name) || src.size>256*1024) throw Error('请上传 256 KiB 以内的 .py 文件')
          replacements[i]=await src.text()
        } else if (select.value!=='') replacements[i]=examples[Number(select.value)][1]
      }
      const answer=await get('/research/resume',{run,replacements})
      dialog.close()
      if(document.fullscreenElement) await document.exitFullscreen()
      history.replaceState(null,'','#run='+answer.run)
      await refresh(true,answer.run)
      el('reports').scrollIntoView()
    } catch (error) {
      el('resume-error').textContent=error.message
    } finally {
      dialog.oncancel=null
      confirm.disabled=el('resume-close').disabled=false
    }
  }
}
