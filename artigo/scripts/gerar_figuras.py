"""Gera as figuras (PDF vetorial) e imprime os números das tabelas do artigo.

Lê apenas os dados versionados no repositório:

* comparação entre formulações/resultados/resultados.csv e logs/*.log
* comparação entre operadores de vizinhança/resultados_f3_reinicio/real/*/{results,progress,iterations}.csv

Uso, a partir da raiz do repositório ou de qualquer pasta:

    python artigo/scripts/gerar_figuras.py

As figuras são gravadas em artigo/figuras/. As tabelas são impressas na saída
padrão, já em sintaxe LaTeX, para conferência com o texto das seções.
"""
from __future__ import annotations

import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

RAIZ = Path(__file__).resolve().parents[2]
DIR_FORM = RAIZ / "comparação entre formulações"
DIR_OPER = RAIZ / "comparação entre operadores de vizinhança" / "resultados_f3_reinicio" / "real"
DIR_FIG = RAIZ / "artigo" / "figuras"

# Paleta categórica em ordem fixa (cada método mantém sempre a mesma cor).
CORES = {
    "F1": "#257de0", "F2": "#f47230", "F3": "#00b894", "F4": "#f2a600", "F5": "#ee7fac",
    "CLQ": "#257de0", "CAD": "#f47230", "ROT": "#00b894",
}
MARCADORES = {"F1": "o", "F2": "s", "F3": "^", "F4": "D", "F5": "v",
              "CLQ": "o", "CAD": "s", "ROT": "^"}
EXATOS = ["F1", "F2", "F3", "F4", "F5"]
OPERADORES = ["CLQ", "CAD", "ROT"]
TEXTO = "#191919"
TEXTO_2 = "#666666"

plt.rcParams.update({
    "font.family": "serif",
    "font.size": 8,
    "axes.titlesize": 8,
    "axes.labelsize": 8,
    "legend.fontsize": 7,
    "xtick.labelsize": 7,
    "ytick.labelsize": 7,
    "axes.edgecolor": TEXTO_2,
    "axes.labelcolor": TEXTO,
    "xtick.color": TEXTO_2,
    "ytick.color": TEXTO_2,
    "axes.grid": True,
    "grid.color": "#e6e6e6",
    "grid.linewidth": 0.5,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "lines.linewidth": 1.2,
    "lines.markersize": 4,
    "legend.frameon": False,
    "pdf.fonttype": 42,
})


def eixo_n(eixo, log=True):
    """Eixo x em número de clientes com marcas legíveis."""
    if log:
        eixo.set_xscale("log")
    eixo.set_xticks([12, 25, 50, 100, 200])
    eixo.xaxis.set_major_formatter(matplotlib.ticker.ScalarFormatter())
    eixo.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    eixo.set_xlabel("Número de clientes $n$")


def salvar(fig, nome: str) -> None:
    DIR_FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(DIR_FIG / f"{nome}.pdf", bbox_inches="tight")
    plt.close(fig)
    print(f"[figura] {nome}.pdf")


def fmt(x, casas=0):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "--"
    return f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------------------
# Estudo 1: formulações
# ---------------------------------------------------------------------------

def carregar_formulacoes() -> pd.DataFrame:
    d = pd.read_csv(DIR_FORM / "resultados" / "resultados.csv")
    return d.sort_values(["n", "metodo"]).reset_index(drop=True)


def ler_log_gurobi(caminho: Path) -> pd.DataFrame:
    """Extrai (tempo, incumbente, limitante) das linhas da árvore de B&B."""
    linhas = []
    dentro = False
    for linha in caminho.read_text(errors="ignore").splitlines():
        if "Expl Unexpl" in linha:
            dentro = True
            continue
        if not dentro:
            continue
        if linha.startswith(("Cutting planes", "Explored", "Optimal", "Time limit", "Solve interrupted")):
            break
        tokens = linha.split()
        if len(tokens) < 6 or not re.fullmatch(r"\d+s", tokens[-1]):
            continue
        tempo = float(tokens[-1][:-1])
        inc, bd = tokens[-5], tokens[-4]
        try:
            bd = float(bd)
        except ValueError:
            continue
        try:
            inc = float(inc)
        except ValueError:
            inc = np.nan
        linhas.append((tempo, inc, bd))
    return pd.DataFrame(linhas, columns=["tempo", "ub", "lb"])


def fig_tamanho(d: pd.DataFrame) -> None:
    fig, eixos = plt.subplots(1, 2, figsize=(6.2, 2.4))
    for eixo, col, titulo in zip(eixos, ["num_vars", "num_constrs"], ["Variáveis", "Restrições"]):
        for m in EXATOS:
            s = d[(d.metodo == m) & d[col].notna()]
            eixo.plot(s.n, s[col], marker=MARCADORES[m], color=CORES[m], label=m)
        eixo_n(eixo)
        eixo.set_yscale("log")
        eixo.set_title(titulo, loc="left")
    eixos[0].legend(ncol=1, loc="upper left")
    eixos[1].text(0.98, 0.02, "F5: restrições iniciais + cortes", transform=eixos[1].transAxes,
                  ha="right", va="bottom", fontsize=6, color=TEXTO_2)
    salvar(fig, "tamanho_modelos")


