/* ===========================================================================
   Dashboard do estudo CVRP — métricas por execução (método × instância)
   Lê ../resultados/resultados_quick.csv (QUICK_MODE = true) ou
   ../resultados/resultados.csv (QUICK_MODE = false) e apresenta, para cada
   execução: variáveis (colunas), restrições (linhas), tempo de execução,
   lower bound (best bound), upper bound (incumbente) e gap.
   Lê também os logs do Gurobi em ../logs/ (ou ../logs_quick/) e mostra o
   upper e o lower bound finais de cada execução e a evolução de ambos ao
   longo de cada execução.
   =========================================================================== */

const QUICK_MODE = false;
const ARQUIVO_RESULTADOS = QUICK_MODE ? "resultados_quick.csv" : "resultados.csv";
const CAMINHO_RESULTADOS = `../resultados/${ARQUIVO_RESULTADOS}`;
const DIR_LOGS = QUICK_MODE ? "logs_quick" : "logs";
const CAMINHO_LOGS = `../${DIR_LOGS}/`;
const LIMITES_PORTE = { pequena: 35, media: 100 };   // mesmos limites do notebook

// Mesmas cores e marcadores das figuras do notebook (tab10 do matplotlib).
const METODOS = {
  F1: { nome: "F1 – MTZ lifted",                       cor: "#1f77b4", ponto: "circle" },
  F2: { nome: "F2 – 1-commodity flow",                 cor: "#ff7f0e", ponto: "rect" },
  F3: { nome: "F3 – 2-commodity flow",                 cor: "#2ca02c", ponto: "triangle" },
  F4: { nome: "F4 – MCF2b (stronger multi-commodity)", cor: "#d62728", ponto: "rectRot" },
  F5: { nome: "F5 – branch-and-cut (RCC)",             cor: "#9467bd", ponto: "star" },
  F6: { nome: "F6 – Clarke-Wright (K rotas)",          cor: "#8c564b", ponto: "cross" },
  F7: { nome: "F7 – Clarke-Wright + 2-opt/Or-opt",     cor: "#e377c2", ponto: "crossRot" },
};
const EXATOS = ["F1", "F2", "F3", "F4", "F5"];
const HEURISTICOS = ["F6", "F7"];
const TODOS = [...EXATOS, ...HEURISTICOS];
const PORTES = ["pequena", "media", "grande"];
const ROTULO_PORTE = { pequena: "pequena (n ≤ 35)", media: "média (36–100)", grande: "grande (> 100)" };
const COLUNAS_NUMERICAS = [
  "n", "K", "Q", "num_vars", "num_constrs", "build_time", "runtime", "lb", "ub", "mip_gap", "time_limit",
];

// As seis métricas do estudo. `melhor` define o destaque nas tabelas comparativas.
const METRICAS = {
  num_vars:    { rotulo: "Variáveis (colunas)",       melhor: "min", soExatos: true },
  num_constrs: { rotulo: "Restrições (linhas)",       melhor: "min", soExatos: true },
  tempo:       { rotulo: "Tempo de execução",         melhor: "min", soExatos: false },
  lb:          { rotulo: "Lower bound (best bound)",  melhor: "max", soExatos: true },
  ub:          { rotulo: "Upper bound (incumbente)",  melhor: "min", soExatos: false },
  gap:         { rotulo: "Gap",                       melhor: "min", soExatos: true },
};

const estado = {
  linhas: [],
  metodosAtivos: new Set(TODOS),
  portesAtivos: new Set(PORTES),
  graficos: {},
  ordenacao: { coluna: "n", crescente: true },
  logs: [],
  ordenacaoLogs: { coluna: "n", crescente: true },
};

/* ---------------------------------------------------------------------------
   Leitura do CSV
   --------------------------------------------------------------------------- */

function analisarCSV(texto) {
  // Parser mínimo com suporte a campos entre aspas (o CSV vem do csv.DictWriter).
  const linhas = [];
  let campo = "", registro = [], entreAspas = false;
  for (let i = 0; i < texto.length; i++) {
    const c = texto[i];
    if (entreAspas) {
      if (c === '"' && texto[i + 1] === '"') { campo += '"'; i++; }
      else if (c === '"') entreAspas = false;
      else campo += c;
    } else if (c === '"') {
      entreAspas = true;
    } else if (c === ",") {
      registro.push(campo); campo = "";
    } else if (c === "\n" || c === "\r") {
      if (c === "\r" && texto[i + 1] === "\n") i++;
      registro.push(campo); linhas.push(registro); registro = []; campo = "";
    } else {
      campo += c;
    }
  }
  if (campo.length || registro.length) { registro.push(campo); linhas.push(registro); }
  const naoVazias = linhas.filter(r => r.length > 1 || (r.length === 1 && r[0] !== ""));
  if (naoVazias.length === 0) return [];
  const cabecalho = naoVazias[0].map(c => c.replace(/^\uFEFF/, "").trim());
  return naoVazias.slice(1).map(r => {
    const obj = {};
    cabecalho.forEach((chave, k) => { obj[chave] = r[k] !== undefined ? r[k] : ""; });
    return obj;
  });
}

function numero(valor) {
  const t = String(valor ?? "").trim().toLowerCase();
  if (t === "" || t === "nan" || t === "none" || t === "inf" || t === "-inf") return null;
  const x = Number(t);
  return Number.isFinite(x) ? x : null;
}

function converterLinha(bruta) {
  const l = { ...bruta };
  for (const coluna of COLUNAS_NUMERICAS) l[coluna] = numero(l[coluna]);
  l.status = String(l.status ?? "").trim() || "—";
  l.feasible_check = String(l.feasible_check) === "True" ? true
    : String(l.feasible_check) === "False" ? false : null;

  // Tempo de execução = construção do modelo + Runtime do Gurobi (o mesmo orçamento
  // TIME_LIMIT cobre os dois). Nas heurísticas só existe runtime.
  const partes = [l.build_time, l.runtime].filter(v => v !== null);
  l.tempo = partes.length ? partes.reduce((a, b) => a + b, 0) : null;

  // Gap = MIPGap do Gurobi; se ausente, recalculado a partir de lb e ub.
  l.gap = l.mip_gap;
  if (l.gap === null && l.lb !== null && l.ub !== null && l.ub !== 0) {
    l.gap = Math.abs(l.ub - l.lb) / Math.abs(l.ub);
  }
  if (l.gap !== null && l.gap > 1e10) l.gap = null;   // GRB.INFINITY: sem incumbente
  return l;
}

function prepararLinhas(brutas) {
  // Mantém só a última ocorrência de cada par (metodo, instancia), como no notebook.
  const porPar = new Map();
  for (const bruta of brutas) {
    const linha = converterLinha(bruta);
    if (!linha.metodo || !linha.instancia) continue;
    porPar.set(`${linha.metodo}|${linha.instancia}`, linha);
  }
  return [...porPar.values()].sort((a, b) => (a.n ?? 0) - (b.n ?? 0) || a.metodo.localeCompare(b.metodo));
}

async function carregarPadrao() {
  try {
    const resposta = await fetch(CAMINHO_RESULTADOS, { cache: "no-store" });
    if (!resposta.ok) throw new Error(`HTTP ${resposta.status}`);
    const texto = await resposta.text();
    iniciar(prepararLinhas(analisarCSV(texto)), ARQUIVO_RESULTADOS);
  } catch (erro) {
    mostrarAviso(
      `Não foi possível ler <code>${CAMINHO_RESULTADOS}</code> (${escapar(erro.message)}). ` +
      `Abra o dashboard por um servidor local — na raiz do projeto, rode ` +
      `<code>python -m http.server 8000</code> e acesse <code>http://localhost:8000/dashboard/</code> — ` +
      `ou use “Abrir outro CSV” no painel para escolher o arquivo manualmente.`
    );
    document.getElementById("fonte-dados").textContent = "nenhum resultado carregado";
  }
}

function carregarArquivoLocal(arquivo) {
  const leitor = new FileReader();
  leitor.onload = () => iniciar(prepararLinhas(analisarCSV(String(leitor.result))), arquivo.name);
  leitor.readAsText(arquivo, "utf-8");
}

function mostrarAviso(html) {
  const aviso = document.getElementById("aviso");
  aviso.innerHTML = html;
  aviso.hidden = false;
}
function esconderAviso() { document.getElementById("aviso").hidden = true; }

/* ---------------------------------------------------------------------------
   Estado, filtros e utilidades
   --------------------------------------------------------------------------- */

