"""Interface com o Gurobi: ambiente, parâmetros, callbacks de batimento e pool.

``model.optimize()`` é a chamada da API que inicia a otimização de um modelo
já construído; os limites de tempo são definidos **depois** da montagem.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from decode_validate import DecodeError, Solution, decode_f3_edges, dedup_solutions, validate_routes

STATUS_NAMES = {
    1: "LOADED", 2: "OPTIMAL", 3: "INFEASIBLE", 4: "INF_OR_UNBD", 5: "UNBOUNDED",
    6: "CUTOFF", 7: "ITERATION_LIMIT", 8: "NODE_LIMIT", 9: "TIME_LIMIT",
    10: "SOLUTION_LIMIT", 11: "INTERRUPTED", 12: "NUMERIC", 13: "SUBOPTIMAL",
    14: "INPROGRESS", 15: "USER_OBJ_LIMIT", 16: "WORK_LIMIT", 17: "MEM_LIMIT",
    18: "LOCALLY_OPTIMAL", 19: "LOCALLY_INFEASIBLE",
}


def gurobi_available() -> bool:
    try:
        import gurobipy  # noqa: F401
        return True
    except ImportError:
        return False


def gurobi_version() -> str:
    import gurobipy as gp
    return ".".join(str(v) for v in gp.gurobi.version())


def make_env(output_flag: int = 0, log_file: Optional[str] = None):
    import gurobipy as gp
    env = gp.Env(empty=True)
    env.setParam("OutputFlag", int(output_flag))
    if log_file:
        env.setParam("LogFile", log_file)
    env.start()
    return env


def apply_params(model, params: Dict[str, object]) -> None:
    for k, v in params.items():
        if v is None:
            continue
        model.setParam(k, v)


@dataclass
class OptimizeResult:
    status: str
    sol_count: int
    obj_val: Optional[float]
    obj_bound: Optional[float]
    mip_gap: Optional[float]
    wall_s: float
    runtime_s: float
    interrupted_by_user: bool = False
    callback_error: Optional[BaseException] = None


class _CallbackState:
    def __init__(self, heartbeat: Optional[Callable[[float], None]], interval: float,
                 on_incumbent: Optional[Callable[[List[float], float], None]], xvars: List[object]):
        self.heartbeat = heartbeat
        self.interval = interval
        self.on_incumbent = on_incumbent
        self.xvars = xvars
        self.t0 = time.perf_counter()
        self.last_hb = self.t0
        self.error: Optional[BaseException] = None


def optimize(model, time_limit: float, xvars: Optional[List[object]] = None,
             heartbeat: Optional[Callable[[float], None]] = None, heartbeat_interval: float = 30.0,
             on_incumbent: Optional[Callable[[List[float], float], None]] = None) -> OptimizeResult:
    """Chama ``model.optimize()`` com ``TimeLimit`` e um callback de batimento.

    ``heartbeat(elapsed_wall_s)`` é chamado a cada ``heartbeat_interval`` segundos
    durante a otimização; ``on_incumbent(x_values, obj)`` a cada nova incumbente
    (MIPSOL). Exceções levantadas nos callbacks encerram a otimização e são
    devolvidas em ``callback_error``.
    """
    import gurobipy as gp
    from gurobipy import GRB

    model.setParam("TimeLimit", max(0.0, float(time_limit)))
    st = _CallbackState(heartbeat, heartbeat_interval, on_incumbent, xvars or [])

    def cb(m, where):
        if st.error is not None:
            return
        try:
            if where == GRB.Callback.MIPSOL and st.on_incumbent is not None and st.xvars:
                vals = m.cbGetSolution(st.xvars)
                obj = m.cbGet(GRB.Callback.MIPSOL_OBJ)
                st.on_incumbent(vals, obj)
            if st.heartbeat is not None:
                now = time.perf_counter()
                if now - st.last_hb >= st.interval:
                    st.last_hb = now
                    st.heartbeat(now - st.t0)
        except BaseException as exc:  # noqa: BLE001 - repassado ao chamador
            st.error = exc
            m.terminate()

    t0 = time.perf_counter()
    model.optimize(cb)
    wall = time.perf_counter() - t0

    status = STATUS_NAMES.get(model.Status, str(model.Status))
    sol_count = model.SolCount
    obj_val = model.ObjVal if sol_count > 0 else None
    try:
        obj_bound = model.ObjBound
    except (gp.GurobiError, AttributeError):
        obj_bound = None
    try:
        mip_gap = model.MIPGap if sol_count > 0 else None
    except (gp.GurobiError, AttributeError):
        mip_gap = None
    return OptimizeResult(
        status=status, sol_count=sol_count, obj_val=obj_val, obj_bound=obj_bound,
        mip_gap=mip_gap, wall_s=wall, runtime_s=model.Runtime,
        interrupted_by_user=(model.Status == GRB.INTERRUPTED and st.error is None),
        callback_error=st.error,
    )


@dataclass
class PoolExtraction:
    solutions: List[Solution] = field(default_factory=list)
    examined: int = 0
    decode_failures: int = 0
    invalid: int = 0
    physical_duplicates: int = 0   # soluções do pool que repetem uma solução física já vista


def extract_pool(f3, inst, max_distinct: int = 5) -> PoolExtraction:
    """Lê as soluções do pool (``SolCount``/``SolutionNumber``/``Xn``).

    Reconstrói, valida e normaliza cada solução, descarta duplicatas físicas e
    devolve até ``max_distinct`` soluções distintas de menor custo, em ordem
    crescente de custo. Não há garantia de que sejam as melhores possíveis.
    """
    model = f3.model
    out = PoolExtraction()
    xs = f3.x_list
    candidates: List[Solution] = []
    seen = set()
    for k in range(model.SolCount):
        model.setParam("SolutionNumber", k)
        vals = model.getAttr("Xn", xs)
        out.examined += 1
        try:
            routes = decode_f3_edges(inst.n, f3.selected_edges(vals))
        except DecodeError:
            out.decode_failures += 1
            continue
        rep = validate_routes(inst, routes)
        if not rep.ok:
            out.invalid += 1
            continue
        sol = Solution(routes, rep.cost)
        key = sol.key()
        if key in seen:
            out.physical_duplicates += 1
            continue
        seen.add(key)
        candidates.append(sol)
    out.solutions = dedup_solutions(candidates)[:max_distinct]
    return out


def decode_values(f3, inst, vals: List[float]) -> Optional[Solution]:
    try:
        routes = decode_f3_edges(inst.n, f3.selected_edges(vals))
    except DecodeError:
        return None
    rep = validate_routes(inst, routes)
    if not rep.ok:
        return None
    return Solution(routes, rep.cost)
