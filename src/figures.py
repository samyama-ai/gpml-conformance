"""Regenerate every figure in the paper from `results/*.json` in both vector `.pdf` and `.png`.

Resolves `samyama-ai/gpml-conformance#9` and PVLDB #2222 Reviewer #3 D6/D7 (`REPRO-14`, `METH-16`):
  - `fig1_map.{pdf,png}`: Two-panel side-by-side 42-row conformance matrix (`h/w < 1.0`), keeping
    every construct ID and engine label `>= 8 pt` at full-page print width, with explicit `N = 84`
    (`78` answer + `6` G4 ill-formed) denominator annotation.
  - `fig2_attribution.{pdf,png}`: 13-engine divergence breakdown across the 5 verified root-cause
    mechanisms (`RC1..RC5`) from `results/root_causes.json` (`N = 78` answer constructs).
  - `fig3_metamorphic.{pdf,png}`: Oracle-free metamorphic violations across all 13 engine rows.
  - `fig4_silence.{pdf,png}`: 4-way outcome partition (`C + D + R + I = 78`) paired with dual
    silence-ratio sensitivity (`S2_strict = D/(D+R)` vs `S2_broad = D/(D+R+I)`).
  - `fig5_scale_and_rpq.{pdf,png}`: Multi-scale FinBench-Cyclic median/p95 runtime latency across
    `S/M/L` topologies paired with live G6 edge-labeled RPQ 16-cell separation results.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "src"))
from suite_all import CASES  # noqa: E402

CONFORMS, DIVERGES, REJECTS, ABSENT = "#1B7F5F", "#B42318", "#1D4ED8", "#C7CBD1"
COLOR = {
    "CONFORMS": CONFORMS,
    "DIVERGES": DIVERGES,
    "REJECTS": REJECTS,
    "INEXPRESSIBLE": ABSENT,
    "NONDETERMINISTIC": "#6B21A8",
    "ENGINE_UNAVAILABLE": "#6B21A8",
    "LOAD_FAILED": "#6B21A8",
}
GLYPH = {
    "CONFORMS": "✓",
    "DIVERGES": "✗",
    "REJECTS": "!",
    "INEXPRESSIBLE": "–",
    "NONDETERMINISTIC": "?",
    "ENGINE_UNAVAILABLE": "\u2205",
    "LOAD_FAILED": "\u2205",
}
SHORT_ENG = {
    "kuzu": "Kùzu",
    "ladybugdb": "Ladybug",
    "duckpgq": "DuckPGQ",
    "neo4j": "Neo4j 5*",
    "neo4j-2026": "Neo4j 26",
    "memgraph": "Memgraph",
    "apache-age": "AGE",
    "arcadedb": "ArcadeDB",
    "falkordb": "FalkorDB",
    "surrealdb": "Surreal",
    "spanner": "Spanner",
    "grafeo": "Grafeo",
    "samyama-graph": "Samyama‡",
}
INK, MUTED = "#1F2933", "#4B5563"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "axes.edgecolor": "#D9DDE3",
    "axes.labelcolor": INK,
    "xtick.color": INK,
    "ytick.color": INK,
    "text.color": INK,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
})


def _save_both(fig, outdir: str, stem: str):
    fig.savefig(os.path.join(outdir, f"{stem}.pdf"), bbox_inches="tight", facecolor="white")
    fig.savefig(os.path.join(outdir, f"{stem}.png"), dpi=260, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def fig_map(m: dict, outdir: str):
    """Two-panel side-by-side 42-row matrix so aspect ratio h/w < 1.0 and fonts stay >= 8pt."""
    engines = [e["name"] for e in m["engines"]]
    eng_labels = [SHORT_ENG.get(e, e) for e in engines]
    grid = {(c["case"], c["engine"]): c["verdict"] for c in m["cells"]}
    surf = {(c["case"], c["engine"]): c.get("surface") for c in m["cells"]}

    mid = (len(CASES) + 1) // 2
    halves = [CASES[:mid], CASES[mid:]]
    neng = len(engines)

    fig, axes = plt.subplots(1, 2, figsize=(16.2, 13.4))
    for ax, subcases, panel_title in zip(
        axes,
        halves,
        [f"Constructs 1–{mid} (v1 + G1 part 1)", f"Constructs {mid+1}–{len(CASES)} (G1 part 2 + G2–G5)"],
    ):
        nr = len(subcases)
        for i, c in enumerate(subcases):
            y = nr - 1 - i
            for j, e in enumerate(engines):
                v = grid[(c.id, e)]
                ax.add_patch(
                    plt.Rectangle(
                        (j + 0.04, y + 0.07),
                        0.92,
                        0.86,
                        facecolor=COLOR[v],
                        edgecolor="none",
                    )
                )
                ax.text(
                    j + 0.5,
                    y + 0.5,
                    GLYPH[v],
                    ha="center",
                    va="center",
                    color="white" if v != "INEXPRESSIBLE" else "#374151",
                    fontsize=9.5,
                    fontweight="bold",
                )
                if surf.get((c.id, e)) in ("gql-prefix", "vendor-extension"):
                    ax.text(
                        j + 0.91,
                        y + 0.84,
                        "†",
                        ha="right",
                        va="top",
                        color="white" if v != "INEXPRESSIBLE" else "#374151",
                        fontsize=7.5,
                    )
        ax.set_xlim(0, neng)
        ax.set_ylim(0, nr)
        ax.set_xticks([j + 0.5 for j in range(neng)])
        ax.set_xticklabels(eng_labels, rotation=38, ha="left", fontsize=8.8, fontweight="bold")
        ax.xaxis.set_ticks_position("top")
        ax.set_yticks([nr - 0.5 - i for i in range(nr)])
        ax.set_yticklabels([c.id for c in subcases], fontsize=8.4)
        ax.set_title(panel_title, fontsize=10, fontweight="bold", pad=12, loc="left")
        for s in ax.spines.values():
            s.set_visible(False)
        ax.tick_params(length=0)

    handles = [
        Patch(facecolor=COLOR[k], label=f"{GLYPH[k]}  {k.lower()}")
        for k in ("CONFORMS", "DIVERGES", "REJECTS", "INEXPRESSIBLE")
    ]
    handles.append(
        Patch(facecolor="white", edgecolor="#D9DDE3", label="†  answered via GQL prefix / vendor surface")
    )
    fig.suptitle(
        "GPML Conformance Matrix Across 13 Engine Releases (N = 84 constructs: 78 answer-expecting + 6 G4 ill-formed)",
        fontsize=11.5,
        fontweight="bold",
        y=0.995,
    )
    fig.legend(
        handles=handles,
        loc="lower center",
        bbox_to_anchor=(0.5, -0.015),
        ncol=5,
        frameon=False,
        fontsize=9.5,
    )
    fig.tight_layout(rect=(0, 0.02, 1, 0.98))
    _save_both(fig, outdir, "fig1_map")


def fig_attribution(m: dict, rc_data: dict | None, outdir: str):
    """13-engine root-cause attribution across RC1..RC5 (`N = 78` answer constructs)."""
    engines = [e["name"] for e in m["engines"]]
    labels = [SHORT_ENG.get(e, e) for e in engines]

    causes = [
        ("RC1_DIALECT_DEFAULT_MODE", "RC1: documented dialect default mode (TRAIL/WALK)", "#64748B"),
        ("RC2_DIALECT_STAR_LOWER_BOUND", "RC2: documented bare `*` lower bound (1..∞ vs 0..∞)", "#94A3B8"),
        ("RC3_RELATIONAL_SET_DEDUP_LO0", "RC3: relational set-dedup / cycle pruning / lo=0 omission", "#B42318"),
        ("RC4_PREFIX_PARSER_EXEC_GAP", "RC4: GQL prefix accepted, restrictor/selector mis-executed", "#E11D48"),
        ("RC5_UNDOCUMENTED_MODE_OR_CAP", "RC5: undocumented uniqueness mode or recursion cap", "#F97316"),
    ]
    by_eng = (rc_data or {}).get("root_causes_meth17", {}).get("by_engine", {})

    fig, ax = plt.subplots(figsize=(8.6, 4.4))
    ys = list(range(len(engines)))
    left = [0.0] * len(engines)
    for key, label, col in causes:
        vals = [float(by_eng.get(e, {}).get(key, 0)) for e in engines]
        if any(vals):
            ax.barh(ys, vals, left=left, color=col, height=0.62, label=label)
            left = [a + b for a, b in zip(left, vals)]

    for i, tot in enumerate(left):
        ax.text(tot + 0.35, i, f"{int(tot)}", va="center", fontsize=8.8, fontweight="bold", color=INK)

    ax.set_yticks(ys)
    ax.set_yticklabels(labels, fontsize=9.2)
    ax.invert_yaxis()
    ax.set_xlabel("Silent divergences over N = 78 answer-expecting constructs", fontsize=9.5)
    ax.set_xlim(0, max(2.0, max(left)) + 3.2)
    ax.grid(axis="x", color="#EEF1F4", lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.tick_params(length=0)
    ax.legend(frameon=False, fontsize=8.4, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2)
    fig.tight_layout()
    _save_both(fig, outdir, "fig2_attribution")


def fig_metamorphic(mm: dict, m: dict, outdir: str):
    engines = [e["name"] for e in m["engines"]]
    labels = [SHORT_ENG.get(e, e) for e in engines]
    rels = sorted({v["relation"] for v in mm["violations"]})
    counts = {
        r: [sum(1 for v in mm["violations"] if v["engine"] == e and v["relation"] == r) for e in engines]
        for r in rels
    }
    fig, ax = plt.subplots(figsize=(8.2, 4.1))
    ys = list(range(len(engines)))
    left = [0.0] * len(engines)
    shades = ["#1D4ED8", "#3B82F6", "#93C5FD", "#6366F1"]
    for k, r in enumerate(rels):
        ax.barh(ys, counts[r], left=left, color=shades[k % len(shades)], height=0.6, label=r)
        left = [a + b for a, b in zip(left, counts[r])]
    for i, val in enumerate(left):
        ax.text(val + 0.4, i, str(int(val)), va="center", fontsize=8.8, color=INK)
    ax.set_yticks(ys)
    ax.set_yticklabels(labels, fontsize=9.2)
    ax.invert_yaxis()
    ax.set_xlabel("Oracle-free metamorphic self-contradictions (total external = 44)", fontsize=9.5)
    ax.set_xlim(0, max(1.0, max(left)) + 3.5)
    ax.grid(axis="x", color="#EEF1F4", lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.tick_params(length=0)
    ax.legend(frameon=False, fontsize=8.6, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2)
    fig.tight_layout()
    _save_both(fig, outdir, "fig3_metamorphic")


def fig_silence(m: dict, outdir: str):
    """4-way outcome partition (N = 78 answer constructs) + dual S2 sensitivity (strict vs broad)."""
    answer_cases = {c.id for c in CASES if c.expect == "ANSWER"}
    engines = [e["name"] for e in m["engines"]]
    acc = {e: Counter() for e in engines}
    for c in m["cells"]:
        if c["case"] in answer_cases:
            acc[c["engine"]][c["verdict"]] += 1

    def s2_strict(c):
        den = c["DIVERGES"] + c["REJECTS"]
        return c["DIVERGES"] / den if den else None

    def s2_broad(c):
        den = c["DIVERGES"] + c["REJECTS"] + c["INEXPRESSIBLE"]
        return c["DIVERGES"] / den if den else None

    rows = sorted(engines, key=lambda e: (acc[e]["CONFORMS"], -(acc[e]["DIVERGES"])))
    order = ["CONFORMS", "DIVERGES", "REJECTS", "INEXPRESSIBLE"]

    fig, (axL, axR) = plt.subplots(
        1, 2, figsize=(12.2, 4.8), gridspec_kw={"width_ratios": [2.2, 1.25]}
    )

    for i, e in enumerate(rows):
        x = 0
        for v in order:
            n = acc[e][v]
            if not n:
                continue
            axL.add_patch(
                plt.Rectangle((x + 0.25, i - 0.34), max(n - 0.5, 0.35), 0.68, facecolor=COLOR[v], edgecolor="none")
            )
            if n >= 6:
                axL.text(
                    x + n / 2,
                    i,
                    f"{n}",
                    ha="center",
                    va="center",
                    color="white" if v != "INEXPRESSIBLE" else "#374151",
                    fontsize=8.6,
                    fontweight="bold",
                )
            x += n
    axL.set_xlim(0, 79.5)
    axL.set_ylim(-0.7, len(rows) - 0.3)
    axL.set_yticks(range(len(rows)))
    axL.set_yticklabels([SHORT_ENG.get(e, e) for e in rows], fontsize=9.2)
    axL.set_xlabel("Answer-expecting constructs (N = 78 per engine; G1+G2+G3+G5+v1)", fontsize=9.3)
    axL.set_title("(a) Complete 4-way outcome partition", fontsize=10.2, fontweight="bold", loc="left")
    for sp in ("top", "right", "left"):
        axL.spines[sp].set_visible(False)
    axL.grid(axis="x", color="#EEF1F4", linewidth=0.8)
    axL.set_axisbelow(True)

    for i, e in enumerate(rows):
        st = s2_strict(acc[e])
        br = s2_broad(acc[e])
        if st is None:
            axR.text(0.02, i, "0 disagreements", va="center", fontsize=8.5, color=MUTED)
            continue
        axR.barh(i + 0.16, st, height=0.30, color=DIVERGES, label="$S_{2,\\mathrm{strict}} = D/(D+R)$" if i == 0 else "")
        axR.barh(i - 0.16, br or 0.0, height=0.30, color="#F59E0B", label="$S_{2,\\mathrm{broad}} = D/(D+R+I)$" if i == 0 else "")
        axR.text(min(1.02, st + 0.02), i + 0.16, f"{st:.2f}", va="center", fontsize=8.0, color=DIVERGES, fontweight="bold")
        if br is not None:
            axR.text(min(1.02, br + 0.02), i - 0.16, f"{br:.2f}", va="center", fontsize=8.0, color="#B45309")

    axR.set_xlim(0, 1.18)
    axR.set_ylim(-0.7, len(rows) - 0.3)
    axR.set_yticks([])
    axR.set_xlabel("Silence ratio sensitivity (METH-16)", fontsize=9.3)
    axR.set_title("(b) Boundary sensitivity ($I$ excluded vs. included)", fontsize=10.2, fontweight="bold", loc="left")
    for sp in ("top", "right", "left"):
        axR.spines[sp].set_visible(False)
    axR.grid(axis="x", color="#EEF1F4", linewidth=0.8)
    axR.set_axisbelow(True)

    handles = [Patch(facecolor=COLOR[v], label=f"{GLYPH[v]}  {v.lower()}") for v in order] + [
        Patch(facecolor=DIVERGES, label="$S_{2,\\mathrm{strict}} = D/(D+R)$"),
        Patch(facecolor="#F59E0B", label="$S_{2,\\mathrm{broad}} = D/(D+R+I)$"),
    ]
    fig.legend(handles=handles, loc="lower center", ncol=6, frameon=False, fontsize=8.6, bbox_to_anchor=(0.5, -0.03))
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    _save_both(fig, outdir, "fig4_silence")


def fig_scale_and_rpq(scale_rpq: dict | None, outdir: str):
    if not scale_rpq:
        return
    fin = scale_rpq.get("finbench_multiscale_cost", {})
    rpq = scale_rpq.get("g6_labeled_rpq_separation", {}).get("rpq_loop_ab", {}).get("engines", {})
    if not fin:
        return

    fig, (axL, axR) = plt.subplots(1, 2, figsize=(12.4, 4.4), gridspec_kw={"width_ratios": [1.35, 1.15]})

    scale_keys = [("S_100v_400e", "S (100V, 400E)"), ("M_500v_2500e", "M (500V, 2.5kE)"), ("L_2500v_12500e", "L (2.5kV, 12.5kE)")]
    palette = {
        "duckpgq": "#1D4ED8",
        "kuzu": "#0F766E",
        "neo4j-2026": "#7C3AED",
        "neo4j": "#9333EA",
        "memgraph": "#EA580C",
        "samyama-graph": "#1B7F5F",
    }
    for ename, col in palette.items():
        xs, ys = [], []
        for idx, (sk, _) in enumerate(scale_keys):
            ed = fin.get(sk, {}).get("engines", {}).get(ename, {}).get("workloads", {})
            # Pick native 1..3 traversal (walk_1_3 or trail_1_3)
            w = ed.get("trail_1_3") if ed.get("trail_1_3", {}).get("status") == "OK" else ed.get("walk_1_3")
            if w and w.get("status") == "OK":
                xs.append(idx)
                ys.append(max(0.05, float(w["median_ms"])))
        if xs:
            axL.plot(xs, ys, marker="o", lw=2.0, color=col, label=SHORT_ENG.get(ename, ename))

    axL.set_yscale("log")
    axL.set_xticks(range(len(scale_keys)))
    axL.set_xticklabels([lbl for _, lbl in scale_keys], fontsize=8.8)
    axL.set_ylabel("Median query latency (ms, log scale)", fontsize=9.2)
    axL.set_title("(a) Multi-scale FinBench-Cyclic 3-hop latency", fontsize=10.0, fontweight="bold", loc="left")
    axL.grid(True, which="both", color="#EEF1F4", lw=0.8)
    axL.legend(frameon=False, fontsize=8.2, ncol=2)
    for sp in ("top", "right"):
        axL.spines[sp].set_visible(False)

    # Panel (b): G6 Labeled-RPQ `(x)-[:A]->{2,2}()-[:B]->(y)` on Reviewer #2 witness
    combos = [
        ("WALK|ALL SHORTEST", "WALK\nALL SHORT"),
        ("TRAIL|ALL SHORTEST", "TRAIL\nALL SHORT"),
        ("SIMPLE|ALL SHORTEST", "SIMPLE\nALL SHORT"),
        ("ACYCLIC|ALL SHORTEST", "ACYCLIC\nALL SHORT"),
    ]
    engs_rpq = [e for e in ("duckpgq", "neo4j-2026", "surrealdb", "grafeo", "samyama-graph", "kuzu", "neo4j", "memgraph", "falkordb") if e in rpq]
    for yi, e in enumerate(engs_rpq):
        for xi, (ck, _) in enumerate(combos):
            raw_v = rpq[e].get(ck, "INEXPRESSIBLE")
            v = "CONFORMS" if raw_v == "CONFORMS" else ("DIVERGES" if raw_v.startswith("DIVERGES") else ("REJECTS" if raw_v.startswith("REJECTS") else "INEXPRESSIBLE"))
            axR.add_patch(plt.Rectangle((xi + 0.05, len(engs_rpq) - 1 - yi + 0.08), 0.90, 0.84, facecolor=COLOR[v]))
            axR.text(
                xi + 0.5,
                len(engs_rpq) - 1 - yi + 0.5,
                GLYPH[v],
                ha="center",
                va="center",
                color="white" if v != "INEXPRESSIBLE" else "#374151",
                fontsize=9.2,
                fontweight="bold",
            )
    axR.set_xlim(0, len(combos))
    axR.set_ylim(0, len(engs_rpq))
    axR.set_xticks([i + 0.5 for i in range(len(combos))])
    axR.set_xticklabels([lbl for _, lbl in combos], fontsize=8.3)
    axR.set_yticks([len(engs_rpq) - 0.5 - i for i in range(len(engs_rpq))])
    axR.set_yticklabels([SHORT_ENG.get(e, e) for e in engs_rpq], fontsize=8.8)
    axR.set_title("(b) G6 Labeled-RPQ SHORTEST separation (R2 witness)", fontsize=10.0, fontweight="bold", loc="left")
    for sp in axR.spines.values():
        sp.set_visible(False)
    axR.tick_params(length=0)

    fig.tight_layout()
    _save_both(fig, outdir, "fig5_scale_and_rpq")


def main():
    m = json.load(open(os.path.join(HERE, "results", "map.json")))
    mm = json.load(open(os.path.join(HERE, "results", "metamorphic.json")))
    rc_p = os.path.join(HERE, "results", "root_causes.json")
    rc = json.load(open(rc_p)) if os.path.exists(rc_p) else None
    sr_p = os.path.join(HERE, "results", "scale_and_rpq.json")
    sr = json.load(open(sr_p)) if os.path.exists(sr_p) else None

    outdir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "figures")
    os.makedirs(outdir, exist_ok=True)
    fig_map(m, outdir)
    fig_attribution(m, rc, outdir)
    fig_metamorphic(mm, m, outdir)
    fig_silence(m, outdir)
    fig_scale_and_rpq(sr, outdir)
    print("wrote vector .pdf and .png figures to", outdir)


if __name__ == "__main__":
    main()