function iniciar(linhas, fonte) {
  estado.linhas = linhas;
  document.getElementById("fonte-dados").textContent =
    `${fonte}${QUICK_MODE ? " (QUICK_MODE)" : ""} · ${linhas.length} execuções`;
  esconderAviso();
  if (linhas.length === 0) {
    mostrarAviso("O arquivo foi lido, mas não contém execuções. Execute o runner do notebook antes de abrir o dashboard.");
  } else {
    const falhas = linhas.filter(l => l.feasible_check === false && l.status !== "HEURISTIC_K_INFEASIBLE");
    if (falhas.length) {
      mostrarAviso(
        `${falhas.length === 1 ? "1 execução" : `${falhas.length} execuções`} com validação independente falha ` +
        `(${falhas.map(l => `${escapar(l.metodo)} em ${escapar(l.instancia)}`).join(", ")}): ` +
        `o upper bound desses pares não foi confirmado.`
      );
    }
  }
  montarFiltros();
  renderizar();
}

function filtradas() {
  return estado.linhas.filter(l => estado.metodosAtivos.has(l.metodo) && estado.portesAtivos.has(l.porte));
}

function porMetodo(linhas, metodo) {
  return linhas.filter(l => l.metodo === metodo).sort((a, b) => a.n - b.n);
}

function ordemInstancias(linhas) {
  return [...new Map(linhas.map(l => [l.instancia, l.n])).entries()]
    .sort((a, b) => (a[1] ?? 0) - (b[1] ?? 0) || a[0].localeCompare(b[0]));
}

// Execução exata encerrada sem provar otimalidade (limite de tempo, com ou sem incumbente).
function naoProvado(l) {
  return EXATOS.includes(l.metodo) && (l.status === "TIME_LIMIT" || l.status === "NO_SOLUTION");
}

// Em NOT_BUILT, num_vars guarda a estimativa da guarda de memória, não o modelo real.
function ehEstimativa(l, chave) {
  return chave === "num_vars" && l.status === "NOT_BUILT";
}

function escapar(texto) {
  return String(texto).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmt(v, casas = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "";
  return Number(v).toLocaleString("pt-BR", { maximumFractionDigits: casas, minimumFractionDigits: 0 });
}
function fmtPct(v, casas = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "";
  return (100 * v).toLocaleString("pt-BR", { maximumFractionDigits: casas, minimumFractionDigits: casas }) + "%";
}
function fmtTempo(s) {
  if (s === null || s === undefined || Number.isNaN(s)) return "";
  if (s < 1) return `${fmt(s, 3)} s`;
  if (s < 90) return `${fmt(s, 1)} s`;
  if (s < 3600) {
    const m = Math.floor(s / 60);
    return `${m} min ${String(Math.floor(s - 60 * m)).padStart(2, "0")} s`;
  }
  const h = Math.floor(s / 3600);
  const m = Math.floor((s - 3600 * h) / 60);
  return `${h} h ${String(m).padStart(2, "0")} min`;
}
function detalheTempo(l) {
  if (l.build_time === null) return null;
  return `construção ${fmtTempo(l.build_time)} + otimização ${fmtTempo(l.runtime ?? 0) || "0 s"}`;
}

function iguais(a, b) {
  return a !== null && b !== null && a !== undefined && b !== undefined &&
    Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(b));
}
function melhorValor(registros, chave) {
  const valores = registros
    .filter(r => r && r[chave] !== null && r[chave] !== undefined && !ehEstimativa(r, chave))
    .map(r => r[chave]);
  if (valores.length < 2) return null;
  return METRICAS[chave].melhor === "max" ? Math.max(...valores) : Math.min(...valores);
}

function montarFiltros() {
  const caixaMetodos = document.getElementById("filtro-metodos");
  caixaMetodos.innerHTML = "";
  const presentes = new Set([...estado.linhas.map(l => l.metodo), ...estado.logs.map(l => l.metodo)]);
  for (const [id, m] of Object.entries(METODOS)) {
    if (!presentes.has(id)) continue;
    caixaMetodos.appendChild(criarChip(id, m.nome, m.cor, estado.metodosAtivos));
  }
  const caixaPortes = document.getElementById("filtro-portes");
  caixaPortes.innerHTML = "";
  const portesPresentes = new Set([
    ...estado.linhas.map(l => l.porte),
    ...estado.logs.map(l => infoInstancia(l.instancia).porte),
  ]);
  for (const p of PORTES) {
    if (!portesPresentes.has(p)) continue;
    caixaPortes.appendChild(criarChip(p, ROTULO_PORTE[p], "#93a1b0", estado.portesAtivos));
  }
}

function criarChip(id, rotulo, cor, conjunto) {
  const chip = document.createElement("button");
  chip.type = "button";
  chip.className = "chip" + (conjunto.has(id) ? "" : " desligado");
  chip.style.setProperty("--cor", cor);
  chip.setAttribute("aria-pressed", conjunto.has(id));
  chip.innerHTML = `<span class="ponto"></span>${escapar(rotulo)}`;
  chip.addEventListener("click", () => {
    if (conjunto.has(id)) conjunto.delete(id); else conjunto.add(id);
    chip.classList.toggle("desligado", !conjunto.has(id));
    chip.setAttribute("aria-pressed", conjunto.has(id));
    renderizar();
  });
  return chip;
}

function montarSeletorInstancia() {
  const seletor = document.getElementById("sel-instancia");
  const atual = seletor.value;
  const instancias = ordemInstancias(estado.linhas.filter(l => estado.portesAtivos.has(l.porte)));
  seletor.innerHTML = instancias
    .map(([nome, n]) => `<option value="${escapar(nome)}">${escapar(nome)} (n = ${fmt(n, 0)})</option>`)
    .join("");
  if (instancias.some(([nome]) => nome === atual)) seletor.value = atual;
}

/* ---------------------------------------------------------------------------
   Gráficos (Chart.js)
   --------------------------------------------------------------------------- */

Chart.defaults.font.family = '"IBM Plex Sans", "Segoe UI", Helvetica, Arial, sans-serif';
Chart.defaults.font.size = 12;
Chart.defaults.color = "#5c6875";
Chart.defaults.plugins.legend.labels.usePointStyle = true;
Chart.defaults.plugins.legend.labels.boxWidth = 8;

function desenhar(id, configuracao, textoVazio = null) {
  if (estado.graficos[id]) estado.graficos[id].destroy();
  const canvas = document.getElementById(id);
  estado.graficos[id] = new Chart(canvas, configuracao);
  const caixa = canvas.parentElement;
  let aviso = caixa.querySelector(".vazio-grafico");
  if (textoVazio) {
    if (!aviso) {
      aviso = document.createElement("p");
      aviso.className = "vazio-grafico";
      caixa.appendChild(aviso);
    }
    aviso.textContent = textoVazio;
    aviso.hidden = false;
  } else if (aviso) {
    aviso.hidden = true;
  }
}

// Em eixos log, rotula só as marcas cuja mantissa está na lista (1, 2, 5…).
function rotuloLog(v, mantissas) {
  if (!(v > 0)) return "";
  const expoente = Math.floor(Math.log10(v) + 1e-9);
  const mantissa = v / 10 ** expoente;
  return mantissas.some(k => Math.abs(mantissa - k) < 1e-6) ? Number(v).toLocaleString("pt-BR") : "";
}

function eixoN() {
  return {
    type: "logarithmic",
    title: { display: true, text: "n (número de clientes)" },
    grid: { color: "#e6eaee" },
    ticks: { autoSkip: false, callback: v => rotuloLog(v, [1, 2, 5]) },
  };
}

function eixoY(titulo, opcoes = {}) {
  return {
    type: opcoes.log ? "logarithmic" : "linear",
    title: { display: true, text: titulo },
    grid: { color: "#e6eaee" },
    ticks: {
      callback: v => {
        if (opcoes.log) return rotuloLog(v, [1]);
        const texto = Number(v).toLocaleString("pt-BR");
        return opcoes.percentual ? `${texto}%` : texto;
      },
    },
    ...(opcoes.extra || {}),
  };
}

function opcoesBase(titulo) {
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: { duration: 250 },
    interaction: { mode: "nearest", intersect: true },
    plugins: {
      title: { display: Boolean(titulo), text: titulo, color: "#1a222c", font: { size: 14, weight: "500" }, align: "start" },
      legend: { position: "bottom" },
    },
  };
}

// Série de um método: pontos (n, métrica). Marcador vazio quando a execução não provou otimalidade.
function serieMetrica(linhas, metodo, chave, opcoes = {}) {
  const pontos = porMetodo(linhas, metodo)
    .filter(l => l[chave] !== null && !(opcoes.excluir && opcoes.excluir(l)))
    .map(l => {
      let y = l[chave];
      if (opcoes.percentual) y = 100 * y;
      if (opcoes.piso) y = Math.max(y, opcoes.piso);
      return { x: l.n, y, linha: l };
    });
  if (!pontos.length) return null;
  const m = METODOS[metodo];
  return {
    label: m.nome,
    data: pontos,
    showLine: true,
    borderColor: m.cor,
    backgroundColor: m.cor,
    borderWidth: 1.5,
    pointStyle: m.ponto,
    pointRadius: 5,
    pointHoverRadius: 7,
    pointBorderWidth: 2,
    pointBorderColor: m.cor,
    pointBackgroundColor: ctx => (ctx.raw && ctx.raw.linha && naoProvado(ctx.raw.linha)) ? "#ffffff" : m.cor,
    tension: 0,
  };
}

