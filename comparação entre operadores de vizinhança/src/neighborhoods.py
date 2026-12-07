"""Operadores de vizinhança CLQ, CAD e ROT, fronteiras e subgrafo permitido ``E'``.

* **CLQ**: semente + clientes sorteados individualmente sem reposição com
  peso ``exp(-c_si / τ)``, ``τ`` = mediana das distâncias estritamente
  positivas da semente aos candidatos ainda elegíveis (sorteio uniforme no
  caso degenerado).
* **CAD**: trecho consecutivo da rota da semente com até ``ceil(κ/2)``
  clientes, completado por trechos consecutivos de outras rotas, iniciados nos
  clientes mais próximos da semente e expandidos por adjacência.
* **ROT**: rota da semente e as ``κ − 1`` rotas com menor
  ``d(A,B) = (1/|A|) Σ_{i∈A} min_{j∈B} c_ij`` (empates por sorteio uniforme
  reprodutível).

O subgrafo físico permitido é a união de: arestas das soluções em ``S``;
pares de clientes livres; livres × fronteira; fronteira × fronteira; livres ×
depósito. A fronteira são os vizinhos imediatos (anterior/seguinte, inclusive o
depósito) dos clientes livres em cada solução de ``S`` que não pertencem a ``C``.
"""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np

from decode_validate import phys_edge, solution_edges

Edge = Tuple[int, int]
METHODS = ("CLQ", "CAD", "ROT")


class NeighborhoodNotApplicable(ValueError):
    pass


# ---------------------------------------------------------------------------
# κ e sementes
# ---------------------------------------------------------------------------

def kappa_limits(method: str, inst, cfg: Dict) -> Tuple[int, int, int]:
    """(κ_inicial, κ_min, κ_max) ajustados a ``n`` (CLQ/CAD) ou ``K`` (ROT)."""
    if method in ("CLQ", "CAD"):
        cap = inst.n
        kmin = min(int(cfg.get("clq_cad_kappa_min", 3)), cap)
        kmax = min(int(cfg.get("clq_cad_kappa_max", 60)), cap)
        k0 = int(cfg.get("clq_cad_kappa_init", 3))
    elif method == "ROT":
        cap = inst.K
        kmin = min(int(cfg.get("rot_kappa_min", 2)), cap)
        kmax = min(int(cfg.get("rot_kappa_max", 12)), cap)
        k0 = int(cfg.get("rot_kappa_init", 2))
    else:
        raise ValueError(method)
    kmax = max(kmax, kmin)
    return max(kmin, min(k0, kmax)), kmin, kmax


def check_applicable(method: str, inst) -> None:
    if method == "CAD" and inst.K == 1:
        raise NeighborhoodNotApplicable(
            "CAD não se aplica diretamente a K = 1 (não há outras rotas para completar κ)")


def draw_seed(unused: List[int], rng: np.random.Generator, n: int) -> Tuple[int, List[int], bool]:
    """Sorteia uma semente sem reposição; renova o conjunto quando esgotado.

    Devolve ``(semente, novo_unused, renovado)``; ``unused`` é mantido ordenado
    para que o estado seja reprodutível a partir do RNG.
    """
    renewed = False
    if not unused:
        unused = list(range(1, n + 1))
        renewed = True
    idx = int(rng.integers(len(unused)))
    s = unused[idx]
    return s, unused[:idx] + unused[idx + 1:], renewed


# ---------------------------------------------------------------------------
# seleção de C
# ---------------------------------------------------------------------------

def select_clq(inst, s: int, kappa: int, rng: np.random.Generator) -> List[int]:
    c = inst.cost
    C = [s]
    U = [i for i in inst.customers if i != s]
    while len(C) < kappa and U:
        dists = np.array([c[s][i] for i in U], dtype=float)
        pos = dists[dists > 0]
        if pos.size == 0:
            idx = int(rng.integers(len(U)))
        else:
            tau = float(np.median(pos))
            w = np.exp(-dists / tau)
            p = w / w.sum()
            r = float(rng.random())
            idx = int(np.searchsorted(np.cumsum(p), r, side="right"))
            idx = min(idx, len(U) - 1)
        C.append(U.pop(idx))
    return C


def _route_index(routes: Sequence[Sequence[int]]) -> Dict[int, Tuple[int, int]]:
    return {v: (ri, pos) for ri, r in enumerate(routes) for pos, v in enumerate(r)}


def _grow_segment(route: Sequence[int], pos: int, length: int, taken: Set[int]) -> List[int]:
    """Expande um trecho consecutivo a partir de ``route[pos]`` alternando seguinte/anterior."""
    seg = [route[pos]]
    lo = hi = pos
    turn = 0
    while len(seg) < length:
        moved = False
        for side in ((1, -1) if turn == 0 else (-1, 1)):
            if side == 1 and hi + 1 < len(route) and route[hi + 1] not in taken:
                hi += 1
                seg.append(route[hi])
                moved = True
                break
            if side == -1 and lo - 1 >= 0 and route[lo - 1] not in taken:
                lo -= 1
                seg.insert(0, route[lo])
                moved = True
                break
        if not moved:
            break
        turn ^= 1
    return seg


