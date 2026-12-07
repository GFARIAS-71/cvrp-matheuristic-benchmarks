"""Inicialização Fisher–Jaikumar *multi-start* com atribuição generalizada (GAP).

Fluxo (todo ele limitado a ``fj_budget_s`` = 180 s dentro do orçamento global):

1. gerar até ``max_starts`` (8) configurações reprodutíveis de sementes de rota:
   com coordenadas, varredura angular com deslocamentos diferentes combinada com
   escolha da semente por distância ao depósito ou por diversidade espacial;
   sem coordenadas, amostragem *farthest-point* a partir de pontos diferentes;
2. para cada configuração, montar e resolver o GAP capacitado
   (``Σ_k y_ik = 1``; ``Σ_i q_i y_ik ≤ Q − q_{s_k}``) com custo
   ``a_ik = c_0i + c_{i,s_k} − c_{0,s_k}`` e no máximo 10 s de otimização;
3. construir cada rota por inserção de menor custo incremental e aplicar
   2-opt/Or-opt;
4. escolher a melhor solução factível e refiná-la com a busca local completa.

Uma atribuição inviável nunca é usada: tenta-se a próxima configuração e, se
nenhuma produzir solução, um reparo capacitado validado (gulosos por
regret e *first-fit decreasing*).

O procedimento é determinístico para (instância, semente experimental) e não
depende do método; a solução inicial dos três métodos é, portanto, gerada pelo
mesmo procedimento. Como o GAP tem limite de tempo, o registro do hash da
solução inicial (``initial_solution_hash``) permite auditar a igualdade.
"""

from __future__ import annotations

import hashlib
import math
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from decode_validate import Solution, make_solution, validate_routes


class FJFailure(RuntimeError):
    pass


def fj_rng(inst, seed: int) -> np.random.Generator:
    h = hashlib.sha256(f"FJ|{inst.vrp_sha256}|{seed}".encode()).digest()
    return np.random.default_rng(int.from_bytes(h[:8], "little"))


# ---------------------------------------------------------------------------
# configurações de sementes
# ---------------------------------------------------------------------------

def _sweep_groups(inst, offset: float) -> List[List[int]]:
    x0, y0 = inst.coords[0]
    ang = {}
    for i in inst.customers:
        x, y = inst.coords[i]
        ang[i] = (math.atan2(y - y0, x - x0) - offset) % (2 * math.pi)
    order = sorted(inst.customers, key=lambda i: (ang[i], i))
    K = inst.K
    target = inst.total_demand / K
    groups: List[List[int]] = [[] for _ in range(K)]
    acc = 0.0
    for i in order:
        g = min(K - 1, int((acc + inst.demands[i] / 2.0) / target)) if target > 0 else 0
        groups[g].append(i)
        acc += inst.demands[i]
    for k in range(K):  # garante grupos não vazios
        if not groups[k]:
            donor = max(range(K), key=lambda j: len(groups[j]))
            groups[k].append(groups[donor].pop())
    return groups


def _farthest_point(inst, start: int, K: int, pool: Sequence[int]) -> List[int]:
    c = inst.cost
    seeds = [start]
    while len(seeds) < K:
        best, best_d = None, -1.0
        for i in pool:
            if i in seeds:
                continue
            d = min(c[i][s] for s in seeds)
            if d > best_d + 1e-12 or (abs(d - best_d) <= 1e-12 and (best is None or i < best)):
                best, best_d = i, d
        seeds.append(best)
    return seeds


