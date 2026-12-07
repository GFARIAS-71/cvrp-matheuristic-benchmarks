/* Dashboard CVRP: UI e gráficos 100% locais, dados de reader.js por HTTP estático. */
(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const METHODS = ['FULL','CLQ','CAD','ROT'];
  const COLORS = {FULL:'#8899ab',CLQ:'#6485db',CAD:'#28a98f',ROT:'#ed9b52'};
  const TITLES = {overview:'Resumo',compare:'Comparar métodos',progress:'Evolução no tempo',operators:'Vizinhanças',details:'Dados e explicações'};
  const state = {view:'overview',instance:'all',methods:new Set(METHODS),progressInstance:null,operatorInstance:null,operator:'CLQ',search:''};
  let DB = {runs:[],counts:{runs:0,events:0,iterations:0}}, loading = false;
  const good = n => Number.isFinite(n) && typeof n === 'number';
  const fmt = (n,d=0) => good(n) ? n.toLocaleString('pt-BR',{minimumFractionDigits:d,maximumFractionDigits:d}) : '—';
  const percent = (n,d=2) => good(n) ? fmt(n,d)+'%' : '—';
  const time = n => !good(n) ? '—' : [Math.floor(n/3600),Math.floor(n%3600/60),Math.floor(n%60)].map(x=>String(x).padStart(2,'0')).join(':');
  const h = x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = n=>good(n)?n:null;
  const unique = rows=>[...new Set(rows.map(r=>r.instance))].filter(Boolean).sort((a,b)=>a.localeCompare(b,'pt-BR',{numeric:true}));
  const runs = ()=>DB.runs.filter(r=>(state.instance==='all'||r.instance===state.instance)&&state.methods.has(r.method));
  const run = (inst,m)=>DB.runs.find(r=>r.instance===inst&&r.method===m);
  const average = a=>a.length?a.reduce((s,x)=>s+x,0)/a.length:null;
  const dot=m=>`<i class="dot ${h(m.toLowerCase())}"></i>`;
  const method=m=>`<span class="method-name">${dot(m)}${h(m)}</span>`;
  const empty=message=>`<div class="empty">${h(message)}</div>`;
  const badge=(txt,type='neutral')=>`<span class="badge ${type}">${h(txt)}</span>`;
  const order=arr=>arr.slice().sort((a,b)=>METHODS.indexOf(a.method)-METHODS.indexOf(b.method));
  const metricRun=r=>r && good(r.cost);
  function status(r){if(!r)return badge('Não executado');if(metricRun(r))return badge(r.status==='FINISHED'?'Solução viável':'Solução parcial','good');return badge('Sem solução','warn');}
  function setScopeOptions(){
    const all=unique(DB.runs);
    const select=$('instanceFilter');
    if(state.instance!=='all'&&!all.includes(state.instance))state.instance='all';
    select.innerHTML='<option value="all">Todas as instâncias</option>'+all.map(i=>`<option value="${h(i)}">${h(i)}</option>`).join('');
    select.value=state.instance;
    for(const [id,stateKey] of [['progressInstance','progressInstance'],['operatorInstance','operatorInstance']]) {
      if(!all.includes(state[stateKey]))state[stateKey]=all[0]??null;
      const el=$(id);
      el.innerHTML=all.map(i=>`<option value="${h(i)}">${h(i)}</option>`).join('');
      if(state[stateKey])el.value=state[stateKey];
    }
  }
  function table(headers,rows,options={}){
    const right=new Set(options.right||[]);
    return `<table class="data-table"><thead><tr>${headers.map((x,i)=>`<th class="${right.has(i)?'numeric':''}">${h(x)}</th>`).join('')}</tr></thead><tbody>${rows.length?rows.join(''):`<tr><td colspan="${headers.length}" class="none">Sem registros para esta seleção</td></tr>`}</tbody></table>`;
  }
  function renderKpis(){
    const a=runs(), viable=a.filter(metricRun), hit=a.filter(r=>metricRun(r)&&r.cost<=r.bks).length;
    const best=viable.filter(x=>good(x.gap)).sort((x,y)=>x.gap-y.gap)[0];
    const kpis=[
      ['Execuções encontradas',a.length,`${unique(a).length} instância(s) neste filtro`],
      ['Com solução viável',viable.length,`${a.length-viable.length} sem custo viável registrado`],
      ['Alcançaram ou superaram o BKS',hit,`de ${a.length} execuções`],
      ['Menor desvio ao BKS',best?percent(best.gap):'—',best?`${best.instance} · ${best.method}`:'Nenhuma solução registrada']
    ];
    $('kpis').innerHTML=kpis.map(([label,value,desc])=>`<div class="kpi"><div class="kpi-label">${h(label)}</div><div class="kpi-value">${h(value)}</div><div class="kpi-detail">${h(desc)}</div></div>`).join('');
    let message=a.length?`Das <strong>${a.length} execuções</strong> selecionadas, <strong>${viable.length}</strong> encontraram soluções viáveis. <strong>${hit}</strong> alcançaram ou superaram o BKS.`:'Nenhuma execução corresponde aos filtros selecionados.';
    if(best)message+=` O menor desvio foi <strong>${percent(best.gap)}</strong>, obtido por <strong>${h(best.method)}</strong> em <strong>${h(best.instance)}</strong>.`;
    if(a.some(r=>r.method==='FULL'&&!metricRun(r)))message+=' <strong>FULL sem solução registrada não significa problema inviável.</strong>';
    $('finding').innerHTML=message;
    $('overviewScope').textContent=state.instance==='all'?'Todas as instâncias':state.instance;
  }
  function groupedGapChart(){
    const a=runs(),insts=unique(a);
    const gaps=a.filter(r=>good(r.gap)).map(r=>r.gap), hi=Math.max(2,...gaps.map(x=>Math.max(0,x))), lo=Math.min(0,...gaps);
    if(!a.length)return empty('Nenhuma execução para mostrar.');
    const max=Math.ceil(hi*1.13*10)/10,min=lo<0?Math.floor(lo*1.13*10)/10:0,total=max-min;
    const zero=(0-min)/total*100;
    const colors=COLORS;
    return `<div class="grouped-chart">${insts.map(inst=>{
      const arr=a.filter(r=>r.instance===inst),bks=arr[0]?.bks;
      return `<div><div class="group-name"><b>${h(inst)}</b><small>BKS de referência: ${fmt(bks)}</small></div>${METHODS.filter(m=>state.methods.has(m)).map(m=>{
        const r=arr.find(x=>x.method===m),g=r?.gap;
        if(!good(g))return `<div class="group-bar missing"><span>${method(m)}</span><div class="bar-track"></div><span>Sem solução</span></div>`;
        const x0=Math.min(zero,(g-min)/total*100),wid=Math.max(1,Math.abs(g)/total*100);
        const bg=`background:linear-gradient(to right,transparent ${Math.max(0,zero-.3)}%,#95a7b9 ${zero}%,transparent ${Math.min(100,zero+.3)}%)`;
        return `<div class="group-bar"><span>${method(m)}</span><div class="bar-track" style="${bg}"><div class="bar-fill" style="margin-left:${x0}%;width:${Math.min(wid,100-x0)}%;background:${colors[m]}"></div></div><span>${percent(g)}</span></div>`;
      }).join('')}</div>`;
    }).join('')}<div class="muted" style="font-size:11px">A escala horizontal é compartilhada entre todas as instâncias deste gráfico (0% = custo igual ao BKS).</div></div>`;
  }
  function winnerRows(){
    const a=runs(),insts=unique(a);
    if(!insts.length)return empty('Sem dados.');
    return insts.map(i=>{
      const set=a.filter(r=>r.instance===i&&metricRun(r)),best=set.sort((x,y)=>x.cost-y.cost)[0];
      return `<div class="winner-row"><div><b>${h(i)}</b><small>BKS ${fmt(a.find(r=>r.instance===i)?.bks)}</small></div><div class="winner-metric">${best?`${method(best.method)}<strong>${fmt(best.cost)}</strong><small>${best.gap>0?`${percent(best.gap)} acima do BKS`:best.gap<0?`${percent(-best.gap)} abaixo do BKS`:'BKS alcançado'}</small>`:'<span class="none">Sem solução</span>'}</div></div>`;
    }).join('')+'<div class="muted" style="font-size:11px;margin-top:15px">Melhor valor registrado entre os métodos visíveis nos filtros. O BKS continua sendo a referência.</div>';
  }
  function summaryTable(){
    const a=runs(),insts=unique(a);
    const rows=insts.map(i=>{
      const bks=a.find(r=>r.instance===i)?.bks;
      const win=a.filter(r=>r.instance===i&&metricRun(r)).sort((x,y)=>x.cost-y.cost)[0]?.cost;
      return `<tr><td class="strong">${h(i)}</td><td class="numeric">${fmt(bks)}</td>${METHODS.map(m=>{
        const r=a.find(x=>x.instance===i&&x.method===m);
        return `<td class="numeric ${r?.cost===win&&good(win)?'best':''} ${!metricRun(r)?'none':''}">${metricRun(r)?fmt(r.cost):'—'}</td>`;
      }).join('')}</tr>`;
    });
    return table(['Instância','BKS','FULL','CLQ','CAD','ROT'],rows,{right:[1,2,3,4,5]});
  }
  function renderCompare(){
    const a=runs(),ninst=unique(a).length;
    const vals=METHODS.filter(m=>state.methods.has(m)).map(m=>{
      const all=a.filter(r=>r.method===m),v=all.filter(r=>good(r.gap));
      return {m,avg:average(v.map(r=>r.gap)),count:v.length,total:all.length};
    });
    const max=Math.max(1,...vals.map(r=>r.avg).filter(good));
    $('averageGap').innerHTML=vals.length?vals.map(x=>`<div class="bar-row"><div class="bar-label">${method(x.m)}</div><div class="bar-track"><div class="bar-fill" style="background:${COLORS[x.m]};width:${good(x.avg)?Math.max(0,x.avg/max*100):0}%"></div></div><div class="bar-value">${percent(x.avg)}</div></div><div class="muted" style="font-size:11px;margin:-7px 0 12px 93px">${x.count} de ${x.total} execuções com solução</div>`).join(''):empty('Nenhum método selecionado');
    $('successChart').innerHTML=vals.length?vals.map(x=>`<div class="bar-row"><div class="bar-label">${method(x.m)}</div><div class="bar-track"><div class="bar-fill" style="background:${COLORS[x.m]};width:${x.total?x.count/x.total*100:0}%"></div></div><div class="bar-value">${x.count}/${x.total}</div></div>`).join('')+'<p class="muted" style="font-size:12px;margin-top:18px">Cada barra corresponde à proporção de execuções com solução viável registrada.</p>':empty('Nenhum método selecionado');
    const rows=unique(a).flatMap(inst=>METHODS.filter(m=>state.methods.has(m)).map(m=>{
      const r=a.find(x=>x.instance===inst&&x.method===m);if(!r)return '';
      return `<tr><td>${h(inst)}</td><td>${method(m)}</td><td class="numeric">${fmt(r.bks)}</td><td class="numeric">${fmt(r.cost)}</td><td class="numeric">${good(r.gap)?percent(r.gap):'—'}</td><td>${status(r)}</td></tr>`;
    })).filter(Boolean);
    $('compareTable').innerHTML=table(['Instância','Método','BKS','Custo final','Desvio (%)','Resultado'],rows,{right:[2,3,4]});
  }
  const plotDimensions = {w:1000,h:330,left:74,right:28,top:28,bottom:50};
  function plotBase(xlo,xhi,ylo,yhi,xLabel,yLabel){
    const {w,h,left,right,top,bottom}=plotDimensions;
    const X=x=>left+(x-xlo)/(xhi-xlo||1)*(w-left-right),Y=y=>h-bottom-(y-ylo)/(yhi-ylo||1)*(h-top-bottom);
    let svg='';
    for(let i=0;i<=4;i++){
      const v=ylo+(yhi-ylo)*i/4, py=Y(v);
      svg+=`<line class="gridline" x1="${left}" y1="${py}" x2="${w-right}" y2="${py}"/><text class="axis" x="${left-12}" y="${py+4}" text-anchor="end">${fmt(v,yLabel==='Desvio ao BKS (%)'?1:0)}</text>`;
    }
    for(let i=0;i<=4;i++){
      const v=xlo+(xhi-xlo)*i/4,px=X(v);
      svg+=`<line class="gridline" x1="${px}" y1="${top}" x2="${px}" y2="${h-bottom}"/><text class="axis" x="${px}" y="${h-bottom+23}" text-anchor="middle">${fmt(v)}</text>`;
    }
    svg+=`<text class="axis" x="${(left+w-right)/2}" y="${h-6}" text-anchor="middle">${hLabel(xLabel)}</text><text class="axis" x="${left}" y="${top-10}">${hLabel(yLabel)}</text>`;
    return {svg,X,Y,w,h};
  }
  function hLabel(x){return h(x)}
  function renderProgress(){
    const inst=state.progressInstance;const a=METHODS.map(m=>run(inst,m)).filter(r=>r&&state.methods.has(r.method));
    if(!a.length){$('progressGraph').innerHTML=empty('Selecione uma instância e pelo menos um método.');$('progressLegend').innerHTML='';$('progressTable').innerHTML='';return;}
    const coords=a.filter(metricRun).flatMap(r=>r.progress.filter(p=>good(p[0])&&good(p[1])&&good(r.bks)).map(p=>[p[0],100*(p[1]-r.bks)/r.bks]));
    if(!coords.length){$('progressGraph').innerHTML=empty('Nenhum histórico de custos viáveis disponível para esta instância.');$('progressLegend').innerHTML='';}
    else{
      const vals=coords.map(x=>x[1]);
      const min=Math.min(0,...vals), max=Math.max(0,...vals);const pad=Math.max(.5,(max-min)*.13);
      const yMin=Math.min(0,min-pad),yMax=max+pad;
      const xMax=Math.max(3600,...a.map(r=>r.elapsed).filter(good));
      const p=plotBase(0,Math.ceil(xMax/100)*100,yMin,yMax,'Tempo ativo (segundos)','Desvio ao BKS (%)');
      let svg=p.svg+`<line x1="${p.X(0)}" y1="${p.Y(0)}" x2="${p.X(xMax)}" y2="${p.Y(0)}" class="bks-line"/>`;
      for(const r of a){
        if(!metricRun(r))continue;
        const points=r.progress.filter(q=>good(q[0])&&good(q[1])).sort((x,y)=>x[0]-y[0]);
        if(!points.length)continue;
        const first=points[0],end=good(r.elapsed)?Math.min(r.elapsed,xMax):3600;
        let d=`M ${p.X(first[0])} ${p.Y((first[1]-r.bks)/r.bks*100)}`;
        let prior=(first[1]-r.bks)/r.bks*100;
        for(const v of points.slice(1)){
          const next=(v[1]-r.bks)/r.bks*100;
          d+=` H ${p.X(v[0])} V ${p.Y(next)}`;prior=next;
        }
        d+=` H ${p.X(Math.max(end,points[points.length-1][0]))}`;
        svg+=`<path class="curve" stroke="${COLORS[r.method]}" d="${d}"/>`;
      }
      $('progressGraph').innerHTML=`<svg viewBox="0 0 ${p.w} ${p.h}" role="img" aria-label="Curvas do melhor desvio ao BKS ao longo do tempo para ${h(inst)}">${svg}</svg>`;
      $('progressLegend').innerHTML=a.map(r=>`<span><i style="background:${COLORS[r.method]}"></i>${h(r.method)}${metricRun(r)?'':' · sem solução'}</span>`).join('')+`<span><i style="background:#23947c"></i>BKS (0%)</span>`;
    }
    $('progressTable').innerHTML=table(['Método','Primeiro custo registrado','Custo final','Desvio ao BKS','Momento do melhor custo','Estado'],a.map(r=>{
      const first=r.progress?.[0]?.[1];return `<tr><td>${method(r.method)}</td><td class="numeric">${fmt(first)}</td><td class="numeric strong">${fmt(r.cost)}</td><td class="numeric">${percent(r.gap)}</td><td class="numeric">${time(r.timeBest)}</td><td>${status(r)}</td></tr>`;
    }),{right:[1,2,3,4]});
  }
  function operatorRuns(){return METHODS.slice(1).map(m=>run(state.operatorInstance,m)).filter(r=>r&&state.methods.has(r.method));}
  function renderOperators(){
    for(const btn of document.querySelectorAll('[data-operator]'))btn.classList.toggle('selected',btn.dataset.operator===state.operator);
    const r=state.methods.has(state.operator)?run(state.operatorInstance,state.operator):null,details=r?.detail||[];
    $('kappaHelp').textContent=state.operator==='ROT'?'κ = número de rotas inteiras selecionadas na vizinhança.':'κ = número de clientes livres selecionados na vizinhança.';
    if(!details.length){$('kappaGraph').innerHTML=empty('Sem iterações registradas para o operador ou instância selecionados.');}
    else{
      const values=details.filter(x=>good(x.t)&&good(x.k1)).sort((a,b)=>a.t-b.t);
      const xMax=Math.max(3600,...values.map(x=>x.t));const maxY=Math.max(3,...values.flatMap(x=>[x.k0,x.k1]).filter(good))+2;
      const p=plotBase(0,Math.ceil(xMax/100)*100,0,maxY,'Tempo ativo (segundos)','Tamanho da vizinhança (κ)');
      const svg=p.svg+`<path class="curve" stroke="${COLORS[state.operator]}" d="${values.map((x,i)=>`${i?'L':'M'} ${p.X(x.t)} ${p.Y(x.k1)}`).join(' ')}"/>`;
      $('kappaGraph').innerHTML=`<svg viewBox="0 0 ${p.w} ${p.h}" role="img" aria-label="Tamanho da vizinhança ao longo das iterações">${svg}</svg>`;
    }
    const it=details.length,improved=details.filter(x=>x.better).length,opts=details.map(x=>x.opt).filter(good);
    $('operatorMetrics').innerHTML=[
      ['Iterações concluídas',it,'Subproblemas efetivamente registrados'],
      ['Iterações com melhoria',it?`${fmt(improved)} (${percent(improved/it*100,1)})`:'—','Melhorias no incumbente da busca'],
      ['Tempo médio no solver',opts.length?`${fmt(average(opts),2)} s`:'—','Por subproblema, sem tempo de montagem']
    ].map(([label,v,desc])=>`<div class="metric-card"><small>${h(label)}</small><strong>${h(v)}</strong><p>${h(desc)}</p></div>`).join('');
    const rs=operatorRuns();
    $('operatorTable').innerHTML=table(['Operador','Iterações','Com melhoria','Taxa de melhoria','Solver médio','κ inicial → final'],rs.map(r=>{
      const n=r.detail.length,s=r.detail.filter(x=>x.better).length,avg=average(r.detail.map(x=>x.opt).filter(good));
      const first=r.detail[0],last=r.detail.at(-1);
      return `<tr><td>${method(r.method)}</td><td class="numeric">${fmt(n)}</td><td class="numeric">${fmt(s)}</td><td class="numeric">${n?percent(s/n*100,1):'—'}</td><td class="numeric">${good(avg)?fmt(avg,2)+' s':'—'}</td><td class="numeric">${good(first?.k0)&&good(last?.k1)?`${fmt(first.k0)} → ${fmt(last.k1)}`:'—'}</td></tr>`;
    }),{right:[1,2,3,4,5]});
  }
  function renderDetails(){
    const a=runs().filter(r=>`${r.instance} ${r.method} ${r.status}`.toLowerCase().includes(state.search.toLowerCase()));
    $('runTable').innerHTML=table(['Instância','Método','Estado','Custo final','Desvio ao BKS','Tempo ativo','Abrir'],a.map(r=>`<tr class="clickable" data-run="${h(r.id)}" tabindex="0"><td class="strong">${h(r.instance)}</td><td>${method(r.method)}</td><td>${status(r)}</td><td class="numeric">${fmt(r.cost)}</td><td class="numeric">${percent(r.gap)}</td><td class="numeric">${time(r.elapsed)}</td><td><button type="button" class="button" data-run="${h(r.id)}">Detalhes</button></td></tr>`),{right:[3,4,5]});
    const sample=DB.runs[0];
    $('metadata').innerHTML=`<div><b>Execuções carregadas:</b> ${fmt(DB.runs.length)}</div><div><b>Eventos nos logs:</b> ${fmt(DB.counts.events)}</div><div><b>Iterações registradas:</b> ${fmt(DB.counts.iterations)}</div>${sample?.gurobi?`<div><b>Gurobi:</b> ${h(sample.gurobi)}</div>`:''}`;
  }
  function render(){renderKpis();$('gapByInstance').innerHTML=groupedGapChart();$('winners').innerHTML=winnerRows();$('summaryTable').innerHTML=summaryTable();renderCompare();renderProgress();renderOperators();renderDetails();}
  function openRun(id){
    const r=DB.runs.find(x=>x.id===id);if(!r)return;
    $('dialogTitle').textContent=`${r.instance} · ${r.method}`;
    const fields=[['Semente',r.seed],['Estado',r.status],['Custo de referência (BKS)',fmt(r.bks)],['Custo encontrado',fmt(r.cost)],['Desvio ao BKS',percent(r.gap)],['Tempo total ativo',time(r.elapsed)],['Tempo até melhor solução',time(r.timeBest)],['Tempo inicialização FJ',time(r.fj)],['Tempo no solver',time(r.solver)],['Construção de modelos',time(r.build)],['Iterações registradas',r.iterations],['Subproblemas',r.subproblems],['BKS atingido?',r.hitBks?'Sim':'Não'],['BKS superado?',r.beatBks?'Sim':'Não']];
    $('dialogBody').innerHTML=`<div class="dialog-info"><dl>${fields.map(([k,v])=>`<div><dt>${h(k)}</dt><dd>${h(v??'—')}</dd></div>`).join('')}</dl>${r.failureReason?`<p style="margin-top:22px;color:#a54a35">Falha registrada: ${h(r.failureReason)}</p>`:''}</div>`;
    $('runDialog').showModal();
  }
  function csvExport(){
    const a=runs();const cols=['instance','method','status','seed','bks','cost','gap','elapsed','iterations','subproblems'];
    const csv=[cols.join(','),...a.map(r=>cols.map(k=>{
      const v=r[k];if(v===null||v===undefined)return '';const s=String(v);return '"'+s.replaceAll('"','""')+'"';
    }).join(','))].join('\r\n');
    const blob=new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8;'});const url=URL.createObjectURL(blob);const aEl=document.createElement('a');aEl.href=url;aEl.download='benchmark_cvrp_resultados_filtrados.csv';aEl.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  function switchView(v){state.view=v;for(const btn of document.querySelectorAll('.nav-link')){btn.classList.toggle('active',btn.dataset.view===v);}for(const el of document.querySelectorAll('.panel-view'))el.classList.toggle('active',el.dataset.panel===v);$('currentSection').textContent=TITLES[v];window.scrollTo({top:0,behavior:'smooth'});}
  async function refresh(){
    if(loading)return;loading=true;$('loadStatus').textContent='Atualizando…';$('errorBox').hidden=true;
    try{
      const next=await window.DashboardReader.load();DB=next;setScopeOptions();render();
      $('loadStatus').textContent=`${DB.runs.length} execuções · atualizado ${new Date().toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'})}`;
    }catch(err){$('loadStatus').textContent='Falha na leitura';$('errorBox').hidden=false;$('errorBox').textContent=`Não foi possível ler a pasta de resultados. Verifique se iniciou "python -m http.server 8000" na raiz do projeto e abriu http://localhost:8000/dashboard/. Detalhes: ${err.message}`;console.error(err);}finally{loading=false;}
  }
  function wire(){
    for(const nav of document.querySelectorAll('[data-view]'))nav.addEventListener('click',()=>switchView(nav.dataset.view));
    $('instanceFilter').addEventListener('change',e=>{state.instance=e.target.value;render();});
    for(const cb of document.querySelectorAll('#methodFilters input'))cb.addEventListener('change',e=>{if(e.target.checked)state.methods.add(e.target.value);else state.methods.delete(e.target.value);render();});
    $('clearFilters').addEventListener('click',()=>{state.instance='all';state.methods=new Set(METHODS);$('instanceFilter').value='all';document.querySelectorAll('#methodFilters input').forEach(x=>x.checked=true);render();});
    $('progressInstance').addEventListener('change',e=>{state.progressInstance=e.target.value;renderProgress();});
    $('operatorInstance').addEventListener('change',e=>{state.operatorInstance=e.target.value;renderOperators();});
    for(const b of document.querySelectorAll('[data-operator]'))b.addEventListener('click',()=>{state.operator=b.dataset.operator;renderOperators();});
    $('searchRun').addEventListener('input',e=>{state.search=e.target.value;renderDetails();});
    $('refresh').addEventListener('click',refresh);
    $('exportCsv').addEventListener('click',csvExport);
    $('runTable').addEventListener('click',e=>{const tr=e.target.closest('[data-run]');if(tr)openRun(tr.dataset.run);});
    $('runTable').addEventListener('keydown',e=>{if(e.key==='Enter'){const tr=e.target.closest('[data-run]');if(tr)openRun(tr.dataset.run);}});
    $('closeDialog').addEventListener('click',()=>$('runDialog').close());
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
    setInterval(()=>{if(!document.hidden)refresh();},30000);
  }
  wire();refresh();
})();
