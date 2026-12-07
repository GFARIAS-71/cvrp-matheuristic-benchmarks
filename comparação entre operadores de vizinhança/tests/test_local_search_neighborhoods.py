import random

import numpy as np
import pytest

from conftest import random_instance_files
from decode_validate import routes_cost, solution_edges, validate_routes
from f3_model import full_physical_edges
from instance_io import load_instance
from local_search import LocalSearch
from neighborhoods import (NeighborhoodNotApplicable, allowed_physical_edges, boundary, draw_seed,
                           is_representable, kappa_limits, select_cad, select_clq, select_rot)


def random_feasible_routes(inst, rng):
    for _ in range(1000):
        custs = list(inst.customers)
        rng.shuffle(custs)
        cuts = sorted(rng.sample(range(1, inst.n), inst.K - 1))
        routes = [custs[a:b] for a, b in zip([0] + cuts, cuts + [inst.n])]
        if validate_routes(inst, routes).ok:
            return routes
    raise RuntimeError("sem solução aleatória factível")


@pytest.fixture
def inst25(tmp_path):
    return load_instance(random_instance_files(str(tmp_path), n=25, K=5, Q=100, seed=11))


# ------------------------------------------------------------------ busca local

@pytest.mark.parametrize("seed", range(5))
def test_local_search_keeps_feasibility_and_improves(inst25, seed):
    rng = random.Random(seed)
    routes = random_feasible_routes(inst25, rng)
    c0 = routes_cost(inst25.cost, routes)
    ls = LocalSearch(inst25)
    out = ls.run(routes)
    rep = validate_routes(inst25, out)
    assert rep.ok, rep.errors
    assert len(out) == inst25.K and all(out)
    assert rep.cost <= c0 + 1e-9
    assert ls.run(out) == out  # ótimo local estável
    assert LocalSearch(inst25).run(routes) == out  # reprodutível


def test_local_search_never_empties_route(tmp_path):
    inst = load_instance(random_instance_files(str(tmp_path), n=6, K=5, Q=100, seed=2))
    routes = random_feasible_routes(inst, random.Random(0))
    out = LocalSearch(inst).run(routes)
    assert len(out) == 5 and all(out)


# ------------------------------------------------------------------ vizinhanças

def test_kappa_limits(inst25):
    cfg = {}
    assert kappa_limits("CLQ", inst25, cfg) == (3, 3, 25)
    assert kappa_limits("ROT", inst25, cfg) == (2, 2, 5)


def test_seed_draw_without_replacement_and_renewal():
    rng = np.random.default_rng(0)
    unused, drawn = [], []
    for _ in range(10):
        s, unused, renewed = draw_seed(unused, rng, 5)
        drawn.append(s)
    assert sorted(drawn[:5]) == [1, 2, 3, 4, 5]
    assert sorted(drawn[5:]) == [1, 2, 3, 4, 5]


def test_clq_selection(inst25):
    rng = np.random.default_rng(1)
    for k in (3, 10, 25):
        C = select_clq(inst25, 7, k, rng)
        assert C[0] == 7 and len(C) == k and len(set(C)) == k


def test_cad_selection(inst25):
    routes = random_feasible_routes(inst25, random.Random(3))
    rng = np.random.default_rng(2)
    for k in (3, 8, 25):
        C = select_cad(inst25, routes, 4, k, rng)
        assert 4 in C and len(C) == k and len(set(C)) == k


def test_cad_not_applicable_k1(tmp_path):
    inst = load_instance(random_instance_files(str(tmp_path), n=4, K=1, Q=200, seed=0))
    with pytest.raises(NeighborhoodNotApplicable):
        select_cad(inst, [[1, 2, 3, 4]], 1, 3, np.random.default_rng(0))


def test_rot_selection(inst25):
    routes = random_feasible_routes(inst25, random.Random(4))
    C, chosen = select_rot(inst25, routes, 9, 3, np.random.default_rng(0))
    assert len(chosen) == 3 and len(set(chosen)) == 3
    assert any(9 in routes[b] for b in chosen[:1])
    assert sorted(C) == sorted(v for b in chosen for v in routes[b])


def test_allowed_edges_contains_S_and_is_restricted(inst25):
    rng = random.Random(5)
    S = [random_feasible_routes(inst25, rng) for _ in range(3)]
    C = [1, 2, 3]
    E, B = allowed_physical_edges(S, C)
    for routes in S:
        assert is_representable(routes, E)
    assert B == boundary(S, C) and not (set(C) & B)
    assert all((0, c) in E for c in C)
    full = full_physical_edges(inst25.n)
    assert E < full  # não adiciona indiscriminadamente todas as arestas incidentes
    incident = {e for e in full if e[0] in C or e[1] in C}
    allowed_nodes = set(C) | B | {0}
    assert incident - E, "deveria haver arestas incidentes a C fora de E'"
    for e in incident & E:
        other = e[1] if e[0] in C else e[0]
        assert other in allowed_nodes or any(e in solution_edges(r) for r in S)
