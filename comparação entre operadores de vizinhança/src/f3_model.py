"""Construtor compartilhado da formulação Two-Commodity Flow simétrica (F3/2CF).

Um único construtor atende FULL (``allowed = None`` → conjunto completo ``E``)
e as matheurísticas (``allowed = E'`` em arestas físicas). Em todos os casos
todos os clientes, ``Q`` e ``K`` permanecem no modelo; somente as arestas
permitidas mudam.

Nós da formulação: ``0`` (depósito original), ``1..n`` (clientes) e
``t = n + 1`` (cópia do depósito, mesmo local físico). Cada aresta física
cliente–cliente gera **uma** binária ``x`` e **duas** variáveis de fluxo; cada
ligação física depósito–cliente ``i`` gera as duas arestas alternativas
``{0,i}`` e ``{i,t}`` com o mesmo custo. A aresta ``{0,t}`` não existe.

Quebra de simetria de orientação (``symmetry_breaking="orientation"``)
---------------------------------------------------------------------
Sem ela, cada rota física com dois ou mais clientes pode ser escrita como
``0 → a … b → t`` ou ``0 → b … a → t``; uma solução com ``K`` rotas tem até
``2^K`` representações, e o pool do Gurobi fica cheio de cópias da mesma
solução física. A quebra introduz, para cada cliente, a variável contínua
``p_i ∈ [1, n]`` = índice do extremo da sua rota ligado ao nó ``0``:

* S1  ``x_0i = 1  ⇒ p_i = i``      (``p_i ≥ 1 + (i−1)·x_0i``, ``p_i ≤ n − (n−i)·x_0i``);
* S2  ``x_ij = 1  ⇒ p_i = p_j``    (``|p_i − p_j| ≤ (n−1)·(1 − x_ij)``, arestas entre clientes);
* S3  ``x_it = 1  ⇒ p_i ≤ i``      (``p_i ≤ n − (n−i)·x_it``).

Logo o extremo ligado a ``0`` tem índice **menor ou igual** ao extremo ligado a
``t``: cada rota tem uma única orientação admissível (rotas de um cliente usam
``{0,i}`` e ``{i,t}`` e satisfazem ``p_i = i``). Caminhos degenerados
``0 … 0``/``t … t`` também deixam de ser admissíveis (seus extremos teriam
``p`` diferentes). Toda solução física continua representável — basta orientar
cada rota a partir do extremo de menor índice —, de modo que ótimo, conjunto
de soluções físicas e representabilidade de ``s*`` em ``E'`` não mudam. Com
``x`` fixado, ``p`` e os fluxos ficam determinados, então soluções distintas
do pool correspondem a soluções físicas distintas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

Edge = Tuple[int, int]


SYMMETRY_MODES = ("none", "orientation")


def full_physical_edges(n: int) -> Set[Edge]:
    edges = {(0, i) for i in range(1, n + 1)}
    edges.update((i, j) for i in range(1, n + 1) for j in range(i + 1, n + 1))
    return edges


def physical_to_formulation_edges(n: int, phys: Iterable[Edge]) -> List[Edge]:
    """Converte arestas físicas em arestas de ``E'`` (depósito duplicado)."""
    t = n + 1
    out: Set[Edge] = set()
    for (a, b) in phys:
        if a > b:
            a, b = b, a
        if a == b:
            continue
        if a == 0:
            if not (1 <= b <= n):
                raise ValueError(f"aresta física inválida {(a, b)}")
            out.add((0, b))
            out.add((b, t))
        else:
            if not (1 <= a <= n and 1 <= b <= n):
                raise ValueError(f"aresta física inválida {(a, b)}")
            out.add((a, b))
    return sorted(out)


def formulation_edge_cost(inst, e: Edge) -> float:
    t = inst.n + 1
    a, b = e
    a = 0 if a == t else a
    b = 0 if b == t else b
    return inst.cost[a][b]


@dataclass
class F3Model:
    model: object                     # gurobipy.Model
    n: int
    edges: List[Edge]                 # arestas da formulação (E ou E')
    x: Dict[Edge, object]             # binária por aresta não direcionada
    f: Dict[Tuple[int, int], object]  # fluxo por orientação
    p: Dict[int, object] = field(default_factory=dict)  # rótulos da quebra de simetria
    stats: Dict[str, int] = field(default_factory=dict)

    @property
    def x_list(self) -> List[object]:
        return [self.x[e] for e in self.edges]

    def selected_edges(self, values: List[float]) -> List[Edge]:
        return [e for e, v in zip(self.edges, values) if v > 0.5]

    def dispose(self) -> None:
        try:
            self.model.dispose()
        except Exception:
            pass