// Tooltip comum: instância no título, valor da métrica, status e detalhes opcionais.
function dicaPadrao(formatar, detalhar) {
  return {
    filter: item => Boolean(item.raw && item.raw.linha),
    callbacks: {
      title: itens => itens.length ? `${itens[0].raw.linha.instancia} (n = ${itens[0].raw.linha.n})` : "",
      label: item => {
        const l = item.raw.linha;
        const nome = METODOS[l.metodo] ? METODOS[l.metodo].nome : l.metodo;
        if (l.status === "NOT_BUILT") {
          return [`${nome}: não construído`, `estimativa: ${fmt(l.num_vars, 0)} variáveis`];
        }
        const partes = [`${nome}: ${formatar(l)}`, `status: ${l.status}`];
        const extra = detalhar ? detalhar(l) : null;
        if (extra) partes.push(extra);
        return partes;
      },
    },
  };
}

function graficoMetricaPorN(id, linhas, metodos, chave, opcoes) {
  const datasets = metodos
    .map(m => serieMetrica(linhas, m, chave, { percentual: opcoes.percentual, piso: opcoes.piso, excluir: opcoes.excluir }))
    .filter(Boolean);
  const temDados = datasets.length > 0;
  datasets.push(...(opcoes.extras || []));
  const configuracao = opcoesBase(opcoes.titulo);
  configuracao.plugins.tooltip = dicaPadrao(opcoes.formatar, opcoes.detalhar);
  configuracao.scales = {
    x: eixoN(),
    y: eixoY(opcoes.rotuloY, { log: opcoes.logY, percentual: opcoes.percentual, extra: opcoes.yExtra }),
  };
  desenhar(id, { type: "scatter", data: { datasets }, options: configuracao },
    temDados || (opcoes.extras || []).length ? null : "Nenhuma execução com esta métrica nos filtros atuais.");
}

function renderizar() {
  const linhas = filtradas();
  const exatos = EXATOS.filter(m => estado.metodosAtivos.has(m));
  const todos = TODOS.filter(m => estado.metodosAtivos.has(m));

  renderizarVariaveis(linhas, exatos);
  graficoMetricaPorN("g-num-constrs", linhas, exatos, "num_constrs", {
    titulo: "Restrições (linhas) × n", rotuloY: "restrições", logY: true,
    formatar: l => `${fmt(l.num_constrs, 0)} restrições`,
    detalhar: l => l.metodo === "F5" ? "inclui as lazy constraints adicionadas" : null,
  });
  renderizarTempo(linhas, todos);
  graficoMetricaPorN("g-gap", linhas, exatos, "gap", {
    titulo: "Gap final × n", rotuloY: "gap = |ub − lb| / |ub|", percentual: true,
    formatar: l => fmtPct(l.gap),
    detalhar: l => `lb = ${fmt(l.lb, 2)} · ub = ${fmt(l.ub, 2)}`,
    yExtra: { beginAtZero: true },
  });

  montarSeletorInstancia();
  renderizarInstancia();
  renderizarComparacao(linhas);
  renderizarTabelaCompleta(linhas);
  renderizarLogs();
}

function renderizarVariaveis(linhas, exatos) {
  const estimados = linhas.filter(l => exatos.includes(l.metodo) && l.status === "NOT_BUILT" && l.num_vars !== null);
  const extras = estimados.length ? [{
    label: "estimativa (não construído)",
    data: estimados.map(l => ({ x: l.n, y: l.num_vars, linha: l })),
    showLine: false,
    pointStyle: "crossRot",
    pointRadius: 7,
    pointHoverRadius: 9,
    pointBorderWidth: 2,
    pointBorderColor: estimados.map(l => METODOS[l.metodo].cor),
    borderColor: "#5c6875",
    backgroundColor: "transparent",
  }] : [];
  graficoMetricaPorN("g-num-vars", linhas, exatos, "num_vars", {
    titulo: "Variáveis (colunas) × n", rotuloY: "variáveis", logY: true,
    formatar: l => `${fmt(l.num_vars, 0)} variáveis`,
    excluir: l => l.status === "NOT_BUILT",
    extras,
  });
}

function renderizarTempo(linhas, metodos) {
  const piso = 1e-3;
  const datasets = metodos.map(m => serieMetrica(linhas, m, "tempo", { piso })).filter(Boolean);
  const temDados = datasets.length > 0;

  const limites = linhas.filter(l => EXATOS.includes(l.metodo) && l.time_limit !== null).map(l => l.time_limit);
  const limite = limites.length ? Math.max(...limites) : null;
  const ns = linhas.map(l => l.n).filter(v => v !== null && v > 0);
  const topo = Math.max(1, limite ?? 0, ...linhas.map(l => l.tempo ?? 0));

  if (limite !== null && ns.length) {
    datasets.push({
      label: `limite de tempo (${fmt(limite, 0)} s)`,
      data: [{ x: Math.min(...ns), y: limite }, { x: Math.max(...ns), y: limite }],
      showLine: true,
      borderColor: "#93a1b0",
      backgroundColor: "#93a1b0",
      borderDash: [6, 4],
      borderWidth: 1,
      pointRadius: 0,
      pointHoverRadius: 0,
      pointStyle: "line",
    });
  }
  const naoConstruidos = linhas.filter(l => l.status === "NOT_BUILT");
  if (naoConstruidos.length) {
    datasets.push({
      label: "não construído",
      data: naoConstruidos.map(l => ({ x: l.n, y: topo * 2.5, linha: l })),
      showLine: false,
      pointStyle: "crossRot",
      pointRadius: 7,
      pointBorderWidth: 2,
      pointBorderColor: naoConstruidos.map(l => METODOS[l.metodo].cor),
      borderColor: "#5c6875",
      backgroundColor: "transparent",
    });
  }

  const configuracao = opcoesBase("Tempo de execução × n");
  configuracao.plugins.tooltip = dicaPadrao(l => fmtTempo(l.tempo), detalheTempo);
  configuracao.scales = { x: eixoN(), y: eixoY("tempo (s)", { log: true }) };
  desenhar("g-tempo", { type: "scatter", data: { datasets }, options: configuracao },
    temDados || naoConstruidos.length ? null : "Nenhuma execução com tempo registrado nos filtros atuais.");
}

function renderizarInstancia() {
  const nome = document.getElementById("sel-instancia").value;
  const info = document.getElementById("info-instancia");
  const porM = new Map(estado.linhas.filter(l => l.instancia === nome).map(l => [l.metodo, l]));
  const linhas = TODOS.filter(m => estado.metodosAtivos.has(m) && porM.has(m)).map(m => porM.get(m));
  const colunas = [
    ["metodo", "método", "texto"], ["status", "status", "texto"],
    ["num_vars", "variáveis"], ["num_constrs", "restrições"], ["tempo", "tempo de execução"],
    ["lb", "lower bound"], ["ub", "upper bound"], ["gap", "gap"],
  ];

  if (!nome || !linhas.length) {
    info.textContent = "";
    desenhar("g-limitantes", { type: "bar", data: { labels: [], datasets: [] }, options: opcoesBase("") },
      "Nenhuma execução nos filtros atuais.");
    montarTabela(document.getElementById("tabela-instancia"), colunas, []);
    return;
  }
  const ref = linhas[0];
  info.textContent = `n = ${fmt(ref.n, 0)} · K = ${fmt(ref.K, 0)} · Q = ${fmt(ref.Q, 0)} · porte ${ROTULO_PORTE[ref.porte] || ref.porte}`;

  const cores = linhas.map(l => METODOS[l.metodo].cor);
  const datasets = [
    {
      type: "bar",
      label: "intervalo lb–ub (gap)",
      data: linhas.map(l => (l.lb !== null && l.ub !== null) ? [Math.min(l.lb, l.ub), Math.max(l.lb, l.ub)] : null),
      backgroundColor: cores.map(c => c + "40"),
      borderColor: cores,
      borderWidth: 1.5,
      borderSkipped: false,
      barPercentage: 0.35,
      order: 3,
    },
    {
      type: "line",
      label: "upper bound (incumbente)",
      data: linhas.map(l => l.ub),
      showLine: false,
      pointStyle: linhas.map(l => METODOS[l.metodo].ponto),
      pointRadius: 7,
      pointHoverRadius: 9,
      pointBorderWidth: 2,
      pointBorderColor: cores,
      pointBackgroundColor: linhas.map(l => naoProvado(l) ? "#ffffff" : METODOS[l.metodo].cor),
      order: 1,
    },
    {
      type: "line",
      label: "lower bound (best bound)",
      data: linhas.map(l => l.lb),
      showLine: false,
      pointStyle: "line",
      pointRadius: 14,
      pointHoverRadius: 16,
      pointBorderWidth: 3,
      pointBorderColor: cores,
      order: 2,
    },
  ];
  const temValores = linhas.some(l => l.lb !== null || l.ub !== null);

  const configuracao = opcoesBase(`${nome}: lower bound e upper bound por método`);
  configuracao.interaction = { mode: "index", intersect: false };
  configuracao.plugins.legend.labels = {
    generateLabels: grafico => [
      { text: "upper bound (incumbente)", pointStyle: "circle", fillStyle: "#1a222c", strokeStyle: "#1a222c", lineWidth: 2, datasetIndex: 1, hidden: !grafico.isDatasetVisible(1) },
      { text: "lower bound (best bound)", pointStyle: "line", fillStyle: "#1a222c", strokeStyle: "#1a222c", lineWidth: 3, datasetIndex: 2, hidden: !grafico.isDatasetVisible(2) },
      { text: "intervalo lb–ub (gap)", pointStyle: "rect", fillStyle: "#93a1b040", strokeStyle: "#93a1b0", lineWidth: 1.5, datasetIndex: 0, hidden: !grafico.isDatasetVisible(0) },
    ],
  };
  configuracao.plugins.tooltip = {
    filter: item => item.raw !== null && item.raw !== undefined,
    callbacks: {
      title: itens => {
        if (!itens.length) return "";
        const l = linhas[itens[0].dataIndex];
        return `${METODOS[l.metodo].nome} — ${l.status}`;
      },
      label: item => {
        const l = linhas[item.dataIndex];
        if (item.datasetIndex === 1) return `upper bound: ${fmt(l.ub, 2)}`;
        if (item.datasetIndex === 2) return `lower bound: ${fmt(l.lb, 2)}`;
        return `gap: ${fmtPct(l.gap)}`;
      },
    },
  };
  configuracao.scales = {
    x: { grid: { display: false } },
    y: eixoY("custo", { extra: { beginAtZero: false, grace: "4%" } }),
  };
  desenhar("g-limitantes", { type: "bar", data: { labels: linhas.map(l => l.metodo), datasets }, options: configuracao },
    temValores ? null : "Nenhum método com lower ou upper bound nesta instância.");

  montarTabela(document.getElementById("tabela-instancia"), colunas, linhas,
    { destacar: ["num_vars", "num_constrs", "tempo", "lb", "ub", "gap"] });
}

