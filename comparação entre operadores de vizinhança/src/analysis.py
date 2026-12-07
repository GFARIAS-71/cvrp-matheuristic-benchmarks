"""Consolidação e análise dos resultados (``results/<run_id>/*.csv``).

Uso::

    python src/analysis.py --results-dir results
    python src/analysis.py --results-dir results --out analise.csv --grid 60 300 900 1800 3600

Métricas principais: desvio percentual ao BKS, tempo ativo até o BKS (tratado
como observação **censurada** quando o alvo não é alcançado; estimador de
Kaplan–Meier) e proporção de execuções que atingiram o BKS. Complementares:
custo ao longo do tempo (a partir de ``progress.csv``), custo inicial,
melhorias, tempos por etapa e dispersão entre sementes.

O MIP gap global (somente FULL) não é comparado com gaps de subproblemas.
Execuções retomadas (``restart_count > 0``) são marcadas e podem ser
excluídas com ``--exclude-resumed``.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import statistics
from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Tuple


def _f(v: str) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


def load_results(results_dir: str) -> List[Dict[str, str]]:
    rows = []
    for d in sorted(os.listdir(results_dir)):
        p = os.path.join(results_dir, d, "results.csv")
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    r["_dir"] = os.path.join(results_dir, d)
                    rows.append(r)
    return rows


def incumbent_trajectory(run_dir: str) -> List[Tuple[float, float]]:
    """Pares (tempo global, melhor custo) a partir dos eventos INCUMBENT_FOUND."""
    p = os.path.join(run_dir, "progress.csv")
    traj = []
    if not os.path.exists(p):
        return traj
    with open(p, "r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            if r["event_type"] == "INCUMBENT_FOUND":
                t, c = _f(r["elapsed_global_s"]), _f(r["candidate_cost"])
                if t is not None and c is not None:
                    traj.append((t, c))
    traj.sort()
    out, best = [], math.inf
    for t, c in traj:
        if c < best:
            best = c
            out.append((t, c))
    return out


def cost_at(traj: Sequence[Tuple[float, float]], t: float) -> Optional[float]:
    v = None
    for tt, c in traj:
        if tt <= t:
            v = c
        else:
            break
    return v


def kaplan_meier(times: Sequence[float], events: Sequence[bool]) -> List[Tuple[float, float]]:
    """Curva de proporção acumulada que atingiu o BKS: [(t, 1 − S(t))]."""
    data = sorted(zip(times, events))
    at_risk = len(data)
    surv = 1.0
    curve = [(0.0, 0.0)]
    i = 0
    while i < len(data):
        t = data[i][0]
        d = sum(1 for tt, e in data[i:] if tt == t and e)
        c = sum(1 for tt, _ in data[i:] if tt == t)
        if d > 0 and at_risk > 0:
            surv *= 1.0 - d / at_risk
            curve.append((t, 1.0 - surv))
        at_risk -= c
        i += c
    return curve


def km_median(curve: List[Tuple[float, float]]) -> Optional[float]:
    for t, p in curve:
        if p >= 0.5:
            return t
    return None


def summarize(rows: List[Dict[str, str]], grid: Sequence[float]) -> List[Dict]:
    by_m: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for r in rows:
        by_m[r["method"]].append(r)
    out = []
    for m in sorted(by_m):
        rs = by_m[m]
        gaps = [_f(r["gap_bks_pct"]) for r in rs if _f(r["gap_bks_pct"]) is not None]
        feas = [r for r in rs if r["feasible"] == "1"]
        reached = [r for r in rs if r["reached_bks"] == "1"]
        times = []
        evs = []
        for r in rs:
            ttb = _f(r["time_to_bks_s"])
            if ttb is not None:
                times.append(ttb)
                evs.append(True)
            else:
                times.append(_f(r["total_time_s"]) or 0.0)  # censurada no fim da execução
                evs.append(False)
        curve = kaplan_meier(times, evs)
        rec = {
            "method": m, "runs": len(rs),
            "feasible_rate": len(feas) / len(rs) if rs else None,
            "reached_bks_rate": len(reached) / len(rs) if rs else None,
            "improved_bks_runs": sum(1 for r in rs if r.get("improved_bks") == "1"),
            "gap_bks_mean_pct": statistics.fmean(gaps) if gaps else None,
            "gap_bks_median_pct": statistics.median(gaps) if gaps else None,
            "gap_bks_std_pct": statistics.stdev(gaps) if len(gaps) > 1 else None,
            "time_to_bks_km_median_s": km_median(curve),
            "resumed_runs": sum(1 for r in rs if (_f(r["restart_count"]) or 0) > 0),
            "exceptional_runs": sum(1 for r in rs if r["status"] != "finished"),
            "mean_solver_time_s": statistics.fmean([_f(r["solver_time_s"]) or 0 for r in rs]),
            "mean_model_build_time_s": statistics.fmean([_f(r["model_build_time_s"]) or 0 for r in rs]),
            "mean_local_search_time_s": statistics.fmean([_f(r["local_search_time_s"]) or 0 for r in rs]),
        }
        for t in grid:
            vals, feasible = [], 0
            for r in rs:
                bks = _f(r["bks"])
                c = cost_at(incumbent_trajectory(r["_dir"]), t)
                if c is not None:
                    feasible += 1
                    if bks:
                        vals.append(100.0 * (c - bks) / bks)
            rec[f"gap_at_{int(t)}s_mean_pct"] = statistics.fmean(vals) if vals else None
            rec[f"feasible_at_{int(t)}s_rate"] = feasible / len(rs) if rs else None
        out.append(rec)
    return out


def per_instance(rows: List[Dict[str, str]]) -> List[Dict]:
    grp: Dict[Tuple[str, str], List[Dict[str, str]]] = defaultdict(list)
    for r in rows:
        grp[(r["instance_id"], r["method"])].append(r)
    out = []
    for (iid, m), rs in sorted(grp.items()):
        costs = [_f(r["best_cost"]) for r in rs if _f(r["best_cost"]) is not None]
        gaps = [_f(r["gap_bks_pct"]) for r in rs if _f(r["gap_bks_pct"]) is not None]
        out.append({
            "instance_id": iid, "method": m, "runs": len(rs),
            "bks": rs[0]["bks"], "best": min(costs) if costs else None,
            "mean_cost": statistics.fmean(costs) if costs else None,
            "std_cost": statistics.stdev(costs) if len(costs) > 1 else None,
            "mean_gap_pct": statistics.fmean(gaps) if gaps else None,
            "reached_bks": sum(1 for r in rs if r["reached_bks"] == "1"),
            "seeds": ",".join(sorted(r["seed"] for r in rs)),
        })
    return out


def _print_table(rows: List[Dict], title: str) -> None:
    if not rows:
        print(f"\n{title}: (vazio)")
        return
    cols = list(rows[0].keys())

    def fmt(v):
        if v is None:
            return "-"
        if isinstance(v, float):
            return f"{v:.4g}"
        return str(v)

    w = {c: max(len(c), *(len(fmt(r.get(c))) for r in rows)) for c in cols}
    print(f"\n{title}")
    print("  ".join(c.ljust(w[c]) for c in cols))
    for r in rows:
        print("  ".join(fmt(r.get(c)).ljust(w[c]) for c in cols))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Análise dos resultados do benchmark F3")
    ap.add_argument("--results-dir", default="results")
    ap.add_argument("--out", default=None, help="CSV opcional com o resumo por método")
    ap.add_argument("--grid", nargs="*", type=float, default=[60, 300, 900, 1800, 3600])
    ap.add_argument("--exclude-resumed", action="store_true")
    ap.add_argument("--config-hash", default=None, help="filtra por prefixo de config_hash")
    args = ap.parse_args(argv)

    rows = load_results(args.results_dir)
    if args.config_hash:
        rows = [r for r in rows if r["config_hash"].startswith(args.config_hash)]
    if args.exclude_resumed:
        rows = [r for r in rows if (_f(r["restart_count"]) or 0) == 0]
    print(f"{len(rows)} execuções encontradas em {args.results_dir}")
    groups: Dict[Tuple[str, str], set] = defaultdict(set)
    for r in rows:
        if r["method"] != "FULL" and r["initial_solution_hash"]:
            groups[(r["instance_id"], r["seed"])].add(r["initial_solution_hash"])
    diverging = {k: v for k, v in groups.items() if len(v) > 1}
    if diverging:
        print(f"AVISO: soluções iniciais diferentes entre CLQ/CAD/ROT para {sorted(diverging)}")

    summ = summarize(rows, args.grid)
    _print_table(summ, "Resumo por método")
    _print_table(per_instance(rows), "Resumo por instância e método")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(summ[0].keys()) if summ else ["method"])
            w.writeheader()
            w.writerows(summ)
        print(f"\nResumo gravado em {args.out}")


if __name__ == "__main__":
    main()
