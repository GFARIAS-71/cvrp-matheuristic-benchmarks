import os
import random
import sys

import pytest

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def write_vrp(path, coords, demands, Q, name=None, comment="synthetic", vehicles=None):
    name = name or os.path.splitext(os.path.basename(path))[0]
    with open(path, "w") as f:
        f.write(f"NAME : {name}\nCOMMENT : {comment}\nTYPE : CVRP\nDIMENSION : {len(coords)}\n")
        if vehicles is not None:
            f.write(f"VEHICLES : {vehicles}\n")
        f.write(f"EDGE_WEIGHT_TYPE : EUC_2D\nCAPACITY : {Q}\nNODE_COORD_SECTION\n")
        for i, (x, y) in enumerate(coords, 1):
            f.write(f"{i} {x} {y}\n")
        f.write("DEMAND_SECTION\n")
        for i, d in enumerate(demands, 1):
            f.write(f"{i} {d}\n")
        f.write("DEPOT_SECTION\n1\n-1\nEOF\n")
    return path


def write_sol(path, routes, cost):
    with open(path, "w") as f:
        for k, r in enumerate(routes, 1):
            f.write(f"Route #{k}: {' '.join(map(str, r))}\n")
        f.write(f"Cost {cost}\n")
    return path


def random_instance_files(tmp_path, n=12, K=3, Q=100, seed=0, name=None):
    r = random.Random(seed)
    coords = [(r.randint(0, 100), r.randint(0, 100)) for _ in range(n + 1)]
    while True:
        dem = [0] + [r.randint(5, 30) for _ in range(n)]
        if sum(dem) <= 0.9 * K * Q:
            break
    name = name or f"T-n{n + 1}-k{K}"
    return write_vrp(os.path.join(tmp_path, f"{name}.vrp"), coords, dem, Q, name=name)


@pytest.fixture
def small_instance(tmp_path):
    from instance_io import load_instance
    return load_instance(random_instance_files(str(tmp_path), n=12, K=3, seed=1))


def gurobi_ok():
    try:
        import gurobipy as gp
        m = gp.Model()
        m.dispose()
        return True
    except Exception:
        return False


needs_gurobi = pytest.mark.skipif(not gurobi_ok(), reason="gurobipy/licença indisponível")
