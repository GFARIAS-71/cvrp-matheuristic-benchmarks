import csv
import json
import os

import pytest

from conftest import needs_gurobi, random_instance_files, write_sol
from persistence import PROGRESS_FIELDS, CsvLog, RunStore


# ------------------------------------------------------------------ persistência

def test_csv_tail_repair_and_idempotent_append(tmp_path):
    p = str(tmp_path / "progress.csv")
    log = CsvLog(p, PROGRESS_FIELDS, "event_id")
    log.append([{"event_id": "00000001", "event_type": "INIT"}, {"event_id": "00000002", "event_type": "X"}])
    log.append([{"event_id": "00000002", "event_type": "X"}])  # duplicata ignorada
    with open(p, "a") as f:
        f.write("00000003,run,HEART")  # cauda incompleta (sem \n)
    log2 = CsvLog(p, PROGRESS_FIELDS, "event_id")
    rows = log2.read()
    assert [r["event_id"] for r in rows] == ["00000001", "00000002"]


def test_reconcile_rebuilds_last_records(tmp_path):
    store = RunStore(str(tmp_path / "run"), "rid")
    st = {"run_id": "rid"}
    store.commit(st, [{"event_id": "00000001", "run_id": "rid", "event_type": "INIT"}])
    # simula queda depois do checkpoint e antes do CSV
    st["last_records"] = {"progress": [{"event_id": "00000002", "run_id": "rid", "event_type": "ITERATION_COMMITTED"}],
                          "iterations": [{"run_id": "rid", "iteration": 1}]}
    store.write_checkpoint(st)
    store.close()
    store2 = RunStore(str(tmp_path / "run"), "rid")
    st2 = store2.load_checkpoint()
    info = store2.reconcile(st2)
    assert info["progress_rebuilt"] == 1 and info["iterations_rebuilt"] == 1
    assert store2.reconcile(st2)["progress_rebuilt"] == 0  # idempotente
    store2.close()


def test_single_writer_lock(tmp_path):
    a = RunStore(str(tmp_path / "run"), "rid")
    with pytest.raises(RuntimeError, match="Outro processo"):
        RunStore(str(tmp_path / "run"), "rid")
    a.close()
    RunStore(str(tmp_path / "run"), "rid").close()


# ------------------------------------------------------------------ runner

def _cfg(tmp_path, budget):
    from runner import load_config
    cfg = load_config(None)
    cfg["budgets"]["global_s"] = budget
    cfg["persistence"]["heartbeat_interval_s"] = 1.0
    cfg["neighborhood"]["clq_cad_kappa_max"] = 10
    return cfg


@needs_gurobi
@pytest.mark.parametrize("method", ["CLQ", "CAD", "ROT"])
def test_bks_does_not_stop_matheuristic(tmp_path, method):
    from runner import Run, system_info
    vrp = random_instance_files(str(tmp_path), n=15, K=3, Q=100, seed=6)
    from instance_io import load_instance
    inst = load_instance(vrp)
    # BKS propositalmente ruim: é atingido logo na inicialização
    custs = list(inst.customers)
    from fisher_jaikumar import capacitated_repair
    routes = [cl for cl in capacitated_repair(inst, custs[:3])]
    from decode_validate import routes_cost
    sol = write_sol(vrp[:-4] + ".sol", routes, int(routes_cost(inst.cost, routes)))
    cfg = _cfg(tmp_path, 6.0)
    run = Run(cfg, vrp, sol, method, 1, str(tmp_path / "res"), system_info(), verbose=False)
    row = run.execute()
    assert row["stop_reason"] == "TIME_BUDGET_EXHAUSTED"
    assert row["total_time_s"] >= 6.0
    assert row["reached_bks"] and row["time_to_bks_s"] is not None
    with open(os.path.join(run.run_dir, "progress.csv")) as f:
        ev = [r["event_type"] for r in csv.DictReader(f)]
    assert ev.count("TARGET_REACHED") == 1
    assert ev.index("TARGET_REACHED") < len(ev) - 2 and "ITERATION_COMMITTED" in ev[ev.index("TARGET_REACHED"):]
    # retomada de execução concluída não repete nada
    again = Run(cfg, vrp, sol, method, 1, str(tmp_path / "res"), system_info(), verbose=False).execute()
    assert again["run_id"] == row["run_id"]


@needs_gurobi
def test_full_and_matheuristics_same_initial_solution(tmp_path):
    from runner import Run, system_info
    vrp = random_instance_files(str(tmp_path), n=14, K=3, Q=100, seed=9)
    cfg = _cfg(tmp_path, 3.0)
    hashes = set()
    for m in ("CLQ", "CAD", "ROT"):
        row = Run(cfg, vrp, None, m, 2, str(tmp_path / "res"), system_info(), verbose=False).execute()
        hashes.add(row["initial_solution_hash"])
        assert row["full_mip_gap"] is None and row["full_obj_bound"] is None
    assert len(hashes) == 1
    row = Run(cfg, vrp, None, "FULL", 2, str(tmp_path / "res"), system_info(), verbose=False).execute()
    assert row["feasible"] and row["full_solver_status"] in ("OPTIMAL", "TIME_LIMIT")


@needs_gurobi
def test_resume_does_not_reset_clock(tmp_path):
    from runner import Run, system_info
    vrp = random_instance_files(str(tmp_path), n=14, K=3, Q=100, seed=9)
    cfg = _cfg(tmp_path, 4.0)
    run = Run(cfg, vrp, None, "CLQ", 3, str(tmp_path / "res"), system_info(), verbose=False)
    run.execute()
    ck = os.path.join(run.run_dir, "checkpoint.json")
    with open(ck) as f:
        st = json.load(f)
    # simula uma execução que caiu no meio: reabre o estado como "em andamento"
    st["status"], st["stage"], st["final"] = "running", "SEARCH", None
    st["clocks"]["global_s"] = 2.5
    with open(ck, "w") as f:
        json.dump(st, f)
    os.remove(os.path.join(run.run_dir, "results.csv"))
    row = Run(cfg, vrp, None, "CLQ", 3, str(tmp_path / "res"), system_info(), verbose=False).execute()
    assert row["restart_count"] == 1
    assert row["resume_uncertainty_s"] == pytest.approx(1.0)
    assert 4.0 <= row["total_time_s"] < 4.0 + 2.0  # 2.5 + 1.0 de penalidade + restante
    with open(os.path.join(run.run_dir, "iterations.csv")) as f:
        its = [int(r["iteration"]) for r in csv.DictReader(f)]
    assert its == sorted(set(its))
