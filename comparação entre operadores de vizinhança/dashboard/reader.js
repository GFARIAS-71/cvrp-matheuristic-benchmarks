/* CVRP Atlas — leitura direta dos resultados por HTTP estático.
 * Iniciar na RAIZ do projeto: python -m http.server 8000
 * Abrir: http://localhost:8000/dashboard/
 * Sem API Python, data.js, CDN ou geração de snapshots.
 */
(() => {
  'use strict';

  const BASE = new URL('../resultados_f3_reinicio/real/', document.baseURI);
  const ALLOWED = new Set(['results.csv', 'progress.csv', 'iterations.csv', 'checkpoint.json']);
  const number = v => typeof v === 'number' && Number.isFinite(v) && !Number.isNaN(v) ? v : null;

  function convert(value) {
    if (value === null || value === undefined) return null;
    if (typeof value !== 'string') return value;
    const trimmed = value.trim();
    if (!trimmed || /^(nan|none|null|inf|infinity|-inf|-infinity)$/i.test(trimmed)) return null;
    if (/^true$/i.test(trimmed)) return true;
    if (/^false$/i.test(trimmed)) return false;
    if (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(trimmed)) {
      const n = Number(trimmed);
      if (Number.isFinite(n)) return n;
    }
    return value;
  }

  // Leitor RFC 4180: valores entre aspas podem conter vírgulas, quebras de
  // linha e aspas duplicadas (inclusive best_routes_json / message).
  function parseCSV(input) {
    const text = input.replace(/^\uFEFF/, '');
    const records = [];
    let row = [], field = '', quoted = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (ch === '"') {
        if (quoted && text[i + 1] === '"') { field += '"'; i++; }
        else quoted = !quoted;
      } else if (ch === ',' && !quoted) {
        row.push(field); field = '';
      } else if ((ch === '\r' || ch === '\n') && !quoted) {
        if (ch === '\r' && text[i + 1] === '\n') i++;
        row.push(field); field = '';
        if (row.length > 1 || row[0] !== '') records.push(row);
        row = [];
      } else {
        field += ch;
      }
    }
    if (quoted) throw new Error('CSV interrompido durante campo entre aspas');
    if (row.length || field.length) {
      row.push(field);
      if (row.length > 1 || row[0] !== '') records.push(row);
    }
    if (!records.length) return [];
    const columns = records[0].map((s, i) => i === 0 ? s.replace(/^\uFEFF/, '') : s);
    return records.slice(1).filter(row => row.length === columns.length).map(row => {
      const obj = {};
      for (let i = 0; i < columns.length; i++) obj[columns[i]] = convert(row[i]);
      return obj;
    });
  }

  async function fetchText(url, required = false) {
    const response = await fetch(url, {cache: 'no-store'});
    if (response.status === 404 && !required) return null;
    if (!response.ok) throw new Error(`HTTP ${response.status}: ${url.pathname}`);
    return response.text();
  }

  // Python http.server emite uma página HTML com links href terminados
  // em '/' para subdiretórios. Filtramos caminhos para não sair de /real/.
  async function listRunFolders() {
    const html = await fetchText(BASE, true);
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const dirs = [];
    const seen = new Set();
    for (const a of doc.querySelectorAll('a[href]')) {
      const href = a.getAttribute('href');
      if (!href || !href.endsWith('/') || href.startsWith('/') || href.startsWith('?') || href.startsWith('#')) continue;
      const uri = new URL(href, BASE);
      if (uri.origin !== BASE.origin || !uri.pathname.startsWith(BASE.pathname) || uri.search || uri.hash) continue;
      const rest = uri.pathname.slice(BASE.pathname.length);
      // Exatamente um diretório direto; impede traversal ou subpastas.
      if (!rest.endsWith('/') || rest.slice(0, -1).includes('/')) continue;
      const name = decodeURIComponent(rest.slice(0, -1));
      if (!name || name === '.' || name === '..' || name.includes('\\') || seen.has(name)) continue;
      seen.add(name);
      dirs.push({name, uri});
    }
    dirs.sort((a, b) => a.name.localeCompare(b.name));
    return dirs;
  }

  async function readRun(folder) {
    const files = {};
    const names = ['results.csv', 'progress.csv', 'iterations.csv'];
    const pending = names.map(async filename => {
      if (!ALLOWED.has(filename)) return;
      try {
        const raw = await fetchText(new URL(filename, folder.uri));
        if (raw !== null) files[filename] = parseCSV(raw);
      } catch (error) {
        console.warn(`Não foi possível ler ${folder.name}/${filename}:`, error);
      }
    });
    await Promise.all(pending);
    if (!files['results.csv']?.length) {
      try {
        const raw = await fetchText(new URL('checkpoint.json', folder.uri));
        if (raw !== null) {
          const cp = JSON.parse(raw.replace(/^\uFEFF/, ''));
          const best = cp.best && typeof cp.best === 'object' ? cp.best : {};
          const bks = number(cp.bks), cost = number(best.custo);
          files['results.csv'] = [{
            run_id: cp.run_id ?? folder.name,
            instance_id: cp.instance,
            method: cp.method,
            seed: cp.seed,
            status: cp.status || 'RUNNING',
            failure_reason: cp.failure_reason,
            bks_original: bks,
            best_cost: cost,
            gap_bks_pct: cost !== null && bks !== null && bks > 0 ? 100 * (cost - bks) / bks : null,
            atingiu_bks: cost !== null && bks !== null && cost <= bks,
            superou_bks: cost !== null && bks !== null && cost < bks,
            elapsed_global_s: cp.elapsed_global_s,
            elapsed_fj_s: cp.elapsed_fj_s,
            elapsed_model_build_s: cp.elapsed_model_build_s,
            elapsed_solver_s: cp.elapsed_solver_s,
            elapsed_persistence_s: cp.elapsed_persistence_s,
            num_iterations: cp.iteration,
            num_subproblems: cp.num_subproblems,
            global_bound: cp.global_bound,
            global_mip_gap: cp.global_mip_gap,
            tempo_melhor_s: cp.best_time_s,
            tempo_primeiro_bks_s: cp.first_bks_s,
            tempo_primeira_superacao_s: cp.first_beat_s,
          }];
        }
      } catch (error) {
        console.warn(`Não foi possível ler ${folder.name}/checkpoint.json:`, error);
      }
    }
    return files['results.csv']?.length ? normaliseRun(folder.name, files) : null;
  }

  function normaliseRun(folderName, files) {
    const result = files['results.csv'].at(-1);
    const progress = files['progress.csv'] || [];
    const iterations = files['iterations.csv'] || [];
    const points = [];
    let last = null;
    for (const e of [...progress].sort((a, b) => (number(a.elapsed_active_s) ?? 0) - (number(b.elapsed_active_s) ?? 0))) {
      const cost = number(e.best_cost), t = number(e.elapsed_active_s);
      if (t === null || cost === null) continue;
      if (last === null || cost < last - 1e-8) {
        last = cost;
        points.push([Math.round(t * 1000) / 1000, cost, e.event_type || 'PROGRESS']);
      }
    }
    const events = {};
    for (const e of progress) {
      const typ = String(e.event_type || '');
      events[typ] = (events[typ] || 0) + 1;
    }
    const detail = iterations.map(e => ({
      iteration: number(e.iteration),
      t: number(e.elapsed_end_s),
      k0: number(e.kappa_before),
      k1: number(e.kappa_after),
      free: number(e.free_customer_count),
      routes: number(e.selected_route_count),
      edges: number(e.physical_edges),
      gap: number(e.subproblem_mip_gap),
      opt: number(e.optimize_s),
      build: number(e.model_build_s),
      search: number(e.local_search_s),
      pool: number(e.pool_distinct_count),
      better: e.improved === true,
      best: number(e.best_after),
    }));
    return {
      id: String(result.run_id || folderName),
      instance: result.instance_id,
      method: result.method,
      seed: result.seed,
      status: result.status,
      failureReason: result.failure_reason,
      n: result.n,
      K: result.K,
      capacity: result.Q,
      bks: number(result.bks_original),
      bksSource: result.bks_source,
      proofStatus: result.proof_status,
      cost: number(result.best_cost),
      classificacao: result.classificacao_bks,
      gap: number(result.gap_bks_pct),
      hitBks: result.atingiu_bks === true,
      beatBks: result.superou_bks === true,
      firstBks: number(result.tempo_primeiro_bks_s),
      firstBeat: number(result.tempo_primeira_superacao_s),
      timeBest: number(result.tempo_melhor_s),
      elapsed: number(result.elapsed_global_s),
      fj: number(result.elapsed_fj_s),
      build: number(result.elapsed_model_build_s),
      solver: number(result.elapsed_solver_s),
      persist: number(result.elapsed_persistence_s),
      iterations: result.num_iterations,
      subproblems: result.num_subproblems,
      solverStatus: result.solver_status,
      globalBound: number(result.global_bound),
      globalMipGap: number(result.global_mip_gap),
      restarts: result.restart_count,
      resumed: result.resumed,
      gurobi: result.gurobi_version,
      python: result.python_version,
      windows: result.windows_version,
      cpu: result.cpu_model,
      ram: number(result.ram_gib),
      events,
      progress: points,
      detail,
    };
  }

  async function mapLimit(items, workers, fn) {
    const output = new Array(items.length);
    let next = 0;
    await Promise.all(Array.from({length: Math.min(workers, items.length)}, async () => {
      while (next < items.length) {
        const i = next++;
        output[i] = await fn(items[i]);
      }
    }));
    return output;
  }

  async function load() {
    if (location.protocol === 'file:') {
      throw new Error('Abra o painel em http://localhost:8000/dashboard/; file:// não permite leitura automática dos arquivos.');
    }
    const folders = await listRunFolders();
    const raw = await mapLimit(folders, 6, readRun);
    const runs = raw.filter(Boolean);
    const order = {FULL: 0, CLQ: 1, CAD: 2, ROT: 3};
    runs.sort((a, b) => String(a.instance).localeCompare(String(b.instance), 'pt-BR', {numeric: true}) ||
      ((order[a.method] ?? 99) - (order[b.method] ?? 99)) || a.id.localeCompare(b.id));
    return {
      source: 'resultados_f3_reinicio/real',
      builtAt: new Date().toISOString(),
      description: 'Leitura direta por HTTP estático dos CSVs e checkpoints existentes na pasta do projeto.',
      runs,
      counts: {
        runs: runs.length,
        events: runs.reduce((acc, r) => acc + Object.values(r.events).reduce((a, b) => a + b, 0), 0),
        iterations: runs.reduce((acc, r) => acc + r.detail.length, 0),
      },
    };
  }

  window.DashboardReader = Object.freeze({load, parseCSV, normaliseRun});
})();
