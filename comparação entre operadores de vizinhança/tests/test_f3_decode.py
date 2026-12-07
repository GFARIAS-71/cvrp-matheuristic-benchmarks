import itertools

import pytest

from conftest import needs_gurobi, random_instance_files, write_vrp
from decode_validate import (DecodeError, decode_f3_edges, routes_cost, routes_to_f3_edges,
                             solution_key, validate_routes)
from f3_model import build_f3, full_physical_edges, physical_to_formulation_edges
from instance_io import load_instance


# ------------------------------------------------------------------ decodificador

def test_decode_single_customer_route():
    n = 3  # t = 4
    edges = [(0, 1), (1, 4), (0, 2), (2, 3), (3, 4)]
    routes = decode_f3_edges(n, edges)
    assert solution_key(routes) == solution_key([[1], [2, 3]])


def test_decode_route_from_0_to_0_and_t_to_t():
    n = 4  # t = 5; uma rota 0-1-2-0 e outra t-3-4-t
    edges = [(0, 1), (1, 2), (0, 2), (3, 5), (3, 4), (4, 5)]
    assert solution_key(decode_f3_edges(n, edges)) == solution_key([[1, 2], [3, 4]])


def test_decode_rejects_subtour_and_0t():
    n = 5
    with pytest.raises(DecodeError):
        decode_f3_edges(n, [(0, 1), (1, 6), (0, 2), (2, 6), (3, 4), (4, 5), (3, 5)])
    with pytest.raises(DecodeError):
        decode_f3_edges(n, [(0, 6)])


def test_roundtrip_routes_edges():
    routes = [[3, 1, 2], [5], [4, 6]]
    edges = routes_to_f3_edges(6, routes)
    assert solution_key(decode_f3_edges(6, edges)) == solution_key(routes)


def test_depot_duplication_in_formulation_edges():
    E = physical_to_formulation_edges(3, full_physical_edges(3))
    assert (0, 4) not in E and (0, 1) in E and (1, 4) in E
    assert len(E) == 3 + 3 + 3  # 3 cliente-cliente + {0,i} + {i,t}


def test_solution_key_invariances():
    a = [[1, 2, 3], [4, 5]]
    b = [[5, 4], [3, 2, 1]]
    assert solution_key(a) == solution_key(b)


# ------------------------------------------------------------------ F3 com Gurobi

def brute_force_cvrp(inst):
    best = float("inf")
    custs = list(inst.customers)
    for labels in itertools.product(range(inst.K), repeat=inst.n):
        if labels[0] != 0:
            continue
        groups = [[c for c, l in zip(custs, labels) if l == k] for k in range(inst.K)]
        if any(not g for g in groups):
            continue
        if any(sum(inst.demands[v] for v in g) > inst.Q for g in groups):
            continue
        total = 0.0
        for g in groups:
            total += min(routes_cost(inst.cost, [list(p)]) for p in itertools.permutations(g))
        best = min(best, total)
    return best


@needs_gurobi
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_f3_matches_enumeration(tmp_path, seed):
    import solver
    inst = load_instance(random_instance_files(str(tmp_path), n=7, K=2, Q=60, seed=seed))
    f3 = build_f3(inst)
    f3.model.setParam("OutputFlag", 0)
    res = solver.optimize(f3.model, 60)
    assert res.status == "OPTIMAL"
    sol = solver.decode_values(f3, inst, f3.model.getAttr("X", f3.x_list))
    assert sol is not None and validate_routes(inst, sol.routes).ok
    assert abs(sol.cost - brute_force_cvrp(inst)) < 1e-6
    assert abs(res.obj_val - sol.cost) < 1e-6


@needs_gurobi
def test_single_customer_routes_cost_twice_depot_edge(tmp_path):
    import solver
    p = write_vrp(str(tmp_path / "S-n4-k3.vrp"), [(0, 0), (3, 4), (6, 8), (0, 10)], [0, 5, 5, 5], 5)
    inst = load_instance(p)
    f3 = build_f3(inst)
    f3.model.setParam("OutputFlag", 0)
    res = solver.optimize(f3.model, 30)
    sol = solver.decode_values(f3, inst, f3.model.getAttr("X", f3.x_list))
    assert res.status == "OPTIMAL"
    assert solution_key(sol.routes) == solution_key([[1], [2], [3]])
    assert sol.cost == pytest.approx(sum(2 * inst.cost[0][i] for i in (1, 2, 3)))