def select_cad(inst, routes: Sequence[Sequence[int]], s: int, kappa: int,
               rng: np.random.Generator) -> List[int]:
    check_applicable("CAD", inst)
    c = inst.cost
    where = _route_index(routes)
    rs, ps = where[s]
    seed_route = routes[rs]
    half = int(math.ceil(kappa / 2))
    L = min(half, len(seed_route), kappa)
    lo_start = max(0, ps - L + 1)
    hi_start = min(ps, len(seed_route) - L)
    start = int(rng.integers(lo_start, hi_start + 1))
    C: List[int] = list(seed_route[start:start + L])
    taken = set(C)
    used_routes = {rs}
    order = sorted((i for i in inst.customers if i not in taken), key=lambda i: (c[s][i], i))
    # 1ª passagem: um trecho por rota diferente, com até ceil(κ/2) clientes
    for v in order:
        need = kappa - len(C)
        if need <= 0:
            break
        rv, pv = where[v]
        if rv in used_routes or v in taken:
            continue
        seg = _grow_segment(routes[rv], pv, min(need, half), taken)
        C.extend(seg)
        taken.update(seg)
        used_routes.add(rv)
    # 2ª passagem: completa κ expandindo por adjacência (qualquer rota)
    for v in order:
        need = kappa - len(C)
        if need <= 0:
            break
        if v in taken:
            continue
        rv, pv = where[v]
        seg = _grow_segment(routes[rv], pv, need, taken)
        C.extend(seg)
        taken.update(seg)
    return C


def route_distance(c, A: Sequence[int], B: Sequence[int]) -> float:
    return sum(min(c[i][j] for j in B) for i in A) / len(A)


def select_rot(inst, routes: Sequence[Sequence[int]], s: int, kappa: int,
               rng: np.random.Generator) -> Tuple[List[int], List[int]]:
    c = inst.cost
    where = _route_index(routes)
    ra = where[s][0]
    A = routes[ra]
    cands = [b for b in range(len(routes)) if b != ra]
    ties = rng.random(len(cands))  # sempre consumido: estado reprodutível
    scored = sorted(((round(route_distance(c, A, routes[b]), 9), float(t), b)
                     for b, t in zip(cands, ties)))
    chosen = [ra] + [b for _, _, b in scored[:max(0, kappa - 1)]]
    C = [v for b in chosen for v in routes[b]]
    return C, chosen


# ---------------------------------------------------------------------------
# fronteira e E'
# ---------------------------------------------------------------------------

def boundary(S_routes: Iterable[Sequence[Sequence[int]]], C: Iterable[int]) -> Set[int]:
    Cs = set(C)
    B: Set[int] = set()
    for routes in S_routes:
        for r in routes:
            seq = [0] + list(r) + [0]
            for k in range(1, len(seq) - 1):
                if seq[k] in Cs:
                    for nb in (seq[k - 1], seq[k + 1]):
                        if nb not in Cs:
                            B.add(nb)
    return B


def allowed_physical_edges(S_routes: Sequence[Sequence[Sequence[int]]], C: Iterable[int]) -> Tuple[Set[Edge], Set[int]]:
    """Devolve ``(arestas físicas permitidas, fronteira)``."""
    Cl = sorted(set(C))
    B = sorted(boundary(S_routes, Cl))
    E: Set[Edge] = set()
    for routes in S_routes:                       # 1. arestas das soluções em S
        E |= solution_edges(routes)
    for a in range(len(Cl)):                      # 2. livres × livres
        for b in range(a + 1, len(Cl)):
            E.add(phys_edge(Cl[a], Cl[b]))
    for u in Cl:                                  # 3. livres × fronteira
        for b in B:
            if u != b:
                E.add(phys_edge(u, b))
    for a in range(len(B)):                       # 4. fronteira × fronteira
        for b in range(a + 1, len(B)):
            E.add(phys_edge(B[a], B[b]))
    for u in Cl:                                  # 5. livres × depósito
        E.add(phys_edge(0, u))
    return E, set(B)


def is_representable(routes: Sequence[Sequence[int]], phys_edges: Set[Edge]) -> bool:
    """A solução pode ser escrita no submodelo (cada rota como ``0 → … → t``)?"""
    return solution_edges(routes) <= phys_edges


def select_free_customers(method: str, inst, best_routes, seed: int, kappa: int,
                          rng: np.random.Generator) -> Tuple[List[int], Optional[List[int]]]:
    if method == "CLQ":
        return select_clq(inst, seed, kappa, rng), None
    if method == "CAD":
        return select_cad(inst, best_routes, seed, kappa, rng), None
    if method == "ROT":
        return select_rot(inst, best_routes, seed, kappa, rng)
    raise ValueError(method)