/* ---------------------------------------------------------------------------
   Tabelas
   --------------------------------------------------------------------------- */

function celulaSemValor(l) {
  if (!l) return `<span class="vazio" title="não executado">·</span>`;
  const rotulos = {
    NOT_BUILT: "NB", NO_SOLUTION: "sem solução", HEURISTIC_K_INFEASIBLE: "sem K rotas",
    ERROR: "erro", INFEASIBLE: "inviável", TIME_LIMIT: "limite",
  };
  return `<span class="vazio" title="${escapar(l.status)}">${rotulos[l.status] || "—"}</span>`;
}

function renderizarComparacao(linhas) {
  const chave = document.getElementById("sel-metrica").value;
  const definicao = METRICAS[chave];
  const presentes = new Set(linhas.map(l => l.metodo));
  const metodos = (definicao.soExatos ? EXATOS : TODOS).filter(m => estado.metodosAtivos.has(m) && presentes.has(m));
  const instancias = ordemInstancias(linhas);
  const indice = new Map(linhas.map(l => [`${l.metodo}|${l.instancia}`, l]));
  const tabela = document.getElementById("tabela-comparacao");
  document.getElementById("nota-comparacao").textContent =
    definicao.soExatos ? "Métrica definida só para os métodos exatos (F1–F5)." : "";

  if (!metodos.length || !instancias.length) {
    tabela.innerHTML = `<tbody><tr><td class="texto vazio">Nenhuma execução nos filtros atuais.</td></tr></tbody>`;
    return;
  }
  const cabecalho = `<thead><tr><th class="texto">instância</th><th>n</th>${metodos.map(m =>
    `<th title="${escapar(METODOS[m].nome)}"><span class="marca" style="--cor:${METODOS[m].cor}"></span>${m}</th>`).join("")}</tr></thead>`;
  const corpo = instancias.map(([nome, n]) => {
    const registros = metodos.map(m => indice.get(`${m}|${nome}`));
    const melhor = melhorValor(registros, chave);
    const celulas = registros.map((r, k) => {
      if (!r || r[chave] === null) return `<td>${celulaSemValor(r)}</td>`;
      const classes = [];
      if (melhor !== null && !ehEstimativa(r, chave) && iguais(r[chave], melhor)) classes.push("melhor");
      if (["lb", "ub", "gap"].includes(chave) && naoProvado(r)) classes.push("nao-provado");
      return `<td class="${classes.join(" ")}" title="${escapar(METODOS[metodos[k]].nome)} · ${escapar(r.status)}">${formatarCelula(chave, r)}</td>`;
    }).join("");
    return `<tr><td class="texto">${escapar(nome)}</td><td>${fmt(n, 0)}</td>${celulas}</tr>`;
  }).join("");
  tabela.innerHTML = `${cabecalho}<tbody>${corpo}</tbody>`;
}

function renderizarTabelaCompleta(linhas) {
  const colunas = [
    ["metodo", "método", "texto"], ["instancia", "instância", "texto"], ["porte", "porte", "texto"], ["n", "n"],
    ["status", "status", "texto"], ["num_vars", "variáveis"], ["num_constrs", "restrições"],
    ["tempo", "tempo de execução"], ["lb", "lower bound"], ["ub", "upper bound"], ["gap", "gap"],
  ];
  montarTabela(document.getElementById("tabela-completa"), colunas, ordenarRegistros(linhas, estado.ordenacao), {
    ordenacao: estado.ordenacao,
    aoOrdenar: () => renderizarTabelaCompleta(filtradas()),
  });
}

// Ordena pela coluna escolhida; vazios sempre no fim; empate desfeito por n e método.
function ordenarRegistros(registros, { coluna, crescente }) {
  return [...registros].sort((a, b) => {
    const va = a[coluna], vb = b[coluna];
    const vazioA = va === null || va === undefined || va === "";
    const vazioB = vb === null || vb === undefined || vb === "";
    if (vazioA !== vazioB) return vazioA ? 1 : -1;
    let cmp = 0;
    if (!vazioA) {
      cmp = typeof va === "number" && typeof vb === "number" ? va - vb : String(va).localeCompare(String(vb));
      if (!crescente) cmp = -cmp;
    }
    return cmp || (a.n ?? 0) - (b.n ?? 0) || String(a.metodo).localeCompare(String(b.metodo));
  });
}

function formatarCelula(chave, r) {
  const v = r[chave];
  if (v === null || v === undefined || v === "") return `<span class="vazio">—</span>`;
  switch (chave) {
    case "metodo": {
      const m = METODOS[v];
      return m ? `<span class="marca" style="--cor:${m.cor}"></span>${escapar(v)}` : escapar(v);
    }
    case "porte": return escapar(ROTULO_PORTE[v] || v);
    case "status": return `<span class="status-${escapar(v)}">${escapar(v)}</span>`;
    case "num_vars":
      return ehEstimativa(r, chave)
        ? `<span class="estimado" title="estimativa da guarda de memória; o modelo não foi construído">~${fmt(v, 0)}</span>`
        : fmt(v, 0);
    case "num_constrs": case "n": return fmt(v, 0);
    case "lb": case "ub": return fmt(v, 2);
    case "gap": return fmtPct(v);
    case "tempo": {
      const detalhe = detalheTempo(r);
      return detalhe ? `<span title="${escapar(detalhe)}">${fmtTempo(v)}</span>` : fmtTempo(v);
    }
    default: return escapar(v);
  }
}

function montarTabela(tabela, colunas, registros, {
  ordenacao = null, aoOrdenar = null, destacar = [], formatar = formatarCelula,
  textoVazio = "Nenhuma execução nos filtros atuais.",
} = {}) {
  const ordenavel = Boolean(ordenacao);
  const melhores = Object.fromEntries(destacar.map(chave => [chave, melhorValor(registros, chave)]));
  tabela.classList.toggle("ordenavel", ordenavel);
  const cabecalho = colunas.map(([chave, rotulo, tipo]) => {
    const ordenada = ordenavel && ordenacao.coluna === chave;
    const classe = [tipo === "texto" ? "texto" : "", ordenada ? "ordenado" : ""].join(" ").trim();
    const seta = ordenada ? (ordenacao.crescente ? " ↑" : " ↓") : "";
    return `<th class="${classe}" data-chave="${chave}">${rotulo}${seta}</th>`;
  }).join("");
  const corpo = registros.map(r => `<tr>${colunas.map(([chave, , tipo]) => {
    const classes = [];
    if (tipo === "texto") classes.push("texto");
    const melhor = melhores[chave];
    if (melhor !== undefined && melhor !== null && !ehEstimativa(r, chave) && iguais(r[chave], melhor)) classes.push("melhor");
    return `<td class="${classes.join(" ")}">${formatar(chave, r)}</td>`;
  }).join("")}</tr>`).join("");
  tabela.innerHTML = `<thead><tr>${cabecalho}</tr></thead><tbody>${corpo ||
    `<tr><td colspan="${colunas.length}" class="texto vazio">${escapar(textoVazio)}</td></tr>`}</tbody>`;
  if (ordenavel) {
    tabela.querySelectorAll("th").forEach(th => {
      th.addEventListener("click", () => {
        const chave = th.dataset.chave;
        if (ordenacao.coluna === chave) ordenacao.crescente = !ordenacao.crescente;
        else { ordenacao.coluna = chave; ordenacao.crescente = true; }
        if (aoOrdenar) aoOrdenar();
      });
    });
  }
}