@needs_gurobi
def test_flow_balance_and_capacity(tmp_path):
    import solver
    inst = load_instance(random_instance_files(str(tmp_path), n=8, K=3, Q=50, seed=4))
    f3 = build_f3(inst)
    f3.model.setParam("OutputFlag", 0)
    solver.optimize(f3.model, 60)
    t = inst.n + 1
    for i in inst.customers:
        bal = sum(f3.f[(j, i)].X - f3.f[(i, j)].X for (j, i2) in f3.f if i2 == i)
        assert bal == pytest.approx(2 * inst.demands[i], abs=1e-5)
    assert sum(f3.f[(0, e[1])].X for e in f3.edges if e[0] == 0) == pytest.approx(inst.total_demand, abs=1e-5)
    for e in f3.edges:
        a, b = e
        assert f3.f[(a, b)].X + f3.f[(b, a)].X == pytest.approx(inst.Q * f3.x[e].X, abs=1e-5)
    assert all(f3.f[(i, t)].X == pytest.approx(0, abs=1e-6) for (i, tt) in f3.edges if tt == t)


# ------------------------------------------------------------------ quebra de simetria

def count_physical_solutions(inst):
    """Número de soluções físicas factíveis (rotas não orientadas, ordem irrelevante)."""
    keys = set()
    custs = list(inst.customers)
    for labels in itertools.product(range(inst.K), repeat=inst.n):
        groups = [[c for c, l in zip(custs, labels) if l == k] for k in range(inst.K)]
        if any(not g for g in groups) or any(sum(inst.demands[v] for v in g) > inst.Q for g in groups):
            continue
        for perms in itertools.product(*[itertools.permutations(g) for g in groups]):
            keys.add(solution_key([list(p) for p in perms]))
    return len(keys)


def _exhaustive_pool(inst, mode):
    import solver
    f3 = build_f3(inst, symmetry_breaking=mode)
    solver.apply_params(f3.model, {"OutputFlag": 0, "PoolSearchMode": 2, "PoolSolutions": 100000})
    res = solver.optimize(f3.model, 120)
    assert res.status == "OPTIMAL"
    ext = solver.extract_pool(f3, inst, max_distinct=10 ** 9)
    return res, ext


@needs_gurobi
@pytest.mark.parametrize("seed", [0, 5])
def test_orientation_symmetry_breaking_pool_is_one_to_one(tmp_path, seed):
    inst = load_instance(random_instance_files(str(tmp_path), n=5, K=2, Q=60, seed=seed))
    expected = count_physical_solutions(inst)
    res, ext = _exhaustive_pool(inst, "orientation")
    assert res.sol_count == expected            # uma representação por solução física
    assert ext.physical_duplicates == 0 and ext.decode_failures == 0 and ext.invalid == 0
    assert len(ext.solutions) == expected
    res0, ext0 = _exhaustive_pool(inst, "none")
    assert len(ext0.solutions) == expected      # mesmo conjunto físico sem a quebra...
    assert res0.sol_count > expected            # ...mas com representações repetidas
    assert abs(res.obj_val - res0.obj_val) < 1e-6


@needs_gurobi
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_f3_with_symmetry_breaking_matches_enumeration(tmp_path, seed):
    import solver
    inst = load_instance(random_instance_files(str(tmp_path), n=7, K=2, Q=60, seed=seed))
    f3 = build_f3(inst, symmetry_breaking="orientation")
    f3.model.setParam("OutputFlag", 0)
    res = solver.optimize(f3.model, 60)
    sol = solver.decode_values(f3, inst, f3.model.getAttr("X", f3.x_list))
    assert res.status == "OPTIMAL" and sol is not None
    assert abs(sol.cost - brute_force_cvrp(inst)) < 1e-6
    for r in sol.routes:  # orientação canônica: extremo ligado a 0 tem o menor índice
        x0 = [e[1] for e in f3.edges if e[0] == 0 and f3.x[e].X > 0.5]
        xt = [e[0] for e in f3.edges if e[1] == inst.n + 1 and f3.x[e].X > 0.5]
        a, b = r[0], r[-1]
        assert (a in x0 and b in xt) if a <= b else (b in x0 and a in xt)


@needs_gurobi
def test_symmetry_breaking_keeps_sstar_representable_in_subproblem(tmp_path):
    import random as _r
    import solver
    from neighborhoods import allowed_physical_edges
    from local_search import LocalSearch
    inst = load_instance(random_instance_files(str(tmp_path), n=14, K=3, Q=100, seed=8))
    from fisher_jaikumar import capacitated_repair
    routes = LocalSearch(inst).run(capacitated_repair(inst, [1, 2, 3]))
    best = routes_cost(inst.cost, routes)
    C = _r.Random(0).sample(list(inst.customers), 4)
    E, _ = allowed_physical_edges([routes], C)
    f3 = build_f3(inst, E, symmetry_breaking="orientation")
    f3.model.setParam("OutputFlag", 0)
    res = solver.optimize(f3.model, 60)
    assert res.status == "OPTIMAL" and res.obj_val <= best + 1e-6  # s* continua admissível
