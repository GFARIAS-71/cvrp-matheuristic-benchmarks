import math
import os

import pytest

from conftest import random_instance_files, write_sol, write_vrp
from instance_io import InstanceError, load_instance


def test_euc2d_tsplib_rounding(tmp_path):
    p = write_vrp(str(tmp_path / "X-n3-k1.vrp"), [(0, 0), (1, 1), (3, 0)], [0, 1, 1], 10)
    inst = load_instance(p)
    assert inst.cost[0][1] == 1.0          # sqrt(2)=1.414 -> 1
    assert inst.cost[1][2] == 2.0          # sqrt(5)=2.236 -> 2
    raw = load_instance(p, rounding="none")
    assert math.isclose(raw.cost[0][1], math.sqrt(2))
    assert inst.cost[1][0] == inst.cost[0][1]


def test_k_from_name_and_sol_and_bks_recomputed(tmp_path):
    vrp = random_instance_files(str(tmp_path), n=6, K=2, seed=3, name="T-n7-k2")
    inst0 = load_instance(vrp)
    routes = [[1, 2, 3], [4, 5, 6]]
    if sum(inst0.demands[v] for v in routes[0]) > inst0.Q or sum(inst0.demands[v] for v in routes[1]) > inst0.Q:
        pytest.skip("rotas de teste inviáveis para esta semente")
    from decode_validate import routes_cost
    c = routes_cost(inst0.cost, routes)
    sol = write_sol(vrp[:-4] + ".sol", routes, int(c))
    inst = load_instance(vrp, sol)
    assert inst.K == 2 and inst.k_sources == {"NAME": 2, "SOL": 2}
    assert inst.bks == c and inst.bks_stated == int(c)
    assert inst.bks_proven_optimal == "unknown"


def test_k_inconsistency_flagged(tmp_path):
    vrp = random_instance_files(str(tmp_path), n=6, K=2, seed=3, name="T-n7-k3")
    with open(vrp) as f:
        txt = f.read().replace("COMMENT : synthetic", "COMMENT : No of trucks: 2")
    with open(vrp, "w") as f:
        f.write(txt)
    with pytest.raises(InstanceError, match="divergentes"):
        load_instance(vrp)
    inst = load_instance(vrp, strict=False)
    assert any("divergentes" in fl for fl in inst.flags)


def test_no_k_is_not_deduced(tmp_path):
    p = write_vrp(str(tmp_path / "noK.vrp"), [(0, 0), (1, 1), (3, 0)], [0, 1, 1], 10)
    with pytest.raises(InstanceError, match="determinar K"):
        load_instance(p)


def test_demand_above_capacity_rejected(tmp_path):
    p = write_vrp(str(tmp_path / "Y-n3-k2.vrp"), [(0, 0), (1, 1), (3, 0)], [0, 11, 1], 10)
    with pytest.raises(InstanceError, match="> Q"):
        load_instance(p)


def test_zero_demand_rejected(tmp_path):
    p = write_vrp(str(tmp_path / "Z-n3-k1.vrp"), [(0, 0), (1, 1), (3, 0)], [0, 0, 1], 10)
    with pytest.raises(InstanceError, match="estritamente positivas"):
        load_instance(p)


def test_sol_with_duplicate_customer_rejected(tmp_path):
    vrp = write_vrp(str(tmp_path / "W-n4-k2.vrp"), [(0, 0), (1, 1), (3, 0), (5, 5)], [0, 1, 1, 1], 10)
    sol = write_sol(str(tmp_path / "W-n4-k2.sol"), [[1, 2], [2, 3]], 10)
    with pytest.raises(InstanceError, match="duplicados"):
        load_instance(vrp, sol)


def test_hashes_recorded(small_instance):
    assert len(small_instance.vrp_sha256) == 64
    assert os.path.isabs(small_instance.vrp_path)