def seed_configurations(inst, rng: np.random.Generator, max_starts: int = 8) -> List[Dict]:
    """Gera até ``max_starts`` conjuntos distintos e reprodutíveis de ``K`` sementes."""
    K, c = inst.K, inst.cost
    configs: List[Dict] = []
    seen = set()

    def add(seeds: List[int], label: str):
        key = tuple(sorted(seeds))
        if len(set(seeds)) == K and key not in seen:
            seen.add(key)
            configs.append({"label": label, "seeds": list(seeds)})

    if inst.coords is not None:
        base = float(rng.uniform(0.0, 2 * math.pi / K))
        half = max(1, max_starts // 2)
        for m in range(max_starts * 2):
            if len(configs) >= max_starts:
                break
            offset = base + (m % half) * (2 * math.pi / K) / half + (m // (2 * half)) * 0.37
            groups = _sweep_groups(inst, offset)
            if (m // half) % 2 == 0:
                seeds = [max(g, key=lambda i: (c[0][i], -i)) for g in groups]
                add(seeds, f"sweep_far(offset={offset:.4f})")
            else:
                seeds: List[int] = []
                for g in groups:
                    if not seeds:
                        s = max(g, key=lambda i: (c[0][i], -i))
                    else:
                        s = max(g, key=lambda i: (min(c[i][t] for t in seeds), -i))
                    seeds.append(s)
                add(seeds, f"sweep_diverse(offset={offset:.4f})")
    starts = [max(inst.customers, key=lambda i: (c[0][i], -i))]
    perm = [int(v) for v in rng.permutation(np.arange(1, inst.n + 1))]
    starts += perm
    for s in starts:
        if len(configs) >= max_starts:
            break
        add(_farthest_point(inst, s, K, list(inst.customers)), f"farthest_point(start={s})")
    return configs


# ---------------------------------------------------------------------------
# GAP e construção das rotas
# ---------------------------------------------------------------------------

def build_gap(inst, seeds: List[int], env=None):
    import gurobipy as gp
    from gurobipy import GRB
    c, q, Q = inst.cost, inst.demands, float(inst.Q)
    others = [i for i in inst.customers if i not in set(seeds)]
    m = gp.Model("GAP", env=env) if env is not None else gp.Model("GAP")
    y = {}
    for i in others:
        for k, s in enumerate(seeds):
            y[i, k] = m.addVar(vtype=GRB.BINARY, obj=c[0][i] + c[i][s] - c[0][s])
    for i in others:
        m.addLConstr(gp.quicksum(y[i, k] for k in range(len(seeds))), GRB.EQUAL, 1.0)
    for k, s in enumerate(seeds):
        m.addLConstr(gp.quicksum(q[i] * y[i, k] for i in others), GRB.LESS_EQUAL, Q - q[s])
    m.update()
    return m, y, others


def cheapest_insertion(inst, cluster: Sequence[int], seed: int) -> List[int]:
    c = inst.cost
    route = [seed]
    remaining = sorted(set(cluster) - {seed})
    while remaining:
        best = None
        for u in remaining:
            prev = 0
            for k in range(len(route) + 1):
                v = route[k] if k < len(route) else 0
                d = c[prev][u] + c[u][v] - c[prev][v]
                if best is None or d < best[0] - 1e-12:
                    best = (d, u, k)
                prev = v
        _, u, k = best
        route.insert(k, u)
        remaining.remove(u)
    return route


def clusters_to_solution(inst, clusters: List[List[int]], seeds: List[int], ls) -> Optional[Solution]:
    routes = []
    for cl, s in zip(clusters, seeds):
        r = cheapest_insertion(inst, cl, s)
        r = ls.improve_route(r)
        routes.append(r)
    rep = validate_routes(inst, routes)
    if not rep.ok:
        return None
    return make_solution(inst, routes)


def capacitated_repair(inst, seeds: List[int]) -> Optional[List[List[int]]]:
    """Reparo guloso validado: regret sobre ``a_ik``; depois *first-fit decreasing*."""
    c, q, Q, K = inst.cost, inst.demands, float(inst.Q), inst.K
    others = [i for i in inst.customers if i not in set(seeds)]
    clusters = [[s] for s in seeds]
    loads = [q[s] for s in seeds]
    unassigned = set(others)
    ok = True
    while unassigned:
        best = None
        for i in sorted(unassigned):
            opts = sorted((c[0][i] + c[i][s] - c[0][s], k) for k, s in enumerate(seeds)
                          if loads[k] + q[i] <= Q + 1e-9)
            if not opts:
                ok = False
                break
            regret = (opts[1][0] - opts[0][0]) if len(opts) > 1 else float("inf")
            key = (-regret, -q[i], i)
            if best is None or key < best[0]:
                best = (key, i, opts[0][1])
        if not ok:
            break
        _, i, k = best
        clusters[k].append(i)
        loads[k] += q[i]
        unassigned.discard(i)
    if ok:
        return clusters
    # first-fit decreasing com K caixas (sem geografia)
    bins: List[List[int]] = [[] for _ in range(K)]
    bl = [0.0] * K
    for i in sorted(inst.customers, key=lambda i: (-q[i], i)):
        for k in range(K):
            if bl[k] + q[i] <= Q + 1e-9:
                bins[k].append(i)
                bl[k] += q[i]
                break
        else:
            return None
    if any(not b for b in bins):
        return None
    return bins


# ---------------------------------------------------------------------------
# procedimento principal (retomável por tentativa)
# ---------------------------------------------------------------------------

def run_fisher_jaikumar(
    inst, seed: int, env, ls, *,
    fj_elapsed: Callable[[], float],
    global_remaining: Callable[[], float],
    fj_budget_s: float = 180.0,
    gap_budget_s: float = 10.0,
    max_starts: int = 8,
    gurobi_params: Optional[Dict] = None,
    state: Optional[Dict] = None,
    persist: Optional[Callable[[Dict], None]] = None,
    on_gap_heartbeat: Optional[Callable[[float], None]] = None,
    heartbeat_interval: float = 30.0,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[Solution, Dict]:
    """Executa (ou retoma) a inicialização e devolve ``(solução refinada, estado)``.

    ``state`` guarda ``next_attempt``, ``gap_opt_consumed_s`` da tentativa
    corrente, a melhor solução construída e o registro das tentativas; é
    persistido via ``persist`` após cada tentativa e durante os batimentos.
    """
    from solver import apply_params, optimize

    rng = fj_rng(inst, seed)
    configs = seed_configurations(inst, rng, max_starts)
    st = state or {}
    st.setdefault("next_attempt", 0)
    st.setdefault("gap_opt_consumed_s", 0.0)
    st.setdefault("best", None)
    st.setdefault("attempts", [])
    st.setdefault("gap_opt_total_s", 0.0)
    st.setdefault("gap_build_total_s", 0.0)
    st["n_configs"] = len(configs)
    if st.get("done"):
        return Solution.from_json(st["refined"]), st

    def fj_left() -> float:
        return min(fj_budget_s - fj_elapsed(), global_remaining())

    def save():
        if persist is not None:
            persist(st)

    while st["next_attempt"] < len(configs) and fj_left() > 0:
        a = st["next_attempt"]
        cfg = configs[a]
        t_b = time.perf_counter()
        model, y, others = build_gap(inst, cfg["seeds"], env)
        apply_params(model, gurobi_params or {})
        st["gap_build_total_s"] += time.perf_counter() - t_b
        limit = min(gap_budget_s - st["gap_opt_consumed_s"], fj_left())
        record = {"attempt": a, "label": cfg["label"], "seeds": cfg["seeds"]}
        if limit <= 0:
            record["status"] = "SKIPPED_BUDGET"
        else:
            base_consumed = st["gap_opt_consumed_s"]

            def hb(dt, _base=base_consumed):
                st["gap_opt_consumed_s"] = _base + dt
                st["in_optimize"] = True
                if on_gap_heartbeat is not None:
                    on_gap_heartbeat(dt)

            res = optimize(model, limit, heartbeat=hb, heartbeat_interval=heartbeat_interval)
            st["in_optimize"] = False
            st["gap_opt_consumed_s"] = base_consumed + res.wall_s
            st["gap_opt_total_s"] += res.wall_s
            if res.callback_error is not None:
                model.dispose()
                raise res.callback_error
            if res.interrupted_by_user:
                model.dispose()
                raise KeyboardInterrupt
            record.update({"status": res.status, "gap_opt_s": st["gap_opt_consumed_s"]})
            if res.sol_count > 0:
                clusters = [[s] for s in cfg["seeds"]]
                for i in others:
                    k = max(range(len(cfg["seeds"])), key=lambda k: y[i, k].X)
                    clusters[k].append(i)
                loads = [sum(inst.demands[v] for v in cl) for cl in clusters]
                if all(l <= inst.Q + 1e-6 for l in loads):
                    sol = clusters_to_solution(inst, clusters, cfg["seeds"], ls)
                    if sol is not None:
                        record["cost"] = sol.cost
                        if st["best"] is None or sol.cost < st["best"]["cost"] - 1e-9:
                            st["best"] = sol.to_json()
                else:
                    record["status"] += "_CAPACITY_VIOLATED"
        model.dispose()
        st["attempts"].append(record)
        if log:
            log(f"FJ tentativa {a}: {record.get('status')} custo={record.get('cost')}")
        st["next_attempt"] = a + 1
        st["gap_opt_consumed_s"] = 0.0
        save()

    if st["best"] is None:
        for cfg in configs:
            clusters = capacitated_repair(inst, cfg["seeds"])
            if clusters is None:
                continue
            seeds = [cl[0] for cl in clusters]
            sol = clusters_to_solution(inst, clusters, seeds, ls)
            if sol is not None:
                st["best"] = sol.to_json()
                st["attempts"].append({"attempt": "repair", "label": cfg["label"], "cost": sol.cost})
                break
    if st["best"] is None:
        save()
        raise FJFailure("Fisher–Jaikumar não produziu solução factível (GAPs e reparo falharam)")

    constructed = Solution.from_json(st["best"])
    deadline = time.perf_counter() + max(0.0, fj_left())
    refined_routes = ls.run(constructed.routes, deadline=deadline)
    refined = make_solution(inst, refined_routes)
    if refined.cost > constructed.cost + 1e-9:  # salvaguarda; a busca local não piora
        refined = constructed
    st["constructed_cost"] = constructed.cost
    st["refined"] = refined.to_json()
    st["done"] = True
    save()
    return refined, st