/* ===========================================================================
   Logs do Gurobi
   Um log por execução exata: ../logs/{metodo}_{instancia}.log (o notebook apaga
   o arquivo antes de cada execução). As heurísticas F6/F7 não geram log.
   =========================================================================== */

const PADRAO_NOME_LOG = /^(F\d+)_(.+)\.log$/i;
const ROTULO_STATUS_LOG = {
  OPTIMAL: "ótimo provado",
  TIME_LIMIT: "limite de tempo",
  INFEASIBLE: "inviável",
  INF_OR_UNBD: "inviável ou ilimitado",
  INTERRUPTED: "interrompido",
  NODE_LIMIT: "limite de nós",
  SOLUTION_LIMIT: "limite de soluções",
  WORK_LIMIT: "limite de trabalho",
  MEM_LIMIT: "limite de memória",
  INCOMPLETO: "log sem fechamento",
  SEM_OTIMIZACAO: "optimize() não chamado",
};
const ROTULO_ORIGEM = {
  inicial: "heurística antes do B&B",
  raiz: "relaxação da raiz",
  H: "heurística (H)",
  "*": "solução em nó (*)",
  linha: "progresso",
  final: "fim da execução",
};

function valorLog(texto) {
  const t = String(texto ?? "").replace(/,$/, "").trim();
  if (t === "" || t === "-") return null;
  const x = Number(t);
  return Number.isFinite(x) && Math.abs(x) < 1e99 ? x : null;
}
function percentualLog(texto) {
  const t = String(texto ?? "").trim();
  if (!t.endsWith("%")) return null;
  const x = Number(t.slice(0, -1));
  return Number.isFinite(x) ? x / 100 : null;
}
function gapDe(ub, lb) {
  if (ub === null || ub === undefined || lb === null || lb === undefined) return null;
  return Math.abs(ub - lb) / Math.max(Math.abs(ub), 1e-10);
}

// Linha da tabela de progresso do branch-and-bound, por exemplo:
//   "H 3561  2960                     995.0000000  511.42069  48.6%  48.7   16s"
//   "  3571  2678  575.61654  235  123  972.00000  512.43924  47.3%  48.6   20s"
//   " 14744  2139     cutoff   49       521.00000  517.34572  0.70%  53.2   80s"
// As cinco últimas colunas são sempre: Incumbent, BestBd, Gap, It/Node, Time.
function linhaProgresso(linha) {
  const tokens = linha.trim().split(/\s+/);
  if (tokens.length < 7) return null;
  const tempo = tokens[tokens.length - 1].match(/^(\d+)s$/);
  if (!tempo) return null;
  let origem = "linha";
  const marca = tokens[0].match(/^([H*])(\d*)$/);
  if (marca) {
    origem = marca[1];
    if (marca[2]) tokens[0] = marca[2]; else tokens.shift();
  }
  const nos = Number(tokens[0]), abertos = Number(tokens[1]);
  if (!Number.isInteger(nos) || !Number.isInteger(abertos)) return null;
  const k = tokens.length;
  return {
    t: Number(tempo[1]),
    ub: valorLog(tokens[k - 5]),
    lb: valorLog(tokens[k - 4]),
    nos, abertos, origem,
  };
}

function analisarLog(texto) {
  let corpo = String(texto).replace(/\r\n?/g, "\n");
  // Se o arquivo acumulou mais de uma sessão, vale a última.
  const sessao = corpo.lastIndexOf("logging started");
  if (sessao >= 0) corpo = corpo.slice(corpo.lastIndexOf("\n", sessao) + 1);

  const log = {
    versao: null, limiteTempo: null, otimizou: false, linhasModelo: null, colunasModelo: null,
    raiz: null, eventos: [], final: {}, status: null,
  };
  let tAtual = 0;
  let naTabela = false;
  for (const bruta of corpo.split("\n")) {
    const l = bruta.trimEnd();
    let m;
    if ((m = l.match(/^Set parameter TimeLimit to value\s+(\S+)/))) {
      log.limiteTempo = valorLog(m[1]);
    } else if ((m = l.match(/^Gurobi Optimizer version (\S+)/))) {
      log.versao = m[1];
    } else if ((m = l.match(/^Optimize a model with (\d+) rows, (\d+) columns/))) {
      // Um novo optimize() no mesmo arquivo recomeça a trajetória.
      Object.assign(log, { otimizou: true, linhasModelo: +m[1], colunasModelo: +m[2], raiz: null, eventos: [], final: {}, status: null });
      tAtual = 0;
      naTabela = false;
    } else if ((m = l.match(/^Presolve time:\s*([\d.]+)s/))) {
      tAtual = Number(m[1]);
    } else if ((m = l.match(/^Found heuristic solution: objective\s+(\S+)/))) {
      log.eventos.push({ t: tAtual, ub: valorLog(m[1]), lb: null, nos: null, abertos: null, origem: "inicial" });
    } else if ((m = l.match(/^Root relaxation: objective\s+([^,\s]+),.*?([\d.]+) seconds/))) {
      const lb = valorLog(m[1]);
      if (lb !== null) {
        log.raiz = lb;
        log.eventos.push({ t: tAtual + Number(m[2]), ub: null, lb, nos: null, abertos: null, origem: "raiz" });
      }
    } else if (/^\s*Expl\s+Unexpl/.test(l)) {
      naTabela = true;
    } else if ((m = l.match(/^Explored (\d+) nodes \((\d+) simplex iterations\) in ([\d.]+) seconds/))) {
      log.final.nos = +m[1];
      log.final.tempo = +m[3];
      naTabela = false;
    } else if ((m = l.match(/^Best objective (\S+), best bound (\S+), gap (\S+)/))) {
      log.final.ub = valorLog(m[1]);
      log.final.lb = valorLog(m[2]);
      log.final.gap = percentualLog(m[3]);
      log.final.temLinha = true;
    } else if (/^Optimal solution found/.test(l)) {
      log.status = "OPTIMAL";
    } else if (/^Time limit reached/.test(l)) {
      log.status = "TIME_LIMIT";
    } else if (/^Model is infeasible or unbounded/.test(l)) {
      log.status = "INF_OR_UNBD";
    } else if (/^Model is infeasible/.test(l)) {
      log.status = "INFEASIBLE";
    } else if (/^Solve interrupted/.test(l)) {
      log.status = "INTERRUPTED";
    } else if ((m = l.match(/^(Node|Solution|Work|Memory) limit reached/))) {
      log.status = { Node: "NODE_LIMIT", Solution: "SOLUTION_LIMIT", Work: "WORK_LIMIT", Memory: "MEM_LIMIT" }[m[1]];
    } else if (naTabela) {
      const p = linhaProgresso(l);
      if (p) log.eventos.push(p);
    }
  }
  if (!log.otimizou) log.status = "SEM_OTIMIZACAO";
  else if (!log.status) log.status = "INCOMPLETO";
  log.pontos = construirTrajetoria(log);
  log.resumo = resumirTrajetoria(log);
  return log;
}

// Converte os eventos em uma trajetória: UB = menor incumbente até o instante,
// LB = maior best bound até o instante; tempo nunca recua.
function construirTrajetoria(log) {
  const pontos = [];
  let ub = null, lb = null, t = 0, nos = null;
  for (const e of log.eventos) {
    t = Math.max(t, e.t);
    if (e.nos !== null) nos = e.nos;
    const novoUb = e.ub !== null && (ub === null || e.ub < ub - 1e-9) ? e.ub : ub;
    const novoLb = e.lb !== null && (lb === null || e.lb > lb + 1e-9) ? e.lb : lb;
    pontos.push({
      t, ub: novoUb, lb: novoLb, gap: gapDe(novoUb, novoLb), nos: e.nos, abertos: e.abertos,
      origem: e.origem, mudouUb: novoUb !== ub, mudouLb: novoLb !== lb,
    });
    ub = novoUb; lb = novoLb;
  }
  const f = log.final;
  if (log.otimizou && f.tempo !== undefined) {
    const ubF = f.temLinha ? (f.ub ?? ub) : ub;
    const lbF = f.temLinha && f.lb !== null ? f.lb : lb;
    pontos.push({
      t: Math.max(t, f.tempo), ub: ubF, lb: lbF, gap: f.gap ?? gapDe(ubF, lbF), nos: f.nos ?? nos, abertos: null,
      origem: "final", mudouUb: ubF !== ub, mudouLb: lbF !== lb,
    });
  }
  return pontos;
}

