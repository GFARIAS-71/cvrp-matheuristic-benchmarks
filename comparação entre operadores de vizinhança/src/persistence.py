"""Persistência: ``progress.csv``, ``iterations.csv``, ``results.csv`` e ``checkpoint.json``.

Protocolo de escrita de cada confirmação (``RunStore.commit``):

1. o chamador valida a iteração/solução;
2. ``checkpoint.json`` é gravado em arquivo temporário, sincronizado (fsync) e
   renomeado atomicamente (``os.replace``); ele contém os registros CSV da
   confirmação em ``last_records``;
3. os registros são acrescentados de modo idempotente aos CSVs (chave
   ``event_id`` em ``progress.csv`` e ``iteration`` em ``iterations.csv``).

Na retomada, ``RunStore.reconcile`` remove somente a cauda CSV incompleta,
descarta duplicatas e reacrescenta os registros de ``last_records`` ausentes.
``results.csv`` é reescrito atomicamente (uma linha por ``run_id``).
Um único escritor por diretório é pressuposto.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
from typing import Dict, Iterable, List, Optional

CHECKPOINT_VERSION = 1

PROGRESS_FIELDS = [
    "event_id", "run_id", "event_type", "method", "iteration", "elapsed_global_s",
    "elapsed_fj_s", "elapsed_current_optimize_s", "best_cost", "candidate_cost",
    "best_bound", "mip_gap", "solver_status", "kappa", "message",
]

ITERATION_FIELDS = [
    "run_id", "instance_id", "method", "seed", "iteration",
    "elapsed_start_s", "elapsed_end_s",
    "kappa_before", "kappa_after", "seed_customer", "free_customer_count", "selected_route_count",
    "boundary_count", "allowed_edge_count", "binary_var_count", "flow_var_count",
    "subgraph_build_s", "model_build_s", "optimize_s", "postprocess_s", "local_search_s",
    "persistence_s",
    "solver_status", "sol_count", "subproblem_obj", "subproblem_bound", "subproblem_mip_gap",
    "best_cost_before", "best_cost_after", "improved", "gap_bks_pct", "reached_bks",
    "pool_distinct_count", "pool_physical_duplicates", "refined_distinct_count", "S_size",
    "checkpoint_version", "resumed", "restart_count",
]

RESULT_FIELDS = [
    "run_id", "instance_id", "method", "seed", "config_hash", "status", "stop_reason",
    "feasible", "best_cost", "cost_validated", "routes_json", "n", "K", "Q",
    "bks", "bks_proven_optimal", "gap_bks_pct", "reached_bks", "improved_bks",
    "time_to_bks_s", "time_to_first_feasible_s", "initial_cost", "initial_solution_hash",
    "total_time_s", "fj_time_s", "model_build_time_s", "solver_time_s", "local_search_time_s",
    "iterations", "subproblems", "restart_count", "resume_uncertainty_s",
    "full_obj_bound", "full_mip_gap", "full_solver_status",
    "vrp_sha256", "sol_sha256", "instance_flags",
    "python_version", "gurobi_version", "platform", "cpu", "ram_gb", "gurobi_params_json",
    "finished_at",
]


def _fsync_dir(path: str) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_text(path: str, text: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=os.path.basename(path), dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(20):  # no Windows, antivírus/indexador pode reter o arquivo
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                import time
                time.sleep(0.05 * (attempt + 1))
        _fsync_dir(d)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return repr(round(v, 9))
    if isinstance(v, (list, dict)):
        return json.dumps(v, separators=(",", ":"))
    return str(v)


class CsvLog:
    """CSV com cabeçalho fixo e acréscimo idempotente por chave."""

    def __init__(self, path: str, fields: List[str], key: str):
        self.path = path
        self.fields = fields
        self.key = key
        self.keys: set = set()
        self.repair()

    def repair(self) -> int:
        """Remove cauda incompleta e duplicatas; devolve o número de linhas descartadas."""
        if not os.path.exists(self.path) or os.path.getsize(self.path) == 0:
            atomic_write_text(self.path, self._header_text())
            self.keys = set()
            return 0
        with open(self.path, "rb") as fh:
            data = fh.read()
        dropped = 0
        if not data.endswith(b"\n"):
            cut = data.rfind(b"\n")
            data = data[:cut + 1] if cut >= 0 else b""
            dropped += 1
        text = data.decode("utf-8", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or rows[0] != self.fields:
            raise RuntimeError(f"Cabeçalho inesperado em {self.path}")
        clean, keys = [], set()
        kidx = self.fields.index(self.key)
        for r in rows[1:]:
            if len(r) != len(self.fields) or r[kidx] in keys:
                dropped += 1
                continue
            keys.add(r[kidx])
            clean.append(r)
        if dropped:
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(self.fields)
            w.writerows(clean)
            atomic_write_text(self.path, buf.getvalue())
        self.keys = keys
        return dropped

    def _header_text(self) -> str:
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerow(self.fields)
        return buf.getvalue()

    def append(self, rows: Iterable[Dict]) -> int:
        new = []
        for row in rows:
            k = _fmt(row.get(self.key))
            if k in self.keys:
                continue
            self.keys.add(k)
            new.append([_fmt(row.get(f)) for f in self.fields])
        if not new:
            return 0
        with open(self.path, "a", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerows(new)
            fh.flush()
            os.fsync(fh.fileno())
        return len(new)

    def read(self) -> List[Dict[str, str]]:
        with open(self.path, "r", encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))


class WriterLock:
    """Garante um único escritor por diretório (lock do SO, liberado se o processo morrer)."""

    def __init__(self, path: str):
        self.path = path
        self.fh = None

    def acquire(self) -> None:
        self.fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.fh.close()
            self.fh = None
            raise RuntimeError(f"Outro processo já está escrevendo em {os.path.dirname(self.path)}") from exc

    def release(self) -> None:
        if self.fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.fh.close()
        self.fh = None


class RunStore:
    def __init__(self, run_dir: str, run_id: str):
        os.makedirs(run_dir, exist_ok=True)
        self.run_dir = run_dir
        self.run_id = run_id
        self.lock = WriterLock(os.path.join(run_dir, ".writer.lock"))
        self.lock.acquire()
        self.ckpt_path = os.path.join(run_dir, "checkpoint.json")
        self.results_path = os.path.join(run_dir, "results.csv")
        self.progress = CsvLog(os.path.join(run_dir, "progress.csv"), PROGRESS_FIELDS, "event_id")
        self.iterations = CsvLog(os.path.join(run_dir, "iterations.csv"), ITERATION_FIELDS, "iteration")

    def close(self) -> None:
        self.lock.release()

    # ----------------------------------------------------------- checkpoint
    def load_checkpoint(self) -> Optional[Dict]:
        if not os.path.exists(self.ckpt_path):
            return None
        with open(self.ckpt_path, "r", encoding="utf-8") as fh:
            st = json.load(fh)
        if st.get("format_version") != CHECKPOINT_VERSION:
            raise RuntimeError(f"Versão de checkpoint incompatível em {self.ckpt_path}")
        if st.get("run_id") != self.run_id:
            raise RuntimeError(f"checkpoint pertence a outro run_id: {st.get('run_id')}")
        return st

    def write_checkpoint(self, state: Dict) -> None:
        state["format_version"] = CHECKPOINT_VERSION
        state["checkpoint_seq"] = int(state.get("checkpoint_seq", 0)) + 1
        atomic_write_text(self.ckpt_path, json.dumps(state, separators=(",", ":"), default=_json_default))

    def commit(self, state: Dict, progress_rows: Iterable[Dict] = (),
               iteration_rows: Iterable[Dict] = ()) -> None:
        """Checkpoint atômico seguido de acréscimo idempotente aos CSVs."""
        progress_rows, iteration_rows = list(progress_rows), list(iteration_rows)
        state["last_records"] = {"progress": progress_rows, "iterations": iteration_rows}
        self.write_checkpoint(state)
        if iteration_rows:
            self.iterations.append(iteration_rows)
        if progress_rows:
            self.progress.append(progress_rows)

    def reconcile(self, state: Dict) -> Dict[str, int]:
        """Após retomada: repara CSVs e reconstrói os registros confirmados ausentes."""
        info = {"progress_dropped": self.progress.repair(), "iterations_dropped": self.iterations.repair()}
        last = state.get("last_records") or {}
        info["iterations_rebuilt"] = self.iterations.append(last.get("iterations", []))
        info["progress_rebuilt"] = self.progress.append(last.get("progress", []))
        return info

    # ------------------------------------------------------------ resultado
    def write_result(self, row: Dict) -> None:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(RESULT_FIELDS)
        w.writerow([_fmt(row.get(f)) for f in RESULT_FIELDS])
        atomic_write_text(self.results_path, buf.getvalue())

    def has_result(self) -> bool:
        if not os.path.exists(self.results_path):
            return False
        with open(self.results_path, "r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        return any(r.get("run_id") == self.run_id for r in rows)


def _json_default(o):
    try:
        import numpy as np
        if isinstance(o, np.integer):
            return int(o)
        if isinstance(o, np.floating):
            return float(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
    except ImportError:
        pass
    raise TypeError(f"Objeto não serializável: {type(o)}")