def build_f3(inst, allowed_physical: Optional[Iterable[Edge]] = None, env=None,
             name: str = "F3", keep_r6: bool = True,
             symmetry_breaking: str = "none") -> F3Model:
    """Monta a F3 sobre ``E'`` (ou ``E`` se ``allowed_physical`` for ``None``).

    ``symmetry_breaking``: ``"none"`` ou ``"orientation"`` (ver docstring do módulo).
    """
    if symmetry_breaking not in SYMMETRY_MODES:
        raise ValueError(f"symmetry_breaking deve ser um de {SYMMETRY_MODES}")
    import gurobipy as gp
    from gurobipy import GRB

    n, K, Q = inst.n, inst.K, float(inst.Q)
    t = n + 1
    q = inst.demands
    D = float(sum(q[1:]))
    phys = full_physical_edges(n) if allowed_physical is None else allowed_physical
    edges = physical_to_formulation_edges(n, phys)

    m = gp.Model(name, env=env) if env is not None else gp.Model(name)
    m.ModelSense = GRB.MINIMIZE

    costs = [formulation_edge_cost(inst, e) for e in edges]
    xv = m.addVars(len(edges), vtype=GRB.BINARY, obj=costs, name="x")
    x: Dict[Edge, object] = {e: xv[k] for k, e in enumerate(edges)}

    arcs: List[Tuple[int, int]] = []
    for (a, b) in edges:
        arcs.append((a, b))
        arcs.append((b, a))
    fv = m.addVars(len(arcs), lb=0.0, ub=Q, vtype=GRB.CONTINUOUS, name="f")
    f: Dict[Tuple[int, int], object] = {a: fv[k] for k, a in enumerate(arcs)}

    inc: Dict[int, List[Edge]] = {v: [] for v in range(n + 2)}
    for e in edges:
        inc[e[0]].append(e)
        inc[e[1]].append(e)

    # R1: grau dos clientes
    for i in range(1, n + 1):
        m.addLConstr(gp.LinExpr([1.0] * len(inc[i]), [x[e] for e in inc[i]]),
                     GRB.EQUAL, 2.0, name=f"R1_deg[{i}]")
    # R2/R3: grau dos dois nós do depósito
    m.addLConstr(gp.LinExpr([1.0] * len(inc[0]), [x[e] for e in inc[0]]),
                 GRB.EQUAL, float(K), name="R2_deg0")
    m.addLConstr(gp.LinExpr([1.0] * len(inc[t]), [x[e] for e in inc[t]]),
                 GRB.EQUAL, float(K), name="R3_degt")
    # R4: balanço de fluxo
    for i in range(1, n + 1):
        coefs, vars_ = [], []
        for (a, b) in inc[i]:
            j = b if a == i else a
            coefs += [1.0, -1.0]
            vars_ += [f[(j, i)], f[(i, j)]]
        m.addLConstr(gp.LinExpr(coefs, vars_), GRB.EQUAL, 2.0 * q[i], name=f"R4_flow[{i}]")
    # R5/R6: totais nos depósitos
    m.addLConstr(gp.LinExpr([1.0] * len(inc[0]), [f[(0, e[1])] for e in inc[0]]),
                 GRB.EQUAL, D, name="R5_out0")
    if keep_r6:
        m.addLConstr(gp.LinExpr([1.0] * len(inc[t]), [f[(t, e[0])] for e in inc[t]]),
                     GRB.EQUAL, K * Q, name="R6_outt")
    # R7: acoplamento
    for (a, b) in edges:
        m.addLConstr(gp.LinExpr([1.0, 1.0, -Q], [f[(a, b)], f[(b, a)], x[(a, b)]]),
                     GRB.EQUAL, 0.0, name=f"R7_cpl[{a},{b}]")

    p: Dict[int, object] = {}
    sym_constrs = 0
    if symmetry_breaking == "orientation" and n >= 2:
        for i in range(1, n + 1):
            p[i] = m.addVar(lb=1.0, ub=float(n), vtype=GRB.CONTINUOUS, name=f"p[{i}]")
        for e in inc[0]:                                   # S1
            i = e[1]
            m.addLConstr(gp.LinExpr([1.0, -(i - 1.0)], [p[i], x[e]]), GRB.GREATER_EQUAL, 1.0,
                         name=f"S1_lo[{i}]")
            m.addLConstr(gp.LinExpr([1.0, n - float(i)], [p[i], x[e]]), GRB.LESS_EQUAL, float(n),
                         name=f"S1_up[{i}]")
            sym_constrs += 2
        M = n - 1.0
        for (a, b) in edges:                               # S2
            if a == 0 or b == t:
                continue
            m.addLConstr(gp.LinExpr([1.0, -1.0, M], [p[a], p[b], x[(a, b)]]), GRB.LESS_EQUAL, M,
                         name=f"S2_ab[{a},{b}]")
            m.addLConstr(gp.LinExpr([1.0, -1.0, M], [p[b], p[a], x[(a, b)]]), GRB.LESS_EQUAL, M,
                         name=f"S2_ba[{a},{b}]")
            sym_constrs += 2
        for e in inc[t]:                                   # S3
            i = e[0]
            m.addLConstr(gp.LinExpr([1.0, n - float(i)], [p[i], x[e]]), GRB.LESS_EQUAL, float(n),
                         name=f"S3_up[{i}]")
            sym_constrs += 1
    m.update()

    stats = {
        "allowed_edge_count": len(edges),
        "physical_edge_count": len(set(tuple(sorted(e)) for e in phys)),
        "binary_var_count": len(edges),
        "flow_var_count": len(arcs),
        "symmetry_var_count": len(p),
        "symmetry_constraint_count": sym_constrs,
        "constraint_count": m.NumConstrs,
    }
    return F3Model(model=m, n=n, edges=edges, x=x, f=f, p=p, stats=stats)
