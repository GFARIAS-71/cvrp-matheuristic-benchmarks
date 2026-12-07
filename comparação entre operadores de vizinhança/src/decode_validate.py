"""Representação, validação independente, normalização e decodificação de soluções.

Uma solução é uma lista de ``K`` rotas; cada rota é a sequência de clientes
(índices internos ``1..n``) visitados entre duas passagens pelo depósito
físico ``0``. O depósito não aparece dentro das listas.

A decodificação da F3 identifica o depósito original ``0`` e sua cópia
``t = n + 1`` como **um único depósito físico** e reconstrói as rotas
percorrendo as arestas selecionadas, sem pressupor que cada componente seja
literalmente um caminho ``0 -> t``.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

EPS = 1e-6

Routes = List[List[int]]
SolutionKey = Tuple[Tuple[int, ...], ...]


@dataclass
class ValidationReport:
    ok: bool
    cost: float
    errors: List[str] = field(default_factory=list)
    loads: List[float] = field(default_factory=list)


@dataclass
class Solution:
    routes: Routes
    cost: float

    def key(self) -> SolutionKey:
        return solution_key(self.routes)

    def to_json(self) -> dict:
        return {"routes": [list(r) for r in self.routes], "cost": self.cost}

    @staticmethod
    def from_json(d: dict) -> "Solution":
        return Solution([list(map(int, r)) for r in d["routes"]], float(d["cost"]))


# ---------------------------------------------------------------------------
# custo e validação
# ---------------------------------------------------------------------------

def route_cost(cost, route: Sequence[int]) -> float:
    if not route:
        return 0.0
    c = cost[0][route[0]] + cost[route[-1]][0]
    for a, b in zip(route, route[1:]):
        c += cost[a][b]
    return c


def routes_cost(cost, routes: Sequence[Sequence[int]]) -> float:
    return sum(route_cost(cost, r) for r in routes)


def validate_routes(inst, routes: Sequence[Sequence[int]], K: Optional[int] = None) -> ValidationReport:
    """Validador independente: cobertura exata, capacidade, K rotas não vazias, custo."""
    K = inst.K if K is None else K
    errors: List[str] = []
    seen: Dict[int, int] = defaultdict(int)
    loads: List[float] = []
    if len(routes) != K:
        errors.append(f"{len(routes)} rotas; esperado K={K}")
    for r_idx, r in enumerate(routes):
        if len(r) == 0:
            errors.append(f"rota {r_idx} vazia")
        load = 0.0
        for v in r:
            if not isinstance(v, int) or v < 1 or v > inst.n:
                errors.append(f"rota {r_idx}: cliente inválido {v!r}")
                continue
            seen[v] += 1
            load += inst.demands[v]
        loads.append(load)
        if load > inst.Q + EPS:
            errors.append(f"rota {r_idx}: carga {load} > Q={inst.Q}")
    missing = [i for i in range(1, inst.n + 1) if seen.get(i, 0) == 0]
    dup = sorted(i for i, c in seen.items() if c > 1)
    if missing:
        errors.append(f"clientes ausentes: {missing[:20]}{'...' if len(missing) > 20 else ''}")
    if dup:
        errors.append(f"clientes duplicados: {dup[:20]}{'...' if len(dup) > 20 else ''}")
    valid_routes = [[v for v in r if isinstance(v, int) and 1 <= v <= inst.n] for r in routes]
    c = routes_cost(inst.cost, valid_routes)
    return ValidationReport(ok=not errors, cost=c, errors=errors, loads=loads)


def make_solution(inst, routes: Sequence[Sequence[int]]) -> Solution:
    """Valida e devolve uma ``Solution`` normalizada; levanta ``ValueError`` se inválida."""
    rep = validate_routes(inst, routes)
    if not rep.ok:
        raise ValueError("Solução inválida: " + "; ".join(rep.errors))
    return Solution(normalize_routes(routes), rep.cost)


# ---------------------------------------------------------------------------
# normalização e deduplicação
# ---------------------------------------------------------------------------

def normalize_route(route: Sequence[int]) -> List[int]:
    """Orientação canônica: a menor entre a rota e sua inversa (lexicográfica)."""
    r = list(route)
    rr = r[::-1]
    return r if r <= rr else rr


def normalize_routes(routes: Sequence[Sequence[int]]) -> Routes:
    return sorted((normalize_route(r) for r in routes if r), key=lambda r: (r[0], len(r), r))


def solution_key(routes: Sequence[Sequence[int]]) -> SolutionKey:
    """Chave invariante a inversão de rotas, ordem das rotas e representação do depósito."""
    return tuple(tuple(r) for r in normalize_routes(routes))


def solution_hash(routes: Sequence[Sequence[int]]) -> str:
    payload = json.dumps([list(r) for r in solution_key(routes)], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def dedup_solutions(solutions: Iterable[Solution]) -> List[Solution]:
    """Remove duplicatas preservando a primeira ocorrência; resultado ordenado por custo."""
    out: Dict[SolutionKey, Solution] = {}
    for s in solutions:
        k = s.key()
        if k not in out or s.cost < out[k].cost - EPS:
            out[k] = Solution([list(r) for r in k], s.cost)
    return sorted(out.values(), key=lambda s: (round(s.cost, 9), s.key()))


# ---------------------------------------------------------------------------
# arestas físicas
# ---------------------------------------------------------------------------

def phys_edge(a: int, b: int) -> Tuple[int, int]:
    return (a, b) if a < b else (b, a)


def solution_edges(routes: Sequence[Sequence[int]]) -> Set[Tuple[int, int]]:
    """Arestas físicas não direcionadas (o depósito é o nó 0)."""
    edges: Set[Tuple[int, int]] = set()
    for r in routes:
        if not r:
            continue
        seq = [0] + list(r) + [0]
        for a, b in zip(seq, seq[1:]):
            edges.add(phys_edge(a, b))
    return edges


# ---------------------------------------------------------------------------
# decodificação da F3 (depósito duplicado)
# ---------------------------------------------------------------------------

class DecodeError(ValueError):
    pass


def decode_f3_edges(n: int, selected: Iterable[Tuple[int, int]]) -> Routes:
    """Reconstrói rotas a partir das arestas selecionadas da F3.

    ``selected`` contém arestas da formulação com nós em ``{0..n, t=n+1}``.
    O depósito ``0`` e sua cópia ``t`` são fundidos; cada aresta é usada uma
    única vez (uma rota de um cliente aparece como ``{0,i}`` + ``{i,t}``).
    Levanta ``DecodeError`` se houver subciclo entre clientes, grau incorreto
    ou a aresta proibida ``{0,t}``.
    """
    t = n + 1
    adj: Dict[int, List[Tuple[int, int]]] = defaultdict(list)  # nó físico -> [(vizinho, id_aresta)]
    edges = []
    for (a, b) in selected:
        if {a, b} == {0, t}:
            raise DecodeError("aresta {0,t} selecionada")
        pa, pb = (0 if a == t else a), (0 if b == t else b)
        if pa == pb:
            raise DecodeError(f"laço na aresta {(a, b)}")
        eid = len(edges)
        edges.append((pa, pb))
        adj[pa].append((pb, eid))
        adj[pb].append((pa, eid))
    for v in range(1, n + 1):
        if len(adj[v]) != 2:
            raise DecodeError(f"cliente {v} com grau {len(adj[v])}")
    used = [False] * len(edges)
    routes: Routes = []
    for (first, eid0) in sorted(adj[0]):
        if used[eid0]:
            continue
        used[eid0] = True
        route = []
        prev_e, cur = eid0, first
        while cur != 0:
            route.append(cur)
            nxt = None
            for (w, e) in adj[cur]:
                if not used[e] and e != prev_e:
                    nxt = (w, e)
                    break
            if nxt is None:
                raise DecodeError(f"caminho interrompido no cliente {cur}")
            used[nxt[1]] = True
            prev_e, cur = nxt[1], nxt[0]
            if len(route) > n:
                raise DecodeError("caminho sem retorno ao depósito")
        routes.append(route)
    visited = {v for r in routes for v in r}
    if len(visited) != n or sum(len(r) for r in routes) != n:
        missing = sorted(set(range(1, n + 1)) - visited)
        raise DecodeError(f"subciclo desconectado do depósito envolvendo {missing[:20]}")
    return routes


def routes_to_f3_edges(n: int, routes: Sequence[Sequence[int]]) -> List[Tuple[int, int]]:
    """Representação canônica de uma solução na F3: cada rota vira ``0 -> ... -> t``."""
    t = n + 1
    out = []
    for r in routes:
        seq = [0] + list(r) + [t]
        for a, b in zip(seq, seq[1:]):
            out.append(phys_edge(a, b))
    return out