function resumirTrajetoria(log) {
  const pontos = log.pontos;
  const ultimo = pontos.length ? pontos[pontos.length - 1] : null;
  const primeiroUb = pontos.find(p => p.ub !== null) || null;
  const ubFinal = ultimo ? ultimo.ub : null;
  const lbFinal = ultimo ? ultimo.lb : null;
  const chegadaUbFinal = ubFinal === null ? null : pontos.find(p => p.ub === ubFinal);
  const nos = [...pontos].reverse().find(p => p.nos !== null && p.nos !== undefined);
  return {
    lbRaiz: log.raiz,
    ubPrimeiro: primeiroUb ? primeiroUb.ub : null,
    tPrimeiroUb: primeiroUb ? primeiroUb.t : null,
    ubFinal, lbFinal,
    gapFinal: ultimo ? (ultimo.gap ?? gapDe(ubFinal, lbFinal)) : null,
    tUbFinal: chegadaUbFinal ? chegadaUbFinal.t : null,
    tempo: log.final.tempo ?? (ultimo ? ultimo.t : null),
    nos: nos ? nos.nos : null,
    incumbentes: pontos.filter(p => p.mudouUb && p.ub !== null).length,
  };
}

/* ---------- Carregamento dos logs ---------- */

function definirLogs(arquivos, fonte) {
  const porPar = new Map();
  for (const { nome, texto } of arquivos) {
    const m = nome.match(PADRAO_NOME_LOG);
    if (!m) continue;
    const log = analisarLog(texto);
    log.metodo = m[1].toUpperCase();
    log.instancia = m[2];
    log.arquivo = nome;
    porPar.set(`${log.metodo}|${log.instancia}`, log);
  }
  estado.logs = [...porPar.values()];
  document.getElementById("fonte-logs").textContent = estado.logs.length
    ? `logs: ${estado.logs.length} ${estado.logs.length === 1 ? "arquivo" : "arquivos"} de ${fonte}`
    : `logs: nenhum encontrado em ${fonte}`;
  montarFiltros();
  renderizar();
}

function nomesDoIndice(html) {
  const doc = new DOMParser().parseFromString(html, "text/html");
  const nomes = [...doc.querySelectorAll("a[href]")]
    .map(a => decodeURIComponent(a.getAttribute("href").split(/[/\\]/).pop() || ""))
    .filter(nome => PADRAO_NOME_LOG.test(nome));
  return [...new Set(nomes)];
}

// Sem listagem do diretório: tenta os nomes registrados no CSV (arquivo_log) ou o padrão do notebook.
function nomesDoCSV() {
  const nomes = estado.linhas
    .filter(l => EXATOS.includes(l.metodo) && l.status !== "NOT_BUILT")
    .map(l => (l.arquivo_log ? String(l.arquivo_log).split(/[/\\]/).pop() : "") || `${l.metodo}_${l.instancia}.log`);
  return [...new Set(nomes)].filter(nome => PADRAO_NOME_LOG.test(nome));
}

async function carregarLogsPadrao() {
  let nomes = [];
  try {
    const resposta = await fetch(CAMINHO_LOGS, { cache: "no-store" });
    if (resposta.ok) nomes = nomesDoIndice(await resposta.text());
  } catch (erro) { /* sem servidor ou sem listagem: tenta os nomes do CSV */ }
  if (!nomes.length) nomes = nomesDoCSV();
  const lidos = await Promise.all(nomes.map(async nome => {
    try {
      const resposta = await fetch(CAMINHO_LOGS + encodeURIComponent(nome), { cache: "no-store" });
      return resposta.ok ? { nome, texto: await resposta.text() } : null;
    } catch (erro) {
      return null;
    }
  }));
  definirLogs(lidos.filter(Boolean), `${DIR_LOGS}/`);
}

async function carregarPastaLogs(arquivos) {
  const escolhidos = [...arquivos].filter(a => PADRAO_NOME_LOG.test(a.name));
  const lidos = await Promise.all(escolhidos.map(async a => ({ nome: a.name, texto: await a.text() })));
  const pasta = escolhidos.length && escolhidos[0].webkitRelativePath
    ? `${escolhidos[0].webkitRelativePath.split("/")[0]}/` : "pasta escolhida";
  definirLogs(lidos, pasta);
}

/* ---------- Utilidades dos logs ---------- */

// n e porte: do CSV, se houver; senão do nome (E-n51-k5 → 51 nós → n = 50 clientes).
function infoInstancia(nome) {
  const linha = estado.linhas.find(l => l.instancia === nome && l.n !== null);
  if (linha) return { n: linha.n, porte: linha.porte };
  const m = String(nome).match(/-n(\d+)-/);
  const n = m ? Number(m[1]) - 1 : null;
  const porte = n === null ? null : n <= LIMITES_PORTE.pequena ? "pequena" : n <= LIMITES_PORTE.media ? "media" : "grande";
  return { n, porte };
}

function logsFiltrados() {
  return estado.logs.filter(l => estado.metodosAtivos.has(l.metodo) && estado.portesAtivos.has(infoInstancia(l.instancia).porte));
}

function instanciasDosLogs(logs) {
  return [...new Set(logs.map(l => l.instancia))]
    .map(nome => [nome, infoInstancia(nome).n])
    .sort((a, b) => (a[1] ?? 0) - (b[1] ?? 0) || a[0].localeCompare(b[0]));
}

function rotuloStatusLog(status) {
  return ROTULO_STATUS_LOG[status] || status || "—";
}

const AVISO_SEM_LOGS = `Nenhum log carregado. Sirva o projeto com “python -m http.server” (pasta ${DIR_LOGS}/) ou use “Abrir pasta de logs”.`;

function renderizarLogs() {
  renderizarLogsLimitantes();
  montarSeletoresLog();
  renderizarLogsEvolucao();
  renderizarTabelaLogs();
}

/* ---------- Gráfico 1: UB e LB finais, agrupados por instância ---------- */

