"""Leitura e validação de instâncias VRPLIB (.vrp) e soluções de referência (.sol).

Convenções internas
-------------------
* Índice físico ``0`` é o depósito; clientes recebem índices ``1..n`` na ordem
  crescente do identificador original do arquivo ``.vrp``.
* ``cost[i][j]`` é a matriz física simétrica ``(n+1) x (n+1)``.
* A cópia artificial do depósito ``t = n + 1`` só existe na formulação F3
  (ver ``f3_model.py``); este módulo não a cria.

O leitor **não** deduz ``K = ceil(D/Q)``: ``K`` vem do campo ``VEHICLES``, do
comentário (``No of trucks``), do nome (``-k<K>``) ou da solução ``.sol``; as
fontes disponíveis são confrontadas e divergências são sinalizadas.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

EPS = 1e-6


class InstanceError(ValueError):
    """Inconsistência que impede o uso da instância no benchmark."""


@dataclass
class Instance:
    name: str
    n: int
    Q: float
    K: int
    demands: List[float]                  # demands[0] = 0 (depósito)
    cost: List[List[float]]               # matriz física (n+1)x(n+1)
    coords: Optional[List[Tuple[float, float]]]
    edge_weight_type: str
    rounding: str
    original_ids: List[int]               # índice interno -> id original no .vrp
    vrp_path: str = ""
    sol_path: Optional[str] = None
    vrp_sha256: str = ""
    sol_sha256: Optional[str] = None
    bks: Optional[float] = None           # custo recomputado da .sol (regra do experimento)
    bks_stated: Optional[float] = None    # custo declarado na .sol
    bks_routes: Optional[List[List[int]]] = None
    bks_proven_optimal: str = "unknown"   # "yes" | "no" | "unknown"
    k_sources: Dict[str, int] = field(default_factory=dict)
    comment: str = ""
    flags: List[str] = field(default_factory=list)

    @property
    def customers(self) -> range:
        return range(1, self.n + 1)

    @property
    def total_demand(self) -> float:
        return float(sum(self.demands[1:]))

    def metadata(self) -> dict:
        """Metadados registráveis (sem a matriz de custos)."""
        return {
            "name": self.name,
            "n": self.n,
            "Q": self.Q,
            "K": self.K,
            "total_demand": self.total_demand,
            "edge_weight_type": self.edge_weight_type,
            "rounding": self.rounding,
            "vrp_path": self.vrp_path,
            "sol_path": self.sol_path,
            "vrp_sha256": self.vrp_sha256,
            "sol_sha256": self.sol_sha256,
            "bks": self.bks,
            "bks_stated": self.bks_stated,
            "bks_proven_optimal": self.bks_proven_optimal,
            "k_sources": dict(self.k_sources),
            "flags": list(self.flags),
        }


# ---------------------------------------------------------------------------
# utilidades
# ---------------------------------------------------------------------------

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _num(tok: str) -> float:
    v = float(tok)
    return int(v) if v.is_integer() else v


def _nint(x: float) -> int:
    """Arredondamento TSPLIB: inteiro mais próximo (``(int)(x + 0.5)``)."""
    return int(math.floor(x + 0.5))


def _geo_coord(x: float) -> float:
    deg = int(x)
    minutes = x - deg
    return math.pi * (deg + 5.0 * minutes / 3.0) / 180.0


def _distance(a: Tuple[float, float], b: Tuple[float, float], ewt: str, rounding: str) -> float:
    dx, dy = a[0] - b[0], a[1] - b[1]
    if ewt == "EUC_2D":
        d = math.hypot(dx, dy)
        return float(_nint(d)) if rounding == "tsplib" else d
    if ewt == "CEIL_2D":
        d = math.hypot(dx, dy)
        return float(math.ceil(d - 1e-12)) if rounding == "tsplib" else d
    if ewt == "MAN_2D":
        d = abs(dx) + abs(dy)
        return float(_nint(d)) if rounding == "tsplib" else d
    if ewt == "MAX_2D":
        d = max(abs(dx), abs(dy))
        return float(_nint(d)) if rounding == "tsplib" else d
    if ewt == "ATT":
        r = math.sqrt((dx * dx + dy * dy) / 10.0)
        if rounding != "tsplib":
            return r
        t = _nint(r)
        return float(t + 1 if t < r else t)
    if ewt == "GEO":
        rrr = 6378.388
        la1, lo1 = _geo_coord(a[0]), _geo_coord(a[1])
        la2, lo2 = _geo_coord(b[0]), _geo_coord(b[1])
        q1 = math.cos(lo1 - lo2)
        q2 = math.cos(la1 - la2)
        q3 = math.cos(la1 + la2)
        d = rrr * math.acos(0.5 * ((1.0 + q1) * q2 - (1.0 - q1) * q3)) + 1.0
        return float(int(d)) if rounding == "tsplib" else d
    raise InstanceError(f"EDGE_WEIGHT_TYPE não suportado: {ewt}")


def _explicit_matrix(values: Sequence[float], dim: int, fmt: str) -> List[List[float]]:
    m = [[0.0] * dim for _ in range(dim)]
    it = iter(values)
    try:
        if fmt == "FULL_MATRIX":
            for i in range(dim):
                for j in range(dim):
                    m[i][j] = float(next(it))
        elif fmt in ("LOWER_ROW", "UPPER_COL"):
            for i in range(dim):
                for j in range(i):
                    m[i][j] = m[j][i] = float(next(it))
        elif fmt in ("LOWER_DIAG_ROW", "UPPER_DIAG_COL"):
            for i in range(dim):
                for j in range(i + 1):
                    m[i][j] = m[j][i] = float(next(it))
        elif fmt in ("UPPER_ROW", "LOWER_COL"):
            for i in range(dim):
                for j in range(i + 1, dim):
                    m[i][j] = m[j][i] = float(next(it))
        elif fmt in ("UPPER_DIAG_ROW", "LOWER_DIAG_COL"):
            for i in range(dim):
                for j in range(i, dim):
                    m[i][j] = m[j][i] = float(next(it))
        else:
            raise InstanceError(f"EDGE_WEIGHT_FORMAT não suportado: {fmt}")
    except StopIteration as exc:
        raise InstanceError("EDGE_WEIGHT_SECTION com menos valores que o esperado") from exc
    return m


# ---------------------------------------------------------------------------
# leitura do .vrp
# ---------------------------------------------------------------------------

_SECTIONS = {
    "NODE_COORD_SECTION", "DEMAND_SECTION", "DEPOT_SECTION",
    "EDGE_WEIGHT_SECTION", "DISPLAY_DATA_SECTION",
}


def parse_vrp_file(path: str) -> dict:
    """Leitura sintática do .vrp; devolve um dicionário bruto."""
    spec: Dict[str, str] = {}
    sections: Dict[str, List[str]] = {}
    current: Optional[str] = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            if line.upper() == "EOF":
                break
            key = line.split(":")[0].strip().upper() if ":" in line else line.split()[0].upper()
            if key in _SECTIONS:
                current = key
                sections.setdefault(current, [])
                rest = line[len(line.split()[0]):].strip(" :")
                if rest:
                    sections[current].append(rest)
                continue
            if ":" in line and not _looks_numeric(line):
                k, v = line.split(":", 1)
                spec[k.strip().upper()] = v.strip()
                current = None
                continue
            if current is None:
                raise InstanceError(f"Linha inesperada fora de seção em {path!r}: {line!r}")
            sections[current].append(line)
    return {"spec": spec, "sections": sections}


def _looks_numeric(line: str) -> bool:
    try:
        [float(t) for t in line.split()]
        return True
    except ValueError:
        return False


def parse_sol_file(path: str) -> Tuple[List[List[int]], Optional[float]]:
    """Leitura de uma solução CVRPLIB (``Route #k: ...`` e ``Cost X``)."""
    routes: List[List[int]] = []
    cost: Optional[float] = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            m = re.match(r"route\s*#?\s*\d+\s*:(.*)$", line, re.IGNORECASE)
            if m:
                routes.append([int(tok) for tok in m.group(1).split()])
                continue
            m = re.match(r"cost\s*:?\s*([-+0-9.eE]+)", line, re.IGNORECASE)
            if m:
                cost = float(m.group(1))
    return routes, cost


def route_cost(cost: List[List[float]], route: Sequence[int]) -> float:
    if not route:
        return 0.0
    c = cost[0][route[0]] + cost[route[-1]][0]
    for a, b in zip(route, route[1:]):
        c += cost[a][b]
    return c


def solution_cost(cost: List[List[float]], routes: Sequence[Sequence[int]]) -> float:
    return sum(route_cost(cost, r) for r in routes)


def load_instance(
    vrp_path: str,
    sol_path: Optional[str] = None,
    rounding: str = "tsplib",
    k_override: Optional[int] = None,
    bks_proven_optimal: str = "unknown",
    allow_zero_demand: bool = False,
    strict: bool = True,
) -> Instance:
    """Carrega e valida a instância.

    ``strict=True`` transforma inconsistências graves em ``InstanceError``;
    avisos ficam sempre em ``Instance.flags``.
    """
    if rounding not in ("tsplib", "none"):
        raise InstanceError("rounding deve ser 'tsplib' ou 'none'")
    raw = parse_vrp_file(vrp_path)
    spec, sec = raw["spec"], raw["sections"]
    flags: List[str] = []

    name = spec.get("NAME", os.path.splitext(os.path.basename(vrp_path))[0])
    ptype = spec.get("TYPE", "CVRP").upper()
    if ptype not in ("CVRP", "ACVRP"):
        flags.append(f"TYPE={ptype} (esperado CVRP)")
    if ptype == "ACVRP":
        raise InstanceError("Instâncias assimétricas não são suportadas (custos simétricos exigidos)")
    dim = int(float(spec["DIMENSION"]))
    Q = _num(spec["CAPACITY"])
    ewt = spec.get("EDGE_WEIGHT_TYPE", "EUC_2D").upper()

    # coordenadas
    coords_by_id: Dict[int, Tuple[float, float]] = {}
    for line in sec.get("NODE_COORD_SECTION", []):
        toks = line.split()
        coords_by_id[int(toks[0])] = (float(toks[1]), float(toks[2]))

    # demandas
    dem_by_id: Dict[int, float] = {}
    for line in sec.get("DEMAND_SECTION", []):
        toks = line.split()
        dem_by_id[int(toks[0])] = _num(toks[1])
    if len(dem_by_id) != dim:
        raise InstanceError(f"DEMAND_SECTION tem {len(dem_by_id)} entradas; DIMENSION={dim}")

    # depósito
    depots: List[int] = []
    for line in sec.get("DEPOT_SECTION", []):
        for tok in line.split():
            v = int(float(tok))
            if v == -1:
                break
            depots.append(v)
    if not depots:
        depots = [1]
        flags.append("DEPOT_SECTION ausente: depósito assumido como nó 1")
    if len(depots) != 1:
        raise InstanceError(f"Somente um depósito é suportado; encontrados {depots}")
    depot = depots[0]

    node_ids = sorted(dem_by_id)
    if node_ids != list(range(node_ids[0], node_ids[0] + dim)):
        flags.append("Identificadores de nós não consecutivos")
    customer_ids = [v for v in node_ids if v != depot]
    original_ids = [depot] + customer_ids
    n = len(customer_ids)
    demands = [float(dem_by_id[v]) for v in original_ids]
    if demands[0] != 0:
        flags.append(f"Demanda do depósito = {demands[0]} (ignorada, tratada como 0)")
        demands[0] = 0.0

    # custos
    coords: Optional[List[Tuple[float, float]]] = None
    if ewt == "EXPLICIT":
        fmt = spec.get("EDGE_WEIGHT_FORMAT", "FULL_MATRIX").upper()
        values = [float(t) for line in sec.get("EDGE_WEIGHT_SECTION", []) for t in line.split()]
        m = _explicit_matrix(values, dim, fmt)
        pos = {v: k for k, v in enumerate(node_ids)}
        cost = [[m[pos[a]][pos[b]] for b in original_ids] for a in original_ids]
        if coords_by_id:
            coords = [coords_by_id[v] for v in original_ids]
        for i in range(n + 1):
            for j in range(i + 1, n + 1):
                if abs(cost[i][j] - cost[j][i]) > EPS:
                    raise InstanceError("Matriz explícita assimétrica: custos simétricos são exigidos")
    else:
        if len(coords_by_id) != dim:
            raise InstanceError("NODE_COORD_SECTION incompleta")
        coords = [coords_by_id[v] for v in original_ids]
        cost = [[0.0 if i == j else _distance(coords[i], coords[j], ewt, rounding)
                 for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n + 1):
        cost[i][i] = 0.0

    # validação de demandas
    errors: List[str] = []
    for i in range(1, n + 1):
        if demands[i] > Q + EPS:
            errors.append(f"cliente {i} (id {original_ids[i]}) tem demanda {demands[i]} > Q={Q}")
        if demands[i] < 0:
            errors.append(f"cliente {i} tem demanda negativa")
        elif demands[i] <= 0 and not allow_zero_demand:
            errors.append(
                f"cliente {i} tem demanda nula: a F3 exige demandas estritamente positivas")

    # K
    comment = spec.get("COMMENT", "")
    k_sources: Dict[str, int] = {}
    if "VEHICLES" in spec:
        k_sources["VEHICLES"] = int(float(spec["VEHICLES"]))
    m = re.search(r"no\s+of\s+trucks\s*:\s*(\d+)", comment, re.IGNORECASE)
    if m:
        k_sources["COMMENT"] = int(m.group(1))
    m = re.search(r"-k(\d+)\b", name, re.IGNORECASE)
    if m:
        k_sources["NAME"] = int(m.group(1))

    # solução de referência
    sol_routes: Optional[List[List[int]]] = None
    sol_stated: Optional[float] = None
    sol_sha = None
    if sol_path:
        sol_sha = sha256_file(sol_path)
        raw_routes, sol_stated = parse_sol_file(sol_path)
        if depot != node_ids[0]:
            flags.append("Depósito não é o primeiro nó: numeração da .sol assumida como índices internos")
        sol_routes = [list(r) for r in raw_routes if r]
        k_sources["SOL"] = len(sol_routes)

    if k_override is not None:
        K = int(k_override)
        k_sources["OVERRIDE"] = K
    elif k_sources:
        distinct = sorted(set(k_sources.values()))
        if len(distinct) > 1:
            errors.append(f"Fontes de K divergentes: {k_sources}")
        K = (k_sources.get("VEHICLES") or k_sources.get("COMMENT")
             or k_sources.get("NAME") or k_sources.get("SOL"))
    else:
        raise InstanceError("Não foi possível determinar K (sem VEHICLES, COMMENT, NAME ou .sol)")
    if "SOL" in k_sources and k_sources["SOL"] != K:
        errors.append(f"A .sol tem {k_sources['SOL']} rotas não vazias, mas K={K}")
    if K < 1 or K > n:
        errors.append(f"K={K} incompatível com n={n}")
    if K * Q + EPS < sum(demands):
        errors.append(f"K*Q={K * Q} < demanda total={sum(demands)}")

    inst = Instance(
        name=name, n=n, Q=Q, K=K, demands=demands, cost=cost, coords=coords,
        edge_weight_type=ewt, rounding=rounding, original_ids=original_ids,
        vrp_path=os.path.abspath(vrp_path),
        sol_path=os.path.abspath(sol_path) if sol_path else None,
        vrp_sha256=sha256_file(vrp_path), sol_sha256=sol_sha,
        bks_stated=sol_stated, bks_routes=sol_routes,
        bks_proven_optimal=bks_proven_optimal, k_sources=k_sources, comment=comment,
    )

    if sol_routes is not None:
        from decode_validate import validate_routes  # import local evita ciclo
        rep = validate_routes(inst, sol_routes)
        if not rep.ok:
            errors.append("Solução .sol inválida: " + "; ".join(rep.errors))
        inst.bks = rep.cost
        if sol_stated is not None and abs(rep.cost - sol_stated) > 1e-4 * max(1.0, abs(sol_stated)):
            flags.append(
                f"Custo recomputado da .sol ({rep.cost}) difere do declarado ({sol_stated}) "
                f"com rounding={rounding}")
    if re.search(r"optimal", comment, re.IGNORECASE) and bks_proven_optimal == "unknown":
        flags.append("COMMENT menciona 'optimal'; prova de otimalidade não assumida sem evidência")

    inst.flags = flags + [f"ERRO: {e}" for e in errors]
    if errors and strict:
        raise InstanceError(f"{name}: " + " | ".join(errors))
    return inst


def find_instance_files(directory: str) -> List[Tuple[str, Optional[str]]]:
    """Lista pares (.vrp, .sol|None) em ordem alfabética."""
    pairs = []
    for fname in sorted(os.listdir(directory)):
        if fname.lower().endswith(".vrp"):
            base = os.path.join(directory, fname[:-4])
            sol = base + ".sol"
            pairs.append((base + ".vrp", sol if os.path.exists(sol) else None))
    return pairs
