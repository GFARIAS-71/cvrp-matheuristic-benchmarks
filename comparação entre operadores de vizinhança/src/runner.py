"""Controle de orçamentos e execução do benchmark FULL / CLQ / CAD / ROT.

Uso (a partir da pasta ``benchmark``)::

    python src/runner.py --config configs/experiment.json
    python src/runner.py --config configs/experiment.json --instances A-n32-k5 --methods CLQ --seeds 1
    python src/runner.py --config configs/experiment.json --validate-only

Cada combinação instância–método–semente–configuração tem um ``run_id``
estável; reexecutar o mesmo comando retoma execuções interrompidas e pula as
concluídas. As execuções são sempre sequenciais (sem paralelismo em Python).

Relógios (``time.perf_counter``, tempo de parede **ativo**):

* global (3.600 s): começa antes da leitura da instância, em todos os métodos;
* Fisher–Jaikumar (180 s): só para CLQ/CAD/ROT;
* GAP (10 s de otimização por tentativa) e F3 restrita (30 s de otimização por
  iteração lógica), acumulados através de retomadas.

Os contadores são persistidos no checkpoint; uma retomada nunca os renova. O
tempo perdido entre o último registro durável e uma queda abrupta é
desconhecido: aplica-se uma penalidade conservadora (``resume_penalty_s``,
por padrão o intervalo de batimento), registrada em ``resume_uncertainty_s``.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import platform
import random
import sys
import time
import traceback
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from decode_validate import Solution, dedup_solutions, make_solution, solution_hash, validate_routes  # noqa: E402
from f3_model import build_f3  # noqa: E402
from fisher_jaikumar import FJFailure, run_fisher_jaikumar  # noqa: E402
from instance_io import InstanceError, find_instance_files, load_instance, sha256_file  # noqa: E402
from local_search import LocalSearch  # noqa: E402
from neighborhoods import (NeighborhoodNotApplicable, allowed_physical_edges, check_applicable,  # noqa: E402
                           draw_seed, is_representable, kappa_limits, select_free_customers)
from persistence import CHECKPOINT_VERSION, RunStore  # noqa: E402
import solver  # noqa: E402

METHODS = ("FULL", "CLQ", "CAD", "ROT")
FINAL_STATUSES = ("finished", "failed", "not_applicable", "no_initial_solution", "infeasible")
EPS = 1e-6

# chaves da configuração que não alteram o comportamento de uma execução
_NON_BEHAVIOURAL_KEYS = ("experiment_name", "instances_dir", "results_dir", "instances",
                         "methods", "seeds", "run_order", "keep_awake_windows")


# ---------------------------------------------------------------------------
# configuração e identificação
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: Dict = {
    "experiment_name": "cvrp_f3_benchmark",
    "instances_dir": "data/instances",
    "results_dir": "results",
    "instances": [],
    "methods": list(METHODS),
    "seeds": [1, 2, 3, 4, 5],
    "run_order": {"mode": "shuffled", "order_seed": 20261123},
    "distance_rounding": "tsplib",
    "k_override": {},
    "bks_proven_optimal": {},
    "budgets": {"global_s": 3600.0, "fj_s": 180.0, "gap_opt_s": 10.0, "f3_sub_opt_s": 30.0},
    "fisher_jaikumar": {"max_starts": 8},
    "neighborhood": {
        "clq_cad_kappa_init": 3, "clq_cad_kappa_min": 3, "clq_cad_kappa_max": 60,
        "rot_kappa_init": 2, "rot_kappa_min": 2, "rot_kappa_max": 12,
        "gap_threshold": 0.01,
    },
    "pool": {"PoolSearchMode": 1, "PoolSolutions": 20, "max_distinct": 5, "max_S": 6},
    "gurobi": {"Threads": 0, "Cuts": -1, "Presolve": -1, "MIPGap": 1e-4,
               "OutputFlag": 0, "seed_from_experiment": True},
    "gurobi_required_major": 14,
    "strict_gurobi_version": False,
    "f3": {"keep_r6": True, "symmetry_breaking": "orientation", "symmetry_breaking_in_full": True},
    "persistence": {"heartbeat_interval_s": 30.0, "resume_penalty_s": None},
    "keep_awake_windows": True,
}


def _merge(base: Dict, over: Dict) -> Dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: Optional[str]) -> Dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path:
        with open(path, "r", encoding="utf-8") as fh:
            cfg = _merge(cfg, json.load(fh))
    return cfg


def config_hash(cfg: Dict) -> str:
    beh = {k: v for k, v in cfg.items() if k not in _NON_BEHAVIOURAL_KEYS}
    return hashlib.sha256(json.dumps(beh, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def make_run_id(instance_id: str, method: str, seed: int, vrp_sha: str, sol_sha: Optional[str],
                cfg_hash: str) -> str:
    h = hashlib.sha256(f"{instance_id}|{method}|{seed}|{vrp_sha}|{sol_sha}|{cfg_hash}".encode()).hexdigest()
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in instance_id)
    return f"{safe}__{method}__s{seed}__{h[:10]}"


# ---------------------------------------------------------------------------
# informações do ambiente
# ---------------------------------------------------------------------------

def system_info() -> Dict:
    info = {"python_version": sys.version.split()[0], "platform": platform.platform(),
            "cpu": platform.processor() or platform.machine(), "ram_gb": None}
    try:
        if sys.platform == "win32":
            import ctypes
            import winreg  # type: ignore

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MEMORYSTATUSEX()
            ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            info["ram_gb"] = round(ms.ullTotalPhys / 2 ** 30, 2)
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                 r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            info["cpu"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        elif os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo") as fh:
                for line in fh:
                    if line.startswith("MemTotal"):
                        info["ram_gb"] = round(int(line.split()[1]) / 2 ** 20, 2)
            with open("/proc/cpuinfo") as fh:
                for line in fh:
                    if line.startswith("model name"):
                        info["cpu"] = line.split(":", 1)[1].strip()
                        break
    except Exception:  # noqa: BLE001 - informação auxiliar
        pass
    try:
        info["gurobi_version"] = solver.gurobi_version()
    except Exception:  # noqa: BLE001
        info["gurobi_version"] = None
    info["gurobi_license_file"] = os.environ.get("GRB_LICENSE_FILE")
    return info


# ---------------------------------------------------------------------------
# relógio
# ---------------------------------------------------------------------------

class ActiveClock:
    """Tempo ativo = base persistida + tempo decorrido nesta sessão do processo."""

    def __init__(self, base: float = 0.0, running: bool = True):
        self.base = float(base)
        self.t0 = time.perf_counter() if running else None

    def elapsed(self) -> float:
        return self.base + (time.perf_counter() - self.t0 if self.t0 is not None else 0.0)

    def stop(self) -> float:
        self.base = self.elapsed()
        self.t0 = None
        return self.base


# ---------------------------------------------------------------------------
# execução de uma combinação
# ---------------------------------------------------------------------------

class Run:
    def __init__(self, cfg: Dict, vrp_path: str, sol_path: Optional[str], method: str, seed: int,
                 results_root: str, sysinfo: Dict, verbose: bool = True):
        if method not in METHODS:
            raise ValueError(method)
        self.cfg = cfg
        self.vrp_path, self.sol_path = vrp_path, sol_path
        self.method, self.seed = method, int(seed)
        self.instance_id = os.path.splitext(os.path.basename(vrp_path))[0]
        self.cfg_hash = config_hash(cfg)
        self.vrp_sha = sha256_file(vrp_path)
        self.sol_sha = sha256_file(sol_path) if sol_path else None
        self.run_id = make_run_id(self.instance_id, method, self.seed, self.vrp_sha, self.sol_sha, self.cfg_hash)
        self.run_dir = os.path.join(results_root, self.run_id)
        self.sysinfo = sysinfo
        self.verbose = verbose
        b = cfg["budgets"]
        self.G, self.FJ = float(b["global_s"]), float(b["fj_s"])
        self.GAP, self.SUB = float(b["gap_opt_s"]), float(b["f3_sub_opt_s"])
        self.hb_interval = float(cfg["persistence"]["heartbeat_interval_s"])
        pen = cfg["persistence"].get("resume_penalty_s")
        self.resume_penalty = self.hb_interval if pen is None else float(pen)
        self.inst = None
        self.env = None
        self.st: Dict = {}
        self.clock: Optional[ActiveClock] = None
        self.fj_clock: Optional[ActiveClock] = None
        self.last_hb = time.perf_counter()
        self.resumed_session = False

    # ----------------------------------------------------------- utilidades
    def log(self, msg: str) -> None:
        if self.verbose:
            g = self.clock.elapsed() if self.clock else 0.0
            print(f"[{self.run_id} | {g:8.1f}s] {msg}", flush=True)

    def global_remaining(self) -> float:
        return self.G - self.clock.elapsed()

    def fj_elapsed(self) -> float:
        return self.fj_clock.elapsed() if self.fj_clock else float(self.st["clocks"]["fj_s"])

    def sync_clocks(self) -> None:
        c = self.st["clocks"]
        c["global_s"] = self.clock.elapsed()
        c["fj_s"] = self.fj_elapsed()

    def best(self) -> Optional[Solution]:
        b = self.st.get("best")
        return Solution.from_json(b) if b else None

    def current_opt_elapsed(self) -> Optional[float]:
        p = self.st.get("pending_iteration")
        if p:
            return p.get("opt_consumed_s")
        fs = self.st.get("fj_state") or {}
        if self.st.get("stage") == "FJ":
            return fs.get("gap_opt_consumed_s")
        return self.st.get("full_opt_s")

    def event(self, etype: str, **kw) -> Dict:
        c = self.st["counters"]
        c["event_seq"] += 1
        b = self.st.get("best")
        row = {
            "event_id": f"{c['event_seq']:08d}", "run_id": self.run_id, "event_type": etype,
            "method": self.method, "iteration": self.st.get("iteration", 0),
            "elapsed_global_s": self.clock.elapsed() if self.clock else self.st["clocks"]["global_s"],
            "elapsed_fj_s": self.fj_elapsed() if self.method != "FULL" else None,
            "elapsed_current_optimize_s": self.current_opt_elapsed(),
            "best_cost": b["cost"] if b else None,
            "kappa": self.st.get("kappa"),
        }
        row.update(kw)
        return row

    def commit(self, progress=(), iterations=()) -> float:
        t0 = time.perf_counter()
        self.sync_clocks()
        self.store.commit(self.st, progress, iterations)
        self.last_hb = time.perf_counter()
        return self.last_hb - t0

    def heartbeat(self, force: bool = False, **kw) -> None:
        if force or time.perf_counter() - self.last_hb >= self.hb_interval:
            self.commit([self.event("HEARTBEAT", **kw)])

    def symmetry_mode(self, full: bool) -> str:
        f3c = self.cfg["f3"]
        mode = f3c.get("symmetry_breaking", "none")
        if full and not f3c.get("symmetry_breaking_in_full", True):
            return "none"
        return mode

    def gurobi_params(self, pool: bool) -> Dict:
        g = self.cfg["gurobi"]
        p = {"Threads": g["Threads"], "Cuts": g["Cuts"], "Presolve": g["Presolve"], "MIPGap": g["MIPGap"]}
        if g.get("seed_from_experiment", True):
            p["Seed"] = self.seed
        for k, v in g.items():
            if k not in ("OutputFlag", "seed_from_experiment", "LogFile") and k not in p:
                p[k] = v
        if pool:
            p["PoolSearchMode"] = self.cfg["pool"]["PoolSearchMode"]
            p["PoolSolutions"] = self.cfg["pool"]["PoolSolutions"]
        return p

    def register_candidate(self, sol: Solution, source: str) -> List[Dict]:
        """Atualiza s* se ``sol`` for estritamente melhor; devolve os eventos gerados."""
        events = []
        cur = self.best()
        c = self.st["counters"]
        if c.get("time_to_first_feasible_s") is None:
            c["time_to_first_feasible_s"] = self.clock.elapsed()
        if cur is None or sol.cost < cur.cost - EPS:
            self.st["best"] = sol.to_json()
            events.append(self.event("INCUMBENT_FOUND", candidate_cost=sol.cost, message=source))
            bks = self.inst.bks
            if bks is not None and c.get("time_to_bks_s") is None and sol.cost <= bks + EPS:
                c["time_to_bks_s"] = self.clock.elapsed()
                # evento apenas informativo: a busca continua
                events.append(self.event("TARGET_REACHED", candidate_cost=sol.cost,
                                         message=f"BKS={bks} atingido; busca continua"))
        return events

    def gap_bks(self, cost: Optional[float]) -> Optional[float]:
        bks = self.inst.bks if self.inst else None
        if cost is None or bks is None or bks <= 0:
            return None
        return 100.0 * (cost - bks) / bks

    # ----------------------------------------------------------- estado
    def new_state(self) -> Dict:
        return {
            "format_version": CHECKPOINT_VERSION, "run_id": self.run_id,
            "instance_id": self.instance_id, "vrp_sha256": self.vrp_sha, "sol_sha256": self.sol_sha,
            "config_hash": self.cfg_hash, "method": self.method, "seed": self.seed,
            "stage": "INIT", "status": "running", "iteration": 0,
            "best": None, "S": [], "kappa": None, "unused_seeds": [], "rng_state": None,
            "clocks": {"global_s": 0.0, "fj_s": 0.0},
            "fj_state": {}, "pending_iteration": None, "full": None, "full_opt_s": 0.0,
            "counters": {"event_seq": 0, "restarts": 0, "subproblems": 0, "optimize_calls": 0,
                         "model_build_s": 0.0, "solver_s": 0.0, "local_search_s": 0.0,
                         "time_to_bks_s": None, "time_to_first_feasible_s": None,
                         "initial_cost": None, "initial_solution_hash": None,
                         "resume_uncertainty_s": 0.0},
            "stop_reason": None, "final": None, "last_records": {},
        }

    def resume_state(self, st: Dict) -> Dict:
        if st.get("config_hash") != self.cfg_hash or st.get("vrp_sha256") != self.vrp_sha:
            raise RuntimeError("checkpoint incompatível com a configuração/instância atual")
        info = self.store.reconcile(st)
        p = self.resume_penalty
        st["clocks"]["global_s"] += p
        if st.get("stage") == "FJ":
            st["clocks"]["fj_s"] += p
            fs = st.get("fj_state") or {}
            if fs.get("in_optimize"):
                fs["gap_opt_consumed_s"] = fs.get("gap_opt_consumed_s", 0.0) + p
                fs["in_optimize"] = False
        pend = st.get("pending_iteration")
        if pend and pend.get("in_optimize"):
            pend["opt_consumed_s"] += p
            pend["in_optimize"] = False
        st["counters"]["resume_uncertainty_s"] += p
        st["counters"]["restarts"] += 1
        st["_reconcile_info"] = info
        self.resumed_session = True
        return st

    # ----------------------------------------------------------- execução
    def execute(self) -> Optional[Dict]:
        self.store = RunStore(self.run_dir, self.run_id)
        try:
            return self._execute()
        finally:
            self.store.close()

    def _execute(self) -> Optional[Dict]:
        st = self.store.load_checkpoint()
        if st and st.get("status") in FINAL_STATUSES:
            if not self.store.has_result() and st.get("final"):
                self.store.reconcile(st)
                self.store.write_result(st["final"])
            if self.verbose:
                print(f"[{self.run_id}] já concluída ({st.get('status')}); pulando.", flush=True)
            return st.get("final")
        self.st = self.resume_state(st) if st else self.new_state()
        # o relógio global começa antes da primeira operação computacional da execução
        self.clock = ActiveClock(self.st["clocks"]["global_s"])
        if self.resumed_session:
            ev = self.event("RESUMED", message=json.dumps({
                "penalty_s": self.resume_penalty, "stage": self.st["stage"],
                "reconcile": self.st.pop("_reconcile_info", {})}))
        else:
            ev = self.event("INIT", message=f"run_id={self.run_id} config_hash={self.cfg_hash}")
        self.commit([ev])
        try:
            self.inst = load_instance(
                self.vrp_path, self.sol_path, rounding=self.cfg["distance_rounding"],
                k_override=self.cfg["k_override"].get(self.instance_id),
                bks_proven_optimal=self.cfg["bks_proven_optimal"].get(self.instance_id, "unknown"))
            self.check_gurobi_version()
            self.env = solver.make_env(self.cfg["gurobi"].get("OutputFlag", 0),
                                       self.cfg["gurobi"].get("LogFile"))
            if self.method == "FULL":
                reason = self.run_full()
            else:
                reason = self.run_matheuristic()
            return self.finalize("finished", reason)
        except KeyboardInterrupt:
            self.st["status"] = "running"
            self.commit([self.event("INTERRUPTED", message="interrupção pelo usuário; retomável")])
            self.log("interrompida; o estado foi salvo para retomada")
            raise
        except NeighborhoodNotApplicable as exc:
            return self.finalize("not_applicable", "NOT_APPLICABLE", str(exc))
        except FJFailure as exc:
            return self.finalize("no_initial_solution", "NO_INITIAL_SOLUTION", str(exc))
        except InfeasibleModel as exc:
            return self.finalize("infeasible", "INFEASIBLE", str(exc))
        except Exception as exc:  # noqa: BLE001 - registrado como encerramento excepcional
            tb = traceback.format_exc()
            self.log(tb)
            return self.finalize("failed", "FAILED", f"{type(exc).__name__}: {exc} | {tb[-1500:]}")
        finally:
            if self.env is not None:
                try:
                    self.env.dispose()
                except Exception:  # noqa: BLE001
                    pass

    def check_gurobi_version(self) -> None:
        v = self.sysinfo.get("gurobi_version")
        req = self.cfg.get("gurobi_required_major")
        if v and req and int(v.split(".")[0]) != int(req):
            msg = f"Gurobi {v} instalado; protocolo exige versão {req}"
            if self.cfg.get("strict_gurobi_version"):
                raise RuntimeError(msg)
            self.commit([self.event("WARNING", message=msg)])

    # ----------------------------------------------------------- FULL
    def run_full(self) -> str:
        inst, st = self.inst, self.st
        st["stage"] = "FULL"
        t0 = time.perf_counter()
        f3 = build_f3(inst, None, env=self.env, name="F3_FULL", keep_r6=self.cfg["f3"]["keep_r6"],
                      symmetry_breaking=self.symmetry_mode(full=True))
        solver.apply_params(f3.model, self.gurobi_params(pool=False))
        build = time.perf_counter() - t0
        st["counters"]["model_build_s"] += build
        self.log(f"F3 completa montada em {build:.2f}s ({f3.stats})")
        limit = self.global_remaining()  # TimeLimit ajustado somente após a montagem
        if limit <= 0:
            f3.dispose()
            return "TIME_BUDGET_EXHAUSTED"
        base_opt = st.get("full_opt_s", 0.0)

        def hb(dt):
            st["full_opt_s"] = base_opt + dt
            self.heartbeat(force=True)

        def on_inc(vals, obj):
            sol = solver.decode_values(f3, inst, vals)
            if sol is None:
                self.commit([self.event("WARNING", candidate_cost=obj,
                                        message="incumbente da F3 não decodificável/inválida")])
                return
            evs = self.register_candidate(sol, "FULL_MIPSOL")
            if evs:
                self.commit(evs)

        res = solver.optimize(f3.model, limit, xvars=f3.x_list, heartbeat=hb,
                              heartbeat_interval=self.hb_interval, on_incumbent=on_inc)
        st["full_opt_s"] = base_opt + res.wall_s
        st["counters"]["solver_s"] += res.wall_s
        st["counters"]["optimize_calls"] += 1
        if res.callback_error is not None:
            f3.dispose()
            raise res.callback_error
        if res.interrupted_by_user:
            f3.dispose()
            raise KeyboardInterrupt
        evs = []
        if res.sol_count > 0:
            sol = solver.decode_values(f3, inst, f3.model.getAttr("X", f3.x_list))
            if sol is not None:
                evs += self.register_candidate(sol, "FULL_FINAL")
        st["full"] = {"status": res.status, "obj_bound": res.obj_bound, "mip_gap": res.mip_gap,
                      "obj_val": res.obj_val, "stats": f3.stats, "resumed": self.resumed_session}
        evs.append(self.event("SOLVER_FINISHED", solver_status=res.status, best_bound=res.obj_bound,
                              mip_gap=res.mip_gap, candidate_cost=res.obj_val))
        f3.dispose()
        self.commit(evs)
        if res.status == "OPTIMAL":
            return "OPTIMAL_PROVEN"
        if res.status in ("INFEASIBLE", "INF_OR_UNBD"):
            raise InfeasibleModel("F3 completa inviável")
        if res.status == "TIME_LIMIT" or self.global_remaining() <= 0:
            return "TIME_BUDGET_EXHAUSTED"
        return f"SOLVER_{res.status}"

    # ----------------------------------------------------------- matheurísticas
    def run_matheuristic(self) -> str:
        inst, st, method = self.inst, self.st, self.method
        check_applicable(method, inst)
        ls = LocalSearch(inst)
        ncfg = self.cfg["neighborhood"]
        k0, kmin, kmax = kappa_limits(method, inst, ncfg)

        if st["stage"] in ("INIT", "FJ"):
            st["stage"] = "FJ"
            self.fj_clock = ActiveClock(st["clocks"]["fj_s"])
            self.commit([self.event("INIT", message="início da inicialização Fisher–Jaikumar")])
            ls_tick = lambda: self.heartbeat()  # noqa: E731

            def persist(_fs):
                self.commit()

            def gap_hb(_dt):
                self.heartbeat(force=True)

            ls.default_tick = ls_tick
            sol, fjst = run_fisher_jaikumar(
                inst, self.seed, self.env, ls,
                fj_elapsed=self.fj_elapsed, global_remaining=self.global_remaining,
                fj_budget_s=self.FJ, gap_budget_s=self.GAP,
                max_starts=int(self.cfg["fisher_jaikumar"]["max_starts"]),
                gurobi_params={k: v for k, v in self.gurobi_params(pool=False).items()},
                state=st["fj_state"], persist=persist, on_gap_heartbeat=gap_hb,
                heartbeat_interval=self.hb_interval, log=self.log)
            st["counters"]["solver_s"] += fjst.get("gap_opt_total_s", 0.0)
            st["counters"]["model_build_s"] += fjst.get("gap_build_total_s", 0.0)
            self.fj_clock.stop()
            st["clocks"]["fj_s"] = self.fj_clock.base
            st["counters"]["initial_cost"] = sol.cost
            st["counters"]["initial_solution_hash"] = solution_hash(sol.routes)
            evs = self.register_candidate(sol, "FISHER_JAIKUMAR")
            st["S"] = [sol.to_json()]
            st["kappa"] = k0
            st["unused_seeds"] = list(range(1, inst.n + 1))
            h = hashlib.sha256(f"NB|{self.vrp_sha}|{method}|{self.seed}".encode()).digest()
            rng = np.random.default_rng(int.from_bytes(h[:8], "little"))
            st["rng_state"] = rng.bit_generator.state
            st["stage"] = "SEARCH"
            evs.append(self.event("FJ_FINISHED", candidate_cost=sol.cost,
                                  message=f"custo construído={fjst.get('constructed_cost')}; "
                                          f"tentativas={len(fjst.get('attempts', []))}; "
                                          f"tempo FJ={st['clocks']['fj_s']:.2f}s"))
            self.commit(evs)
            self.log(f"FJ concluída: custo inicial {sol.cost}")

        rng = np.random.default_rng()
        rng.bit_generator.state = st["rng_state"]
        ls.default_tick = lambda: self.heartbeat()
        while self.global_remaining() > 0:
            self.iteration_step(rng, ls, kmin, kmax)
        return "TIME_BUDGET_EXHAUSTED"

    def iteration_step(self, rng, ls: LocalSearch, kmin: int, kmax: int) -> None:
        inst, st, method = self.inst, self.st, self.method
        persist_s = 0.0
        best = self.best()
        resumed = False
        if st.get("pending_iteration") is None:
            t_sel = self.clock.elapsed()
            seed_c, unused, renewed = draw_seed(st["unused_seeds"], rng, inst.n)
            C, chosen = select_free_customers(method, inst, best.routes, seed_c, st["kappa"], rng)
            st["unused_seeds"] = unused
            st["rng_state"] = rng.bit_generator.state
            st["pending_iteration"] = {
                "iteration": st["iteration"] + 1, "seed_customer": seed_c, "free": C,
                "chosen_routes": chosen, "kappa_before": st["kappa"], "opt_consumed_s": 0.0,
                "elapsed_start_s": t_sel, "seed_pool_renewed": renewed, "in_optimize": False,
                "resumed": False,
            }
            persist_s += self.commit()
        else:
            resumed = True
            st["pending_iteration"]["resumed"] = True
        p = st["pending_iteration"]
        C = p["free"]

        t0 = time.perf_counter()
        S_routes = [Solution.from_json(s).routes for s in st["S"]]
        E_phys, B = allowed_physical_edges(S_routes, C)
        if not is_representable(best.routes, E_phys):
            raise RuntimeError("s* não é representável no subgrafo permitido")
        subgraph_s = time.perf_counter() - t0

        t0 = time.perf_counter()
        f3 = build_f3(inst, E_phys, env=self.env, name=f"F3_{method}_{p['iteration']}",
                      keep_r6=self.cfg["f3"]["keep_r6"], symmetry_breaking=self.symmetry_mode(full=False))
        solver.apply_params(f3.model, self.gurobi_params(pool=True))
        build_s = time.perf_counter() - t0
        st["counters"]["model_build_s"] += build_s

        limit = min(self.SUB - p["opt_consumed_s"], self.global_remaining())
        res = None
        opt_s = 0.0
        if limit > 0:
            base = p["opt_consumed_s"]

            def hb(dt):
                p["opt_consumed_s"] = base + dt
                p["in_optimize"] = True
                self.heartbeat(force=True)

            res = solver.optimize(f3.model, limit, heartbeat=hb, heartbeat_interval=self.hb_interval)
            opt_s = res.wall_s
            p["opt_consumed_s"] = base + res.wall_s
            p["in_optimize"] = False
            st["counters"]["solver_s"] += res.wall_s
            st["counters"]["subproblems"] += 1
            st["counters"]["optimize_calls"] += 1
            if res.callback_error is not None:
                f3.dispose()
                raise res.callback_error
            if res.interrupted_by_user:
                f3.dispose()
                raise KeyboardInterrupt

        t0 = time.perf_counter()
        pool = solver.extract_pool(f3, inst, int(self.cfg["pool"]["max_distinct"])) \
            if res is not None and res.sol_count > 0 else solver.PoolExtraction()
        stats = dict(f3.stats)
        f3.dispose()
        post_s = time.perf_counter() - t0

        t0 = time.perf_counter()
        refined: List[Solution] = []
        deadline = time.perf_counter() + max(0.0, self.global_remaining())
        for sol in pool.solutions:
            r = ls.run(sol.routes, deadline=deadline)
            rep = validate_routes(inst, r)
            refined.append(make_solution(inst, r) if rep.ok and rep.cost <= sol.cost + EPS else sol)
        L = dedup_solutions(refined)
        ls_s = time.perf_counter() - t0
        st["counters"]["local_search_s"] += ls_s

        cost_before = best.cost
        evs = []
        for sol in L:
            evs += self.register_candidate(sol, f"{method}_it{p['iteration']}")
        new_best = self.best()
        if L:
            st["S"] = [s.to_json() for s in dedup_solutions([new_best] + L)[:int(self.cfg["pool"]["max_S"])]]
            if not any(Solution.from_json(s).key() == new_best.key() for s in st["S"]):
                st["S"] = [new_best.to_json()] + st["S"][:int(self.cfg["pool"]["max_S"]) - 1]

        found = res is not None and res.sol_count > 0
        thr = float(self.cfg["neighborhood"]["gap_threshold"])
        if found and res.mip_gap is not None and res.mip_gap <= thr:
            st["kappa"] = min(st["kappa"] + 1, kmax)
        else:
            st["kappa"] = max(st["kappa"] - 1, kmin)

        st["iteration"] = p["iteration"]
        bks = inst.bks
        row = {
            "run_id": self.run_id, "instance_id": self.instance_id, "method": method, "seed": self.seed,
            "iteration": p["iteration"], "elapsed_start_s": p["elapsed_start_s"],
            "elapsed_end_s": self.clock.elapsed(),
            "kappa_before": p["kappa_before"], "kappa_after": st["kappa"],
            "seed_customer": p["seed_customer"], "free_customer_count": len(C),
            "selected_route_count": len(p["chosen_routes"]) if p.get("chosen_routes") else None,
            "boundary_count": len(B), "allowed_edge_count": stats["allowed_edge_count"],
            "binary_var_count": stats["binary_var_count"], "flow_var_count": stats["flow_var_count"],
            "subgraph_build_s": subgraph_s, "model_build_s": build_s, "optimize_s": opt_s,
            "postprocess_s": post_s, "local_search_s": ls_s, "persistence_s": persist_s,
            "solver_status": res.status if res else "NOT_STARTED_BUDGET_EXHAUSTED",
            "sol_count": res.sol_count if res else 0,
            "subproblem_obj": res.obj_val if res else None,
            "subproblem_bound": res.obj_bound if res else None,
            "subproblem_mip_gap": res.mip_gap if res else None,
            "best_cost_before": cost_before, "best_cost_after": new_best.cost,
            "improved": new_best.cost < cost_before - EPS,
            "gap_bks_pct": self.gap_bks(new_best.cost),
            "reached_bks": (bks is not None and new_best.cost <= bks + EPS),
            "pool_distinct_count": len(pool.solutions),
            "pool_physical_duplicates": pool.physical_duplicates, "refined_distinct_count": len(L),
            "S_size": len(st["S"]), "checkpoint_version": CHECKPOINT_VERSION,
            "resumed": resumed or p.get("resumed", False), "restart_count": st["counters"]["restarts"],
        }
        st["pending_iteration"] = None
        evs.append(self.event("ITERATION_COMMITTED", solver_status=row["solver_status"],
                              best_bound=row["subproblem_bound"], mip_gap=row["subproblem_mip_gap"],
                              candidate_cost=L[0].cost if L else None,
                              message=f"|C|={len(C)} |E'|={stats['allowed_edge_count']}"))
        self.commit(evs, [row])
        if self.verbose and (row["improved"] or p["iteration"] % 25 == 0):
            self.log(f"it {p['iteration']}: κ {p['kappa_before']}→{st['kappa']} |C|={len(C)} "
                     f"status={row['solver_status']} gap_sub={row['subproblem_mip_gap']} "
                     f"best={new_best.cost}")

    # ----------------------------------------------------------- final
    def finalize(self, status: str, reason: str, message: str = "") -> Dict:
        st, inst = self.st, self.inst
        best = self.best()
        rep = validate_routes(inst, best.routes) if (best and inst) else None
        c = st["counters"]
        full = st.get("full") or {}
        bks = inst.bks if inst else None
        row = {
            "run_id": self.run_id, "instance_id": self.instance_id, "method": self.method,
            "seed": self.seed, "config_hash": self.cfg_hash, "status": status, "stop_reason": reason,
            "feasible": bool(rep and rep.ok),
            "best_cost": best.cost if best else None,
            "cost_validated": rep.cost if rep and rep.ok else None,
            "routes_json": [list(r) for r in best.routes] if best else None,
            "n": inst.n if inst else None, "K": inst.K if inst else None, "Q": inst.Q if inst else None,
            "bks": bks, "bks_proven_optimal": inst.bks_proven_optimal if inst else None,
            "gap_bks_pct": self.gap_bks(best.cost) if best else None,
            "reached_bks": bool(best and bks is not None and best.cost <= bks + EPS),
            "improved_bks": bool(best and bks is not None and best.cost < bks - EPS),
            "time_to_bks_s": c.get("time_to_bks_s"),
            "time_to_first_feasible_s": c.get("time_to_first_feasible_s"),
            "initial_cost": c.get("initial_cost"), "initial_solution_hash": c.get("initial_solution_hash"),
            "total_time_s": self.clock.elapsed() if self.clock else None,
            "fj_time_s": st["clocks"]["fj_s"] if self.method != "FULL" else None,
            "model_build_time_s": c["model_build_s"], "solver_time_s": c["solver_s"],
            "local_search_time_s": c["local_search_s"],
            "iterations": st.get("iteration", 0) if self.method != "FULL" else None,
            "subproblems": c["subproblems"] if self.method != "FULL" else None,
            "restart_count": c["restarts"], "resume_uncertainty_s": c["resume_uncertainty_s"],
            # somente FULL registra limite dual e MIP gap global
            "full_obj_bound": full.get("obj_bound") if self.method == "FULL" else None,
            "full_mip_gap": full.get("mip_gap") if self.method == "FULL" else None,
            "full_solver_status": full.get("status") if self.method == "FULL" else None,
            "vrp_sha256": self.vrp_sha, "sol_sha256": self.sol_sha,
            "instance_flags": inst.flags if inst else None,
            "python_version": self.sysinfo.get("python_version"),
            "gurobi_version": self.sysinfo.get("gurobi_version"),
            "platform": self.sysinfo.get("platform"), "cpu": self.sysinfo.get("cpu"),
            "ram_gb": self.sysinfo.get("ram_gb"),
            "gurobi_params_json": self.gurobi_params(pool=self.method != "FULL"),
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        st["status"], st["stop_reason"], st["stage"] = status, reason, "DONE"
        st["pending_iteration"] = None
        st["final"] = row
        etype = "FINISHED" if status == "finished" else "FAILED"
        self.commit([self.event(etype, solver_status=reason, message=message[:2000])])
        self.store.write_result(row)
        self.log(f"encerrada: {status}/{reason} custo={row['best_cost']} gap_bks={row['gap_bks_pct']}")
        return row


class InfeasibleModel(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# benchmark
# ---------------------------------------------------------------------------

def order_runs(combos: List[Tuple[str, str, int]], run_order: Dict) -> List[Tuple[str, str, int]]:
    mode = (run_order or {}).get("mode", "sequential")
    if mode == "sequential":
        return list(combos)
    if mode == "shuffled":
        out = list(combos)
        random.Random(int(run_order.get("order_seed", 0))).shuffle(out)
        return out
    if mode == "balanced":
        # métodos em rotação por (instância, semente) para equilibrar posições
        out = []
        groups: Dict[Tuple[str, int], List[str]] = {}
        for inst, m, s in combos:
            groups.setdefault((inst, s), []).append(m)
        for gi, ((inst, s), ms) in enumerate(groups.items()):
            r = gi % len(ms)
            out += [(inst, m, s) for m in ms[r:] + ms[:r]]
        return out
    raise ValueError(f"run_order.mode desconhecido: {mode}")


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Benchmark CVRP F3: FULL, CLQ, CAD, ROT")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(HERE), "configs", "experiment.json"))
    ap.add_argument("--instances-dir", default=None)
    ap.add_argument("--results-dir", default=None)
    ap.add_argument("--instances", nargs="*", default=None, help="nomes (sem extensão)")
    ap.add_argument("--methods", nargs="*", default=None, choices=METHODS)
    ap.add_argument("--seeds", nargs="*", type=int, default=None)
    ap.add_argument("--global-budget", type=float, default=None,
                    help="sobrescreve budgets.global_s (piloto; muda o config_hash)")
    ap.add_argument("--validate-only", action="store_true", help="apenas valida as instâncias")
    ap.add_argument("--list", action="store_true", help="lista as execuções planejadas")
    ap.add_argument("--quiet", action="store_true")
    return ap


def executar_benchmark(argv: Optional[List[str]] = None) -> List[Dict]:
    args = build_arg_parser().parse_args(argv)
    cfg = load_config(args.config)
    if args.global_budget is not None:
        cfg["budgets"]["global_s"] = float(args.global_budget)
    root = os.path.dirname(os.path.abspath(args.config)) if args.config else os.getcwd()
    base = os.path.dirname(root) if os.path.basename(root) == "configs" else root

    def resolve(p):
        return p if os.path.isabs(p) else os.path.join(base, p)

    inst_dir = args.instances_dir or resolve(cfg["instances_dir"])
    res_dir = args.results_dir or resolve(cfg["results_dir"])
    os.makedirs(res_dir, exist_ok=True)
    names = args.instances if args.instances is not None else cfg.get("instances") or None
    methods = args.methods or cfg["methods"]
    seeds = args.seeds or cfg["seeds"]

    pairs = find_instance_files(inst_dir)
    if names:
        wanted = set(names)
        pairs = [p for p in pairs if os.path.splitext(os.path.basename(p[0]))[0] in wanted]
        missing = wanted - {os.path.splitext(os.path.basename(p[0]))[0] for p in pairs}
        if missing:
            print(f"AVISO: instâncias não encontradas em {inst_dir}: {sorted(missing)}")
    valid = []
    for vrp, sol in pairs:
        iid = os.path.splitext(os.path.basename(vrp))[0]
        try:
            inst = load_instance(vrp, sol, rounding=cfg["distance_rounding"],
                                 k_override=cfg["k_override"].get(iid),
                                 bks_proven_optimal=cfg["bks_proven_optimal"].get(iid, "unknown"))
            print(f"OK   {iid}: n={inst.n} K={inst.K} Q={inst.Q} BKS={inst.bks} "
                  f"(declarado {inst.bks_stated}) K_fontes={inst.k_sources}"
                  + (f" | avisos: {inst.flags}" if inst.flags else ""))
            if sol is None:
                print(f"     AVISO: {iid} sem .sol; BKS indisponível")
            valid.append((vrp, sol))
        except InstanceError as exc:
            print(f"ERRO {iid}: {exc}")
    if args.validate_only:
        return []

    by_id = {os.path.splitext(os.path.basename(v))[0]: (v, s) for v, s in valid}
    combos = [(iid, m, s) for iid in sorted(by_id) for s in seeds for m in methods]
    combos = order_runs(combos, cfg.get("run_order"))
    sysinfo = system_info()
    print(f"Ambiente: {json.dumps(sysinfo, ensure_ascii=False)}")
    print(f"{len(combos)} execuções planejadas; config_hash={config_hash(cfg)[:12]}")
    if args.list:
        for c in combos:
            print("  ", c)
        return []
    if not solver.gurobi_available():
        raise SystemExit("gurobipy não está instalado/configurado.")
    results = []
    for k, (iid, m, s) in enumerate(combos, 1):
        vrp, sol = by_id[iid]
        run = Run(cfg, vrp, sol, m, s, res_dir, sysinfo, verbose=not args.quiet)
        print(f"=== [{k}/{len(combos)}] {iid} {m} semente {s} -> {run.run_id}", flush=True)
        row = run.execute()
        if row:
            results.append(row)
    return results


def _main() -> None:
    if sys.platform == "win32":
        import ctypes

        ES_CONTINUOUS       = 0x80000000  # o pedido vale até ser desfeito
        ES_SYSTEM_REQUIRED  = 0x00000001  # não suspender nem hibernar por inatividade
        ES_DISPLAY_REQUIRED = 0x00000002  # manter a tela ligada

        if ctypes.windll.kernel32.SetThreadExecutionState(
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) == 0:
            print("AVISO: o Windows recusou o pedido para não suspender.")

        try:
            tabela_resultados = executar_benchmark()
        finally:
            # Devolve o comportamento normal de energia, mesmo se der erro ou você interromper.
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    else:
        # ctypes.windll só existe no Windows; em outros sistemas executa sem o pedido de energia.
        tabela_resultados = executar_benchmark()
    print(f"{len(tabela_resultados)} execuções com resultado registrado.")


if __name__ == "__main__":
    _main()
