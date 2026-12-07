"""Busca local *first improvement* para o CVRP com K rotas fixas.

Ordem dos operadores (reiniciada após cada melhoria aceita):

1. 2-opt intrarrota;
2. Or-opt intrarrota (segmentos de 1 a 3 clientes, nas duas orientações);
3. inserção de cliente entre rotas (*relocate*);
4. troca de clientes entre rotas (*swap*);
5. 2-opt* entre rotas (as duas reconexões possíveis com custos simétricos).

Um movimento só é aceito se melhorar **estritamente** o custo (``delta < -EPS``),
respeitar a capacidade e mantiver ``K`` rotas não vazias. A varredura é feita
em ordem fixa (rotas pela posição, clientes pela posição), logo é reprodutível.
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional, Sequence

EPS = 1e-9

Routes = List[List[int]]


class LocalSearch:
    def __init__(self, inst):
        self.c = inst.cost
        self.q = inst.demands
        self.Q = float(inst.Q) + 1e-9
        self.deadline: Optional[float] = None
        self.tick: Optional[Callable[[], None]] = None
        self.default_tick: Optional[Callable[[], None]] = None  # ex.: batimento do runner
        self.moves: Dict[str, int] = {}

    # ------------------------------------------------------------------ util
    def _expired(self) -> bool:
        return self.deadline is not None and time.perf_counter() >= self.deadline

    def _count(self, name: str) -> None:
        self.moves[name] = self.moves.get(name, 0) + 1

    # ------------------------------------------------------------ intrarrota
    def two_opt_route(self, r: List[int]) -> bool:
        c = self.c
        seq = [0] + r + [0]
        L = len(seq)
        for i in range(L - 3):
            a, b = seq[i], seq[i + 1]
            cab = c[a][b]
            for j in range(i + 2, L - 1):
                x, y = seq[j], seq[j + 1]
                if i == 0 and j == L - 2:
                    continue  # inversão completa: delta nulo
                delta = c[a][x] + c[b][y] - cab - c[x][y]
                if delta < -EPS:
                    r[i:j] = r[i:j][::-1]
                    self._count("2opt")
                    return True
        return False

    def or_opt_route(self, r: List[int]) -> bool:
        c = self.c
        m = len(r)
        for L in (1, 2, 3):
            if m < L + 1:
                break
            for s in range(m - L + 1):
                seg = r[s:s + L]
                p = r[s - 1] if s > 0 else 0
                nx = r[s + L] if s + L < m else 0
                first, last = seg[0], seg[-1]
                rem = c[p][first] + c[last][nx] - c[p][nx]
                rest = r[:s] + r[s + L:]
                seq = [0] + rest + [0]
                for k in range(len(seq) - 1):
                    if k == s:
                        continue  # posição original
                    u, v = seq[k], seq[k + 1]
                    cuv = c[u][v]
                    d_fwd = c[u][first] + c[last][v] - cuv - rem
                    if d_fwd < -EPS:
                        r[:] = rest[:k] + seg + rest[k:]
                        self._count("oropt")
                        return True
                    if L > 1:
                        d_rev = c[u][last] + c[first][v] - cuv - rem
                        if d_rev < -EPS:
                            r[:] = rest[:k] + seg[::-1] + rest[k:]
                            self._count("oropt")
                            return True
        return False

    def improve_route(self, r: List[int]) -> List[int]:
        """2-opt + Or-opt intrarrota até ótimo local (usado na construção FJ)."""
        r = list(r)
        while not self._expired():
            if self.two_opt_route(r):
                continue
            if self.or_opt_route(r):
                continue
            break
        return r

    def op_two_opt(self, routes: Routes, loads: List[float]) -> bool:
        for r in routes:
            if self._expired():
                return False
            if self.two_opt_route(r):
                return True
        return False

    def op_or_opt(self, routes: Routes, loads: List[float]) -> bool:
        for r in routes:
            if self._expired():
                return False
            if self.or_opt_route(r):
                return True
        return False

    # ------------------------------------------------------------ entre rotas
    def op_relocate(self, routes: Routes, loads: List[float]) -> bool:
        c, q, Q = self.c, self.q, self.Q
        K = len(routes)
        for a in range(K):
            ra = routes[a]
            if len(ra) <= 1:
                continue  # não esvaziar rotas
            if self._expired():
                return False
            for pos in range(len(ra)):
                u = ra[pos]
                p = ra[pos - 1] if pos > 0 else 0
                nx = ra[pos + 1] if pos + 1 < len(ra) else 0
                rem = c[p][u] + c[u][nx] - c[p][nx]
                qu = q[u]
                for b in range(K):
                    if b == a or loads[b] + qu > Q:
                        continue
                    rb = routes[b]
                    prev = 0
                    for k in range(len(rb) + 1):
                        v = rb[k] if k < len(rb) else 0
                        delta = c[prev][u] + c[u][v] - c[prev][v] - rem
                        if delta < -EPS:
                            del ra[pos]
                            rb.insert(k, u)
                            loads[a] -= qu
                            loads[b] += qu
                            self._count("relocate")
                            return True
                        prev = v
        return False

    def op_swap(self, routes: Routes, loads: List[float]) -> bool:
        c, q, Q = self.c, self.q, self.Q
        K = len(routes)
        for a in range(K):
            ra = routes[a]
            if self._expired():
                return False
            for b in range(a + 1, K):
                rb = routes[b]
                for i in range(len(ra)):
                    u = ra[i]
                    pu = ra[i - 1] if i > 0 else 0
                    nu = ra[i + 1] if i + 1 < len(ra) else 0
                    base_u = c[pu][u] + c[u][nu]
                    for j in range(len(rb)):
                        v = rb[j]
                        dq = q[v] - q[u]
                        if loads[a] + dq > Q or loads[b] - dq > Q:
                            continue
                        pv = rb[j - 1] if j > 0 else 0
                        nv = rb[j + 1] if j + 1 < len(rb) else 0
                        delta = (c[pu][v] + c[v][nu] - base_u
                                 + c[pv][u] + c[u][nv] - c[pv][v] - c[v][nv])
                        if delta < -EPS:
                            ra[i], rb[j] = v, u
                            loads[a] += dq
                            loads[b] -= dq
                            self._count("swap")
                            return True
        return False

    def op_two_opt_star(self, routes: Routes, loads: List[float]) -> bool:
        c, q, Q = self.c, self.q, self.Q
        K = len(routes)
        for a in range(K):
            ra = routes[a]
            if self._expired():
                return False
            pa = [0.0]
            for v in ra:
                pa.append(pa[-1] + q[v])
            for b in range(a + 1, K):
                rb = routes[b]
                pb = [0.0]
                for v in rb:
                    pb.append(pb[-1] + q[v])
                la, lb = len(ra), len(rb)
                for i in range(la + 1):
                    a1 = ra[i - 1] if i > 0 else 0
                    b1 = ra[i] if i < la else 0
                    ca = c[a1][b1]
                    for j in range(lb + 1):
                        a2 = rb[j - 1] if j > 0 else 0
                        b2 = rb[j] if j < lb else 0
                        old = ca + c[a2][b2]
                        # variante 1: ra[:i]+rb[j:], rb[:j]+ra[i:]
                        n1 = i + (lb - j)
                        n2 = j + (la - i)
                        if n1 > 0 and n2 > 0:
                            l1 = pa[i] + (pb[lb] - pb[j])
                            l2 = pb[j] + (pa[la] - pa[i])
                            if l1 <= Q and l2 <= Q:
                                delta = c[a1][b2] + c[a2][b1] - old
                                if delta < -EPS:
                                    na = ra[:i] + rb[j:]
                                    nb = rb[:j] + ra[i:]
                                    routes[a], routes[b] = na, nb
                                    loads[a], loads[b] = l1, l2
                                    self._count("2opt*")
                                    return True
                        # variante 2: ra[:i]+rev(rb[:j]), rev(ra[i:])+rb[j:]
                        n1 = i + j
                        n2 = (la - i) + (lb - j)
                        if n1 > 0 and n2 > 0:
                            l1 = pa[i] + pb[j]
                            l2 = (pa[la] - pa[i]) + (pb[lb] - pb[j])
                            if l1 <= Q and l2 <= Q:
                                delta = c[a1][a2] + c[b1][b2] - old
                                if delta < -EPS:
                                    na = ra[:i] + rb[:j][::-1]
                                    nb = ra[i:][::-1] + rb[j:]
                                    routes[a], routes[b] = na, nb
                                    loads[a], loads[b] = l1, l2
                                    self._count("2opt*")
                                    return True
        return False

    # ------------------------------------------------------------ principal
    def run(self, routes: Sequence[Sequence[int]], deadline: Optional[float] = None,
            tick: Optional[Callable[[], None]] = None) -> Routes:
        """Aplica *first improvement* até ótimo local ou até ``deadline`` (perf_counter)."""
        self.deadline = deadline
        self.tick = tick if tick is not None else self.default_tick
        rs: Routes = [list(r) for r in routes]
        loads = [sum(self.q[v] for v in r) for r in rs]
        ops = (self.op_two_opt, self.op_or_opt, self.op_relocate, self.op_swap, self.op_two_opt_star)
        while not self._expired():
            if self.tick is not None:
                self.tick()
            for op in ops:
                if op(rs, loads):
                    break
            else:
                break
        self.deadline = None
        return rs
