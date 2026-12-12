const stateLabel = {
  waiting:'等待上游', pending:'排队', ready:'排队', offline:'等待执行机',
  memory:'等待足够内存', running:'计算中', done:'已完成', failed:'失败', blocked:'上游失败'
}
const stageLabel = {compute:'参数扫描', evaluate:'样本外评估', report:'汇总'}
const stateColor = {
  waiting:'#e5eceb', pending:'#e5eceb', ready:'#e5eceb', offline:'#e5eceb',
  memory:'#f8dfac', running:'#badcf8', done:'#bce6d4', failed:'#f4c9c6', blocked:'#f4c9c6'
}
const parameterKeys = ['short','long','variants','cost_bps']
const pageSize = 12
let graph, graphRun, graphView, graphData, tasksByName
let graphPage = 0
let demoSource, demoRequest, fileCheck = 0

function getDemoSource() {
  demoRequest ??= fetch('/dual-ma.py').then(response => {
    if (!response.ok) throw Error('示例加载失败')
    return response.text()
  }).catch(error => {
    demoRequest = undefined
    throw error
  })
  return demoRequest
}

function useDemoParams(enabled) {
  el('demo-params').hidden = !enabled
  el('json-params').hidden = enabled
  for (const key of parameterKeys) el('ma-'+key).disabled = !enabled
  if (enabled) updateParameterCount()
}

function dualMaParams() {
  return Object.fromEntries(parameterKeys.map(key => [key,el('ma-'+key).valueAsNumber]))
}

function updateParameterCount() {
  const {short,long,variants} = dualMaParams()
  if (![short,long,variants].every(Number.isInteger) || variants < 1 || variants > 96) {
    el('parameter-count').textContent = '请填写有效的整数窗口和候选数。'
    return
  }
  if (short >= long) {
    el('parameter-count').textContent = '慢线起始窗口必须大于快线起始窗口。'
    return
  }
  let pairs = 0
  for (let i=0; i<variants; i++) {
    for (let j=0; j<variants; j++) if (short+i < long+2*j) pairs++
  }
  el('parameter-count').textContent = '每个标的将比较 '+pairs.toLocaleString()+' 组快慢线组合。'
}

function fillDatasets(datasets) {
  const select = el('datasets')
  const previous = select.value
  select.replaceChildren(...datasets.map(d => new Option(d.id+' · '+d.stocks+' 个标的',d.id)))
  if (datasets.some(d => d.id === previous)) select.value = previous
  el('submit-button').disabled = !datasets.length
}

function bindResearchForm() {
  const legend = [
    ['waiting','未开始（含排队）'], ['running','计算中'], ['done','已完成'],
    ['memory','等待内存'], ['failed','失败或上游失败']
  ]
  el('graph-legend').replaceChildren(...legend.map(([state,label]) => {
    const item = node('li','')
    const swatch = node('span','')
    swatch.className = 'swatch'
    swatch.style.backgroundColor = stateColor[state]
    item.append(swatch,document.createTextNode(label))
    return item
  }))
  el('graph-prev').onclick = () => { graphPage--; drawGraph() }
  el('graph-next').onclick = () => { graphPage++; drawGraph() }
  el('graph-strategy').onchange = () => { graphPage = 0; drawGraph() }
  el('demo-params').oninput = updateParameterCount
  el('strategy-files').onchange = async () => {
    const revision = ++fileCheck
    demoSource = undefined
    useDemoParams(false)
    const files = el('strategy-files').files
    if (files.length !== 1) return
    try {
      const [input, example] = await Promise.all([files[0].text(),getDemoSource()])
      if (revision === fileCheck) useDemoParams(input === example)
    } catch {
      // Custom strategies can still be submitted with their JSON parameters.
    }
  }
  el('demo-strategy').onclick = async () => {
    const revision = ++fileCheck
    try {
      const source = await getDemoSource()
      if (revision !== fileCheck) return
      demoSource = source
      el('strategy-files').value = ''
      useDemoParams(true)
      el('submit-status').textContent = '已载入双均线示例'
    } catch (error) {
      el('submit-status').textContent = error.message
    }
  }
  el('submit-research').onsubmit = async event => {
    event.preventDefault()
    el('submit-button').disabled = true
    try {
      const files = Array.from(el('strategy-files').files)
      const sources = files.length ? await Promise.all(files.map(file => file.text())) : demoSource ? [demoSource] : []
      if (!sources.length) throw Error('请选择 Python 策略文件')
      const params = el('demo-params').hidden ? JSON.parse(el('strategy-params').value) : dualMaParams()
      if (!el('demo-params').hidden && params.short >= params.long) throw Error('慢线起始窗口必须大于快线起始窗口')
      if (Array.isArray(params)) {
        if (sources.length !== 1 && sources.length !== params.length) throw Error('请为每份策略填写一组参数')
      } else if (!params || typeof params !== 'object') throw Error('参数须为 JSON 对象或对象数组')
      const strategies = Array.isArray(params)
        ? params.map((config,i) => ({source:sources[sources.length === 1 ? 0 : i],params:config}))
        : sources.map(source => ({source,params}))
      const {run} = await get('/runs',{dataset:el('datasets').value,strategies})
      el('submit-status').textContent = '已提交'
      el('live').checked = true
      await refresh(true,run)
    } catch (error) {
      el('submit-status').textContent = error.message
    } finally {
      el('submit-button').disabled = !el('datasets').value
    }
  }
}

function renderGraph(data, run) {
  el('topology').hidden = !data.edges
  if (!data.edges) return
  graphData = data
  tasksByName = new Map(data.tasks.map(task => [task.name,task]))
  if (graphRun !== run) {
    graphRun = run
    graphPage = 0
    el('graph-strategy-label').hidden = data.strategies.length < 2
    el('graph-strategy').replaceChildren(...data.strategies.map((title,i) =>
      new Option((i+1)+' · '+title,i)))
  }
  drawGraph()
}