def fig_tempo_gap(d: pd.DataFrame) -> None:
    fig, eixos = plt.subplots(1, 2, figsize=(6.2, 2.5))
    eixo = eixos[0]
    for m in EXATOS:
        s = d[(d.metodo == m) & d.runtime.notna()]
        otimo = s[s.status == "OPTIMAL"]
        resto = s[s.status != "OPTIMAL"]
        eixo.plot(s.n, s.runtime, color=CORES[m], linewidth=0.8, alpha=0.6)
        eixo.scatter(otimo.n, otimo.runtime, marker=MARCADORES[m], color=CORES[m], s=16, zorder=3, label=m)
        eixo.scatter(resto.n, resto.runtime, marker=MARCADORES[m], facecolors="white",
                     edgecolors=CORES[m], s=16, zorder=3, linewidths=0.9)
    eixo.axhline(3600, color=TEXTO_2, linewidth=0.6, linestyle="--")
    eixo.set_yscale("log")
    eixo_n(eixo)
    eixo.set_title("Tempo de otimização (s)", loc="left")
    eixo.legend(loc="lower right", ncol=2)

    eixo = eixos[1]
    for m in EXATOS:
        s = d[(d.metodo == m) & d.mip_gap.notna()]
        eixo.plot(s.n, 100 * s.mip_gap, marker=MARCADORES[m], color=CORES[m], label=m)
    eixo_n(eixo)
    eixo.set_title("Gap de otimalidade final (%)", loc="left")
    eixo.set_ylim(-3, 103)
    salvar(fig, "tempo_gap")


def fig_evolucao(instancias=("E-n76-k7", "M-n121-k7")) -> None:
    fig, eixos = plt.subplots(1, len(instancias), figsize=(6.2, 2.5))
    d = carregar_formulacoes()
    for eixo, inst in zip(eixos, instancias):
        bks = float(d[d.instancia == inst].bks.iloc[0])
        for m in ["F1", "F2", "F3"]:
            log = ler_log_gurobi(DIR_FORM / "logs" / f"{m}_{inst}.log")
            if log.empty:
                continue
            log = log.groupby("tempo", as_index=False).agg(ub=("ub", "min"), lb=("lb", "max"))
            log["ub"] = log.ub.cummin()
            log["lb"] = log.lb.cummax()
            t = log.tempo.clip(lower=1)
            eixo.step(t, log.ub, where="post", color=CORES[m], label=f"{m} (ub)")
            eixo.step(t, log.lb, where="post", color=CORES[m], linestyle=":", label=f"{m} (lb)")
        eixo.axhline(bks, color=TEXTO, linewidth=0.7, linestyle="--")
        eixo.text(1.1, bks, " BKS", va="bottom", fontsize=6, color=TEXTO)
        eixo.set_xscale("log")
        eixo.set_xlim(1, 3700)
        eixo.set_ylim(bks * 0.85, bks * 1.12)
        eixo.set_xlabel("Tempo (s)")
        eixo.set_title(inst, loc="left")
    handles, labels = eixos[0].get_legend_handles_labels()
    fig.legend(handles, labels, ncol=6, loc="lower center", bbox_to_anchor=(0.5, -0.13), fontsize=6)
    salvar(fig, "evolucao_limitantes")


def tabelas_formulacoes(d: pd.DataFrame) -> None:
    print("\n% --- Tabela: resultados das formulações (status / ub / gap / tempo) ---")
    for inst, g in d.groupby("instancia", sort=False):
        celulas = []
        for m in EXATOS + ["F6", "F7"]:
            r = g[g.metodo == m]
            if r.empty:
                celulas.append("--")
                continue
            r = r.iloc[0]
            if r.status == "OPTIMAL":
                celulas.append(f"{fmt(r.ub)}$^*$ ({fmt(r.runtime, 1 if r.runtime < 10 else 0)} s)")
            elif r.status in ("TIME_LIMIT", "HEURISTIC_OK"):
                extra = f" [{fmt(100 * r.mip_gap, 1)}\\%]" if r.status == "TIME_LIMIT" else ""
                celulas.append(f"{fmt(r.ub)}{extra}")
            else:
                celulas.append({"NO_SOLUTION": "s.s.", "ERROR": "mem.", "NOT_BUILT": "n.c.",
                                "HEURISTIC_K_INFEASIBLE": "inv."}.get(r.status, r.status))
        print(f"{inst} & {int(g.n.iloc[0])} & {fmt(g.bks.iloc[0])} & " + " & ".join(celulas) + " \\\\")

    print("\n% --- Tabela: relaxação linear no nó raiz ---")
    for inst, g in d.groupby("instancia", sort=False):
        vals = [g[g.metodo == m].lp_bound.iloc[0] if not g[g.metodo == m].empty else np.nan for m in EXATOS]
        print(f"{inst} & {fmt(g.bks.iloc[0])} & " + " & ".join(fmt(v, 1) for v in vals) + " \\\\")