// Desenha, sobre cada barra flutuante, o traço do LB e o círculo do UB
// (a barra some quando UB = LB, mas as marcas continuam visíveis).
const pluginMarcasLimitantes = {
  id: "marcasLimitantes",
  afterDatasetsDraw(chart) {
    const { ctx, scales: { y }, chartArea } = chart;
    ctx.save();
    ctx.beginPath();
    ctx.rect(chartArea.left, chartArea.top - 6, chartArea.right - chartArea.left, chartArea.bottom - chartArea.top + 12);
    ctx.clip();
    if (chart.options.referencia100) {
      const py = y.getPixelForValue(100);
      ctx.strokeStyle = "#93a1b0";
      ctx.lineWidth = 1;
      ctx.setLineDash([5, 4]);
      ctx.beginPath(); ctx.moveTo(chartArea.left, py); ctx.lineTo(chartArea.right, py); ctx.stroke();
      ctx.setLineDash([]);
    }
    chart.data.datasets.forEach((ds, k) => {
      if (!ds.valoresUb || !chart.isDatasetVisible(k)) return;
      chart.getDatasetMeta(k).data.forEach((el, i) => {
        const lb = ds.valoresLb[i], ub = ds.valoresUb[i];
        const largura = Math.max(el.width || 0, 8);
        if (lb !== null) {
          const py = y.getPixelForValue(lb);
          ctx.strokeStyle = ds.borderColor;
          ctx.lineWidth = 3;
          ctx.beginPath(); ctx.moveTo(el.x - largura / 2, py); ctx.lineTo(el.x + largura / 2, py); ctx.stroke();
        }
        if (ub !== null) {
          const py = y.getPixelForValue(ub);
          ctx.fillStyle = ds.borderColor;
          ctx.strokeStyle = "#ffffff";
          ctx.lineWidth = 1.5;
          ctx.beginPath(); ctx.arc(el.x, py, 4.5, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
        }
      });
    });
    ctx.restore();
  },
};

function renderizarLogsLimitantes() {
  const logs = logsFiltrados();
  const relativa = document.getElementById("sel-escala-limitantes").value === "relativa";
  const instancias = instanciasDosLogs(logs).map(([nome]) => nome);
  const metodos = EXATOS.filter(m => estado.metodosAtivos.has(m) && logs.some(l => l.metodo === m));
  const indice = new Map(logs.map(l => [`${l.metodo}|${l.instancia}`, l]));

  // Referência da escala relativa: melhor UB da instância entre todos os logs
  // (ou o maior LB, se nenhuma formulação achou solução).
  const referencia = new Map();
  for (const nome of instancias) {
    const daInstancia = estado.logs.filter(l => l.instancia === nome);
    const ubs = daInstancia.map(l => l.resumo.ubFinal).filter(v => v !== null && v > 0);
    const lbs = daInstancia.map(l => l.resumo.lbFinal).filter(v => v !== null && v > 0);
    referencia.set(nome, ubs.length ? { valor: Math.min(...ubs), tipo: "ub" }
      : lbs.length ? { valor: Math.max(...lbs), tipo: "lb" } : null);
  }
  const transformar = (v, nome) => {
    if (v === null || v === undefined) return null;
    if (!relativa) return v > 0 ? v : null;
    const ref = referencia.get(nome);
    return ref ? 100 * v / ref.valor : null;
  };

  const datasets = metodos.map(m => {
    const execucoes = instancias.map(nome => indice.get(`${m}|${nome}`) || null);
    const valoresLb = execucoes.map((e, i) => e ? transformar(e.resumo.lbFinal, instancias[i]) : null);
    const valoresUb = execucoes.map((e, i) => e ? transformar(e.resumo.ubFinal, instancias[i]) : null);
    const cor = METODOS[m].cor;
    return {
      type: "bar",
      label: METODOS[m].nome,
      execucoes, valoresLb, valoresUb,
      data: execucoes.map((e, i) => {
        const lb = valoresLb[i], ub = valoresUb[i];
        if (lb === null && ub === null) return null;
        const a = lb ?? ub, b = ub ?? lb;
        return [Math.min(a, b), Math.max(a, b)];
      }),
      backgroundColor: cor + "2e",
      borderColor: cor,
      borderWidth: 1,
      borderSkipped: false,
      categoryPercentage: 0.84,
      barPercentage: 0.9,
    };
  });

  const largura = document.getElementById("largura-logs-limitantes");
  largura.style.minWidth = `${Math.max(0, instancias.length * (metodos.length * 18 + 34) + 90)}px`;

  const configuracao = opcoesBase("Upper bound e lower bound finais por instância e formulação");
  configuracao.referencia100 = relativa;
  configuracao.interaction = { mode: "index", intersect: false };
  configuracao.plugins.legend.labels = {
    generateLabels: grafico => grafico.data.datasets.map((ds, k) => ({
      text: ds.label, fillStyle: ds.borderColor, strokeStyle: ds.borderColor, lineWidth: 0,
      pointStyle: "rect", datasetIndex: k, hidden: !grafico.isDatasetVisible(k),
    })),
  };
  configuracao.plugins.tooltip = {
    filter: item => item.raw !== null && item.raw !== undefined,
    itemSort: (a, b) => a.datasetIndex - b.datasetIndex,
    callbacks: {
      title: itens => {
        if (!itens.length) return "";
        const nome = instancias[itens[0].dataIndex];
        const { n } = infoInstancia(nome);
        return `${nome} (n = ${fmt(n, 0)})`;
      },
      label: item => {
        const e = item.dataset.execucoes[item.dataIndex];
        const r = e.resumo;
        const partes = [`UB ${r.ubFinal === null ? "—" : fmt(r.ubFinal, 2)}`, `LB ${fmt(r.lbFinal, 2) || "—"}`];
        if (r.gapFinal !== null) partes.push(`gap ${fmtPct(r.gapFinal)}`);
        return `${e.metodo}: ${partes.join(" · ")} (${rotuloStatusLog(e.status)})`;
      },
      afterBody: itens => {
        if (!relativa || !itens.length) return "";
        const ref = referencia.get(instancias[itens[0].dataIndex]);
        if (!ref) return "";
        return ref.tipo === "ub" ? `100% = melhor upper bound (${fmt(ref.valor, 2)})`
          : `100% = maior lower bound (${fmt(ref.valor, 2)}); nenhuma formulação tem upper bound`;
      },
    },
  };
  configuracao.scales = {
    x: { grid: { display: false }, ticks: { autoSkip: false, maxRotation: 0 } },
    y: relativa
      ? eixoY("% do melhor upper bound da instância", { percentual: true, extra: { beginAtZero: false, grace: "5%" } })
      : eixoY("custo (escala log)", { log: true, extra: { afterDataLimits: s => { s.max *= 1.15; s.min /= 1.15; } } }),
  };
  if (!relativa) configuracao.scales.y.ticks.callback = v => rotuloLog(v, [1, 2, 5]);

  desenhar("g-logs-limitantes", {
    type: "bar",
    data: { labels: instancias, datasets },
    options: configuracao,
    plugins: [pluginMarcasLimitantes],
  }, !estado.logs.length ? AVISO_SEM_LOGS
    : datasets.some(ds => ds.data.some(Boolean)) ? null : "Nenhum log com upper ou lower bound nos filtros atuais.");
}

/* ---------- Gráfico 2: evolução de UB e LB ao longo de uma execução ---------- */

function montarSeletoresLog() {
  const selInstancia = document.getElementById("sel-log-instancia");
  const selMetodo = document.getElementById("sel-log-metodo");
  const logs = logsFiltrados().filter(l => l.pontos.length);
  const instancias = instanciasDosLogs(logs);

  const instanciaAtual = selInstancia.value;
  selInstancia.innerHTML = instancias
    .map(([nome, n]) => `<option value="${escapar(nome)}">${escapar(nome)} (n = ${fmt(n, 0)})</option>`).join("");
  if (instancias.some(([nome]) => nome === instanciaAtual)) selInstancia.value = instanciaAtual;

  const metodoAtual = selMetodo.value;
  const metodos = EXATOS.filter(m => logs.some(l => l.metodo === m && l.instancia === selInstancia.value));
  selMetodo.innerHTML = metodos.map(m => `<option value="${m}">${escapar(METODOS[m].nome)}</option>`).join("") +
    (metodos.length > 1 ? `<option value="todas">Todas (comparar)</option>` : "");
  if ([...selMetodo.options].some(o => o.value === metodoAtual)) selMetodo.value = metodoAtual;
}

function logsSelecionados() {
  const instancia = document.getElementById("sel-log-instancia").value;
  const metodo = document.getElementById("sel-log-metodo").value;
  return logsFiltrados()
    .filter(l => l.instancia === instancia && l.pontos.length && (metodo === "todas" || l.metodo === metodo))
    .sort((a, b) => a.metodo.localeCompare(b.metodo));
}

function renderizarLogsEvolucao() {
  const selecionados = logsSelecionados();
  const tempoLog = document.getElementById("sel-log-tempo").value === "log";
  const piso = 0.1;
  const umaExecucao = selecionados.length === 1;
  const datasets = [];

  for (const log of selecionados) {
    const cor = METODOS[log.metodo].cor;
    const x = p => tempoLog ? Math.max(p.t, piso) : p.t;
    const prefixo = umaExecucao ? "" : `${log.metodo} · `;
    datasets.push({
      label: `${prefixo}upper bound (incumbente)`,
      log, tipo: "ub",
      data: log.pontos.map(p => ({ x: x(p), y: p.ub, p })),
      borderColor: cor,
      backgroundColor: cor + "1f",
      borderWidth: 2,
      stepped: "before",
      spanGaps: false,
      fill: umaExecucao ? "+1" : false,
      pointRadius: log.pontos.map(p => p.mudouUb && p.ub !== null ? 3.5 : 0),
      pointHoverRadius: 5,
      pointHitRadius: 6,
      pointBackgroundColor: cor,
      pointBorderColor: "#ffffff",
      pointBorderWidth: 1,
      pointStyle: "circle",
    });
    datasets.push({
      label: `${prefixo}lower bound (best bound)`,
      log, tipo: "lb",
      data: log.pontos.map(p => ({ x: x(p), y: p.lb, p })),
      borderColor: cor,
      backgroundColor: cor,
      borderWidth: 2,
      borderDash: [6, 4],
      stepped: "before",
      spanGaps: false,
      fill: false,
      pointRadius: 0,
      pointHoverRadius: 4,
      pointHitRadius: 6,
      pointStyle: "line",
    });
  }

  const info = document.getElementById("info-log");
  if (umaExecucao) {
    const l = selecionados[0], r = l.resumo;
    const partes = [
      rotuloStatusLog(l.status),
      `tempo ${fmtTempo(r.tempo) || "—"}`,
      r.nos === 1 ? "1 nó" : `${fmt(r.nos, 0) || "0"} nós`,
      `UB final ${r.ubFinal === null ? "—" : fmt(r.ubFinal, 2)}`,
      `LB final ${fmt(r.lbFinal, 2) || "—"}`,
    ];
    if (r.gapFinal !== null) partes.push(`gap ${fmtPct(r.gapFinal)}`);
    if (l.limiteTempo !== null) partes.push(`TimeLimit ${fmtTempo(l.limiteTempo)}`);
    info.textContent = partes.join(" · ");
  } else {
    info.textContent = selecionados.length ? "Linha contínua: upper bound. Tracejada: lower bound. Mesma cor: mesma formulação." : "";
  }

  const configuracao = opcoesBase(selecionados.length
    ? `${selecionados[0].instancia}: ${umaExecucao ? METODOS[selecionados[0].metodo].nome : "todas as formulações"}`
    : "");
  configuracao.animation = false;
  configuracao.interaction = { mode: "nearest", axis: "x", intersect: false };
  configuracao.plugins.legend.labels = { usePointStyle: false, boxWidth: 28, boxHeight: 0 };
  configuracao.plugins.tooltip = {
    filter: item => item.raw && item.raw.y !== null,
    callbacks: {
      title: itens => itens.length ? `t = ${fmtTempo(itens[0].raw.p.t)}` : "",
      label: item => {
        const p = item.raw.p;
        const nome = item.dataset.tipo === "ub" ? "UB" : "LB";
        const metodo = umaExecucao ? "" : `${item.dataset.log.metodo} `;
        return `${metodo}${nome}: ${fmt(item.raw.y, 2)}`;
      },
      afterBody: itens => {
        if (!itens.length) return "";
        const p = itens[0].raw.p;
        const partes = [];
        if (umaExecucao && p.gap !== null) partes.push(`gap ${fmtPct(p.gap)}`);
        if (p.nos !== null && p.nos !== undefined) partes.push(`${fmt(p.nos, 0)} nós explorados`);
        partes.push(ROTULO_ORIGEM[p.origem] || p.origem);
        return partes.join(" · ");
      },
    },
  };
  configuracao.plugins.zoom = {
    zoom: {
      drag: { enabled: true, backgroundColor: "rgba(15,110,116,0.10)", borderColor: "#0f6e74", borderWidth: 1 },
      mode: "xy",
    },
  };
  configuracao.scales = {
    x: tempoLog
      ? { ...eixoN(), title: { display: true, text: "tempo desde o início do optimize() (s, escala log)" } }
      : {
        type: "linear", min: 0, title: { display: true, text: "tempo desde o início do optimize() (s)" }, grid: { color: "#e6eaee" },
        ticks: { includeBounds: false, callback: v => fmt(v, 1) },
      },
    y: eixoY("custo", { extra: { grace: "2%" } }),
  };
  configuracao.scales.y.ticks.includeBounds = false;
  configuracao.scales.y.ticks.callback = v => fmt(v, 1);
  if (tempoLog) configuracao.scales.x.ticks = { autoSkip: false, includeBounds: false, callback: v => rotuloLog(v, [1, 2, 5]) };

  const semPontos = estado.logs.length ? "Nenhuma execução com linhas de progresso nos filtros atuais." : AVISO_SEM_LOGS;
  desenhar("g-logs-evolucao", { type: "line", data: { datasets }, options: configuracao },
    datasets.length ? null : semPontos);
  const canvas = document.getElementById("g-logs-evolucao");
  canvas.ondblclick = () => { const g = estado.graficos["g-logs-evolucao"]; if (g && g.resetZoom) g.resetZoom(); };

  renderizarTabelaTrajetoria(selecionados);
}

function renderizarTabelaTrajetoria(selecionados) {
  const varias = selecionados.length > 1;
  const linhas = [];
  for (const log of selecionados) {
    log.pontos.forEach((p, i) => {
      if (i === 0 || p.mudouUb || p.mudouLb || p.origem === "raiz" || p.origem === "final") {
        linhas.push({ ...p, metodo: log.metodo });
      }
    });
  }
  linhas.sort((a, b) => a.t - b.t || a.metodo.localeCompare(b.metodo));
  const colunas = [
    ...(varias ? [["metodo", "formulação", "texto"]] : []),
    ["t", "tempo"], ["nos", "nós explorados"], ["abertos", "nós abertos"],
    ["ub", "upper bound"], ["lb", "lower bound"], ["gap", "gap"], ["origem", "origem", "texto"],
  ];
  const formatar = (chave, r) => {
    const v = r[chave];
    switch (chave) {
      case "metodo": return formatarCelula("metodo", r);
      case "t": return fmtTempo(v);
      case "nos": case "abertos": return v === null || v === undefined ? `<span class="vazio">—</span>` : fmt(v, 0);
      case "ub": case "lb": {
        if (v === null) return `<span class="vazio">—</span>`;
        const mudou = chave === "ub" ? r.mudouUb : r.mudouLb;
        return mudou ? `<span class="mudou">${fmt(v, 2)}</span>` : fmt(v, 2);
      }
      case "gap": return v === null ? `<span class="vazio">—</span>` : fmtPct(v);
      case "origem": return escapar(ROTULO_ORIGEM[v] || v);
      default: return escapar(v ?? "");
    }
  };
  montarTabela(document.getElementById("tabela-trajetoria"), colunas, linhas, {
    formatar, textoVazio: estado.logs.length ? "Nenhuma execução selecionada." : AVISO_SEM_LOGS,
  });
}

/* ---------- Tabela-resumo dos logs ---------- */

function renderizarTabelaLogs() {
  const registros = logsFiltrados().map(l => ({
    instancia: l.instancia, n: infoInstancia(l.instancia).n, metodo: l.metodo, status: l.status,
    ...l.resumo,
  }));
  const colunas = [
    ["instancia", "instância", "texto"], ["n", "n"], ["metodo", "formulação", "texto"], ["status", "status", "texto"],
    ["lbRaiz", "LB da raiz"], ["ubPrimeiro", "1º UB"], ["tPrimeiroUb", "tempo até 1º UB"],
    ["ubFinal", "UB final"], ["lbFinal", "LB final"], ["gapFinal", "gap final"],
    ["tUbFinal", "tempo até UB final"], ["tempo", "tempo total"], ["nos", "nós explorados"], ["incumbentes", "incumbentes"],
  ];
  const formatar = (chave, r) => {
    const v = r[chave];
    if (chave === "metodo") return formatarCelula("metodo", r);
    if (chave === "status") return `<span class="status-${escapar(v)}">${escapar(rotuloStatusLog(v))}</span>`;
    if (v === null || v === undefined) return `<span class="vazio">—</span>`;
    switch (chave) {
      case "instancia": return escapar(v);
      case "n": case "nos": case "incumbentes": return fmt(v, 0);
      case "gapFinal": return fmtPct(v);
      case "tPrimeiroUb": case "tUbFinal": case "tempo": return fmtTempo(v);
      default: return fmt(v, 2);
    }
  };
  montarTabela(document.getElementById("tabela-logs"), colunas, ordenarRegistros(registros, estado.ordenacaoLogs), {
    ordenacao: estado.ordenacaoLogs,
    aoOrdenar: renderizarTabelaLogs,
    formatar,
    textoVazio: estado.logs.length ? "Nenhum log nos filtros atuais." : AVISO_SEM_LOGS,
  });
}

/* ---------------------------------------------------------------------------
   Navegação lateral: destaca a seção visível
   --------------------------------------------------------------------------- */

function observarSecoes() {
  const ligacoes = [...document.querySelectorAll(".indice a")];
  const observador = new IntersectionObserver(entradas => {
    for (const e of entradas) {
      if (e.isIntersecting) {
        ligacoes.forEach(a => a.classList.toggle("ativo", a.getAttribute("href") === `#${e.target.id}`));
      }
    }
  }, { rootMargin: "-20% 0px -70% 0px" });
  document.querySelectorAll(".secao").forEach(s => observador.observe(s));
}

/* ---------------------------------------------------------------------------
   Inicialização
   --------------------------------------------------------------------------- */

document.getElementById("arquivo-csv").addEventListener("change", e => {
  if (e.target.files && e.target.files[0]) carregarArquivoLocal(e.target.files[0]);
});
document.getElementById("pasta-logs").addEventListener("change", e => {
  if (e.target.files && e.target.files.length) carregarPastaLogs(e.target.files);
});
document.getElementById("sel-instancia").addEventListener("change", () => renderizarInstancia());
document.getElementById("sel-metrica").addEventListener("change", () => renderizarComparacao(filtradas()));
document.getElementById("sel-escala-limitantes").addEventListener("change", () => renderizarLogsLimitantes());
document.getElementById("sel-log-instancia").addEventListener("change", () => { montarSeletoresLog(); renderizarLogsEvolucao(); });
document.getElementById("sel-log-metodo").addEventListener("change", () => renderizarLogsEvolucao());
document.getElementById("sel-log-tempo").addEventListener("change", () => renderizarLogsEvolucao());
document.getElementById("btn-restaurar-zoom").addEventListener("click", () => {
  const g = estado.graficos["g-logs-evolucao"];
  if (g && g.resetZoom) g.resetZoom();
});
observarSecoes();
// O CSV primeiro: sem listagem do diretório de logs, os nomes vêm da coluna arquivo_log.
carregarPadrao().then(carregarLogsPadrao);