function drawGraph() {
  const strategy = Number(el('graph-strategy').value)
  const tasks = graphData.tasks.filter(t => t.selection_no === strategy)
  const compute = tasks.filter(t => t.kind === 'compute')
  const rows = compute.slice(graphPage*pageSize,(graphPage+1)*pageSize)
  const rowBySymbol = new Map(rows.map((t,i) => [t.instrument_id,i]))
  const visible = tasks.filter(t => t.kind === 'report' || rowBySymbol.has(t.instrument_id))
  const ids = new Set(visible.map(t => t.name))
  const hasEvaluation = tasks.some(t => t.kind === 'evaluate')
  const columns = hasEvaluation ? ['compute','evaluate','report'] : ['compute','report']
  el('stage-counts').style.gridTemplateColumns = 'repeat('+columns.length+',1fr)'
  const pageCount = Math.ceil(compute.length/pageSize)
  el('graph-range').textContent = '标的 '+(graphPage*pageSize+1)+'–'+(graphPage*pageSize+rows.length)+' / '+compute.length
  el('graph-prev').disabled = graphPage === 0
  el('graph-next').disabled = graphPage+1 >= pageCount
  el('stage-counts').replaceChildren(...columns.map(kind => {
    const stage = tasks.filter(t => t.kind === kind)
    return node('span',stageLabel[kind]+' '+stage.filter(t => t.state === 'done').length+' / '+stage.length)
  }))
  const key = [graphRun,strategy,graphPage].join('/')
  if (graphView !== key) {
    graph?.destroy()
    graphView = key
    const canvas = el('graph')
    canvas.style.setProperty('--graph-height',Math.max(205,rows.length*40+32)+'px')
    const width = Math.max(canvas.clientWidth, 480)
    const elements = [
      ...visible.map(t => ({
        data:{id:t.name,label:t.name,color:stateColor[t.state],task:t},
        position:{
          x:(columns.indexOf(t.kind)+.5)*width/columns.length,
          y:t.kind === 'report' ? (rows.length-1)*20 : rowBySymbol.get(t.instrument_id)*40
        }
      })),
      ...graphData.edges.filter(e => ids.has(e.parent) && ids.has(e.child))
        .map((e,i) => ({data:{id:'edge-'+i,source:e.parent,target:e.child}}))
    ]
    graph = cytoscape({
      container:canvas, elements, autoungrabify:true,
      layout:{name:'preset',padding:18},
      minZoom:.15, maxZoom:2.5,
      style:[
        {selector:'node',style:{shape:'round-rectangle',width:134,height:30,label:'data(label)',
          'text-valign':'center','font-size':12,'text-max-width':123,'text-wrap':'ellipsis',
          color:'#203733','background-color':'data(color)','border-width':1,'border-color':'#a7bcb5'}},
        {selector:'edge',style:{width:1.15,'curve-style':'bezier','target-arrow-shape':'triangle',
          'line-color':'#9db1ab','target-arrow-color':'#9db1ab'}},
        {selector:'node:selected',style:{'border-width':2,'border-color':'#1b6357'}},
        {selector:'.highlight',style:{width:2,'line-color':'#268177','target-arrow-color':'#268177'}}
      ]
    })
    graph.on('select unselect','node',showNode)
  }
  graph.batch(() => visible.forEach(t => {
    const name = t.instrument_id || '策略汇总'
    const progress = t.kind === 'compute' ? ' · '+t.completed_units+'/'+t.total_units : ''
    graph.getElementById(t.name).data({label:name+progress,color:stateColor[t.state],task:t})
  }))
  showNode()
}

function showNode() {
  const selected = graph.$('node:selected').first()
  const task = selected.length ? selected.data('task') : null
  graph.edges('.highlight').removeClass('highlight')
  if (task) selected.connectedEdges().addClass('highlight')
  const parents = task ? graphData.edges.filter(e => e.child === task.name)
    .map(e => tasksByName.get(e.parent)) : []
  const upstream = parents.length > 3
    ? '上游已完成 '+parents.filter(p => p.state === 'done').length+' / '+parents.length
    : parents.map(p => '上游 '+(p.instrument_id || stageLabel[p.kind])+' · '+stateLabel[p.state]).join('，')
  el('node-detail').textContent = task
    ? [task.instrument_id || '策略汇总',stageLabel[task.kind],stateLabel[task.state],
        task.completed_units+' / '+task.total_units,task.worker,task.error_text,upstream].filter(Boolean).join(' · ')
    : '点击节点查看状态与上游依赖。列标题显示当前策略的全量进度。'
}

function renderResearchResults(data) {
  const key = JSON.stringify(data.results)
  if (lastRanking === key) return
  lastRanking = key
  const groups = Object.entries(data.results).map(([name,rows]) => {
    const group = node('div','')
    const number = Number(name.split('/')[0].slice(1))
    group.append(node('h3',data.strategies[number-1]))
    if (Array.isArray(rows) && rows.length && rows.every(r => r.windows && r.test)) {
      const pct = value => (value*100).toFixed(2)+'%'
      group.append(table(['标的','快 / 慢均线','样本外收益','最大回撤','夏普比率'],
        rows.map(r => [r.instrument_id,r.windows.join(' / '),pct(r.test.return),pct(r.test.drawdown),r.test.sharpe.toFixed(3)])))
    } else group.append(node('pre',JSON.stringify(rows,null,2)))
    return group
  })
  el('groups').replaceChildren(...(groups.length ? groups : ['等待策略汇总']))
}