# ---------------------------------------------------------------------------
# Estudo 2: FULL × CLQ/CAD/ROT
# ---------------------------------------------------------------------------

def carregar_operadores():
    res, prog, its = [], [], []
    for pasta in sorted(DIR_OPER.iterdir()):
        if not (pasta / "results.csv").exists():
            continue
        r = pd.read_csv(pasta / "results.csv")
        res.append(r)
        p = pd.read_csv(pasta / "progress.csv")
        p["instance_id"] = r.instance_id.iloc[0]
        p["method"] = r.method.iloc[0]
        prog.append(p)
        i = pd.read_csv(pasta / "iterations.csv")
        if len(i):
            its.append(i)
    return pd.concat(res, ignore_index=True), pd.concat(prog, ignore_index=True), pd.concat(its, ignore_index=True)


def fig_convergencia(res, prog) -> None:
    instancias = sorted(res.instance_id.unique())
    fig, eixos = plt.subplots(1, len(instancias), figsize=(6.2, 2.4), sharey=True)
    for eixo, inst in zip(eixos, instancias):
        bks = float(res[res.instance_id == inst].bks_original.iloc[0])
        for m in OPERADORES:
            p = prog[(prog.instance_id == inst) & (prog.method == m) & (prog.event_type == "INCUMBENT_FOUND")]
            p = p.sort_values("elapsed_active_s")
            gap = 100 * (p.best_cost.cummin() - bks) / bks
            t = list(p.elapsed_active_s) + [3600]
            g = list(gap) + [gap.iloc[-1]]
            eixo.step(t, g, where="post", color=CORES[m], label=m)
        eixo.set_xlim(0, 3600)
        eixo.set_xticks([0, 1200, 2400, 3600])
        eixo.set_xlabel("Tempo ativo (s)")
        eixo.set_title(inst, loc="left")
    eixos[0].set_ylabel("Desvio ao BKS (%)")
    eixos[0].set_ylim(0, None)
    eixos[-1].legend(loc="upper right")
    salvar(fig, "convergencia_operadores")


def fig_kappa(its) -> None:
    instancias = sorted(its.instance_id.unique())
    fig, eixos = plt.subplots(2, len(instancias), figsize=(6.2, 3.6), sharex=True)
    for j, inst in enumerate(instancias):
        for m in OPERADORES:
            s = its[(its.instance_id == inst) & (its.method == m)].sort_values("elapsed_start_s")
            eixo = eixos[1, j] if m == "ROT" else eixos[0, j]
            eixo.step(s.elapsed_start_s, s.kappa_before, where="post", color=CORES[m], label=m)
        eixos[0, j].set_title(inst, loc="left")
        eixos[1, j].set_xlabel("Tempo ativo (s)")
        eixos[1, j].set_xticks([0, 1200, 2400, 3600])
        eixos[1, j].set_ylim(0, 8)
    eixos[0, 0].set_ylabel("$\\kappa$ (clientes)")
    eixos[1, 0].set_ylabel("$\\kappa$ (rotas)")
    eixos[0, -1].legend(loc="lower right")
    eixos[1, -1].legend(loc="upper right")
    salvar(fig, "kappa_operadores")


def tabelas_operadores(res, its) -> None:
    print("\n% --- Tabela: FULL × operadores (custo final e desvio ao BKS) ---")
    for inst, g in res.groupby("instance_id"):
        bks = g.bks_original.iloc[0]
        it = its[its.instance_id == inst]
        fj = it.sort_values("iteration").groupby("method").best_before.first().iloc[0]
        full = g[g.method == "FULL"].iloc[0]
        cel = [f"{fmt(full.global_bound)}"]
        for m in OPERADORES:
            r = g[g.method == m].iloc[0]
            cel.append(f"{fmt(r.best_cost)} ({fmt(r.gap_bks_pct, 2)})")
        print(f"{inst} & {fmt(bks)} & {fmt(fj)} ({fmt(100 * (fj - bks) / bks, 2)}) & " + " & ".join(cel) + " \\\\")
    print("% média do desvio:", {m: round(res[res.method == m].gap_bks_pct.mean(), 2) for m in OPERADORES})

    print("\n% --- Tabela: estatísticas das iterações ---")
    for (inst, m), s in its.groupby(["instance_id", "method"]):
        print(f"{inst} & {m} & {len(s)} & {int(s.improved.sum())} & "
              f"{fmt(100 * (s.solver_status == 9).mean(), 0)} & {fmt(s.free_customer_count.mean(), 1)} & "
              f"{fmt(s.extended_edges.mean(), 0)} & {int(s.kappa_before.min())}--{int(s.kappa_before.max())} \\\\")


def main() -> None:
    d = carregar_formulacoes()
    fig_tamanho(d)
    fig_tempo_gap(d)
    fig_evolucao()
    tabelas_formulacoes(d)
    res, prog, its = carregar_operadores()
    fig_convergencia(res, prog)
    fig_kappa(its)
    tabelas_operadores(res, its)


if __name__ == "__main__":
    main()
