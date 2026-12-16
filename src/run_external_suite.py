#!/usr/bin/env python3
"""Main orchestrator for External-Turf GPML v3.0 Benchmarks (#11).

Executes `WDBench` (real Wikidata), `LDBC SNB SF1` (2,500-person Core + full
10,620-person / 227,910-edge SF1), `LDBC FinBench Multi-Scale` (S/M/L/XL up to
10,000 accounts / 55,000 edges), and the Same-Binary Operator Ablation across
all reachable live graph engines. Writes `results/external_benchmarks.json`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from external_workloads import (  # noqa: E402
    load_ldbc_snb_sf1,
    load_wdbench_wikidata,
    make_finbench_fraud_graph,
    render_workload_query,
)
from run_external_benchmarks import (  # noqa: E402
    BoltBench,
    FalkorBench,
    MultiLabelDuckPGQ,
    MultiLabelKuzu,
    SamyamaHttpBench,
    host_meta,
    measure_case,
    oracle_count,
)


def connect_engines(workdir: str) -> list[Any]:
    engines: list[Any] = []
    sam_bin = os.environ.get(
        "SAMYAMA_BIN",
        "/tmp/sg-flag01/target/release/samyama",
    )
    if os.path.exists(sam_bin):
        engines.append(SamyamaHttpBench("samyama-semiring", sam_bin, 18099, 16399))
        engines.append(
            SamyamaHttpBench(
                "samyama-legacy-dfs",
                sam_bin,
                18098,
                16398,
                env_extra={"SAMYAMA_LEGACY_GPML_DFS": "1"},
            )
        )

    engines.append(MultiLabelDuckPGQ())
    engines.append(MultiLabelKuzu(workdir, "kuzu", "kuzu"))
    for mod_cand in ("real_ladybug", "ladybug"):
        try:
            engines.append(MultiLabelKuzu(workdir, mod_cand, "ladybug"))
            break
        except Exception:
            pass

    for ename, port, kind, cname in [
        ("neo4j-2026", 17690, "cypher_qpp", "cf-v30-neo4j2026"),
        ("neo4j-5", 17688, "cypher_common", "cf-v30-neo4j5"),
        ("memgraph", 17689, "cypher_common", "cf-v30-memgraph"),
    ]:
        try:
            auth = None if ename == "memgraph" else ("neo4j", "testpassword123")
            b = BoltBench(ename, kind, f"bolt://127.0.0.1:{port}", auth, cname)
            if b.version != "unknown":
                engines.append(b)
        except Exception:
            pass

    try:
        flk = FalkorBench(16380, "cf-v30-falkor")
        if flk.version != "unknown":
            engines.append(flk)
    except Exception:
        pass

    return engines


def run_dataset_queries(
    ds_name: str,
    g,
    engines: list[Any],
    queries: list[tuple[str, str, list[tuple[str, int, int | None]], list[tuple[str, str]]]],
    runs: int = 5,
) -> dict[str, Any]:
    print(f"\n=== Dataset: {ds_name} (|V|={len(g.nodes)}, |E|={len(g.edges)}) ===", flush=True)
    oracles: dict[str, int | None] = {}
    for qid, anchor, segs, modes in queries:
        for r, s in modes:
            has_unb = any(hi is None for _, _, hi in segs)
            if r == "WALK" and s == "ALL" and has_unb:
                continue
            oracles[f"{qid}|{r}|{s}"] = oracle_count(g, anchor, segs, r, s)

    eng_out: dict[str, Any] = {}
    for eng in engines:
        t_load0 = time.perf_counter()
        try:
            eng.load(g)
            load_ms = round((time.perf_counter() - t_load0) * 1000.0, 2)
        except Exception as ex:
            eng_out[eng.name] = {"version": eng.version, "load_status": f"LOAD_FAILED: {ex}"[:180]}
            continue
        cases: dict[str, Any] = {}
        for qid, anchor, segs, modes in queries:
            for r, s in modes:
                key = f"{qid}|{r}|{s}"
                q_str = render_workload_query(eng.kind, anchor, segs, r, s, count_only=True)
                cases[key] = measure_case(eng, q_str, oracles.get(key), runs=runs)
        eng_out[eng.name] = {
            "version": eng.version,
            "dialect_kind": eng.kind,
            "load_ms": load_ms,
            "cases": cases,
        }
        ok_cnt = sum(1 for v in cases.values() if v.get("status") == "OK")
        to_cnt = sum(1 for v in cases.values() if v.get("status") == "TIMEOUT")
        print(f"  [{eng.name}] load={load_ms}ms ok={ok_cnt}/{len(cases)} timeouts={to_cnt}", flush=True)

    return {
        "num_nodes": len(g.nodes),
        "num_edges": len(g.edges),
        "oracles": oracles,
        "engines": eng_out,
    }


def main() -> int:
    workdir = "/tmp/gpml-v30-ext"
    os.makedirs(workdir, exist_ok=True)
    h_start = host_meta()
    engines = connect_engines(workdir)
    print("Connected engines:", [(e.name, e.version) for e in engines], flush=True)

    std_modes = [
        ("WALK", "ALL"),
        ("WALK", "ALL SHORTEST"),
        ("WALK", "ANY SHORTEST"),
        ("TRAIL", "ALL"),
        ("SIMPLE", "ALL SHORTEST"),
    ]

    # 1. WDBench Real Wikidata RPQs
    g_wd, meta_wd = load_wdbench_wikidata()
    wd_queries = [
        ("WDB-Q2-Acid-P279", "Q11193", [("P279", 1, 4)], std_modes),
        ("WDB-Q6-Mars-P31-P279", "Q111", [("P31", 1, 1), ("P279", 1, 4)], std_modes),
        ("WDB-Q62-Charlemagne-P40", "Q3044", [("P40", 1, 4)], std_modes),
        ("WDB-Q46-France-P47-Cyclic", "Q142", [("P47", 1, 4)], std_modes),
        ("WDB-Q209-France-P47-P361", "Q142", [("P47", 1, 2), ("P361", 1, 2)], std_modes),
        (
            "WDB-Unb-Mars-P31-P279star",
            "Q111",
            [("P31", 1, 1), ("P279", 1, None)],
            [("WALK", "ALL SHORTEST"), ("WALK", "ANY SHORTEST"), ("SIMPLE", "ALL SHORTEST")],
        ),
    ]
    res_wd = run_dataset_queries("wdbench_wikidata", g_wd, engines, wd_queries, runs=5)
    res_wd["metadata"] = meta_wd

    # 2a. LDBC SNB SF1 Core (2,500 Persons + Universities, ~45k edges across ALL engines)
    g_snb_core, meta_snb_core = load_ldbc_snb_sf1(max_persons=2500)
    anc_c = meta_snb_core["anchor"]
    snb_core_q = [
        ("SNB-K2", anc_c, [("KNOWS", 1, 2)], std_modes),
        ("SNB-K3", anc_c, [("KNOWS", 1, 3)], std_modes),
        ("SNB-K4", anc_c, [("KNOWS", 1, 4)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("SIMPLE", "ALL SHORTEST")]),
        ("SNB-MS-KnowsStudy", anc_c, [("KNOWS", 1, 3), ("STUDY_AT", 1, 1)], std_modes),
    ]
    res_snb_core = run_dataset_queries("ldbc_snb_sf1_core", g_snb_core, engines, snb_core_q, runs=5)
    res_snb_core["metadata"] = meta_snb_core

    # 2b. LDBC SNB SF1 Full (10,620 Persons + Universities, 227,910 edges!)
    g_snb_full, meta_snb_full = load_ldbc_snb_sf1(max_persons=None)
    anc_f = meta_snb_full["anchor"]
    snb_full_q = [
        ("SNB-Full-K3", anc_f, [("KNOWS", 1, 3)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("SIMPLE", "ALL SHORTEST")]),
        ("SNB-Full-K4", anc_f, [("KNOWS", 1, 4)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("SIMPLE", "ALL SHORTEST")]),
        ("SNB-Full-K5", anc_f, [("KNOWS", 1, 5)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("WALK", "ANY SHORTEST")]),
        ("SNB-Full-MS", anc_f, [("KNOWS", 1, 3), ("STUDY_AT", 1, 1)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("SIMPLE", "ALL SHORTEST")]),
    ]
    res_snb_full = run_dataset_queries("ldbc_snb_sf1_full", g_snb_full, engines, snb_full_q, runs=3)
    res_snb_full["metadata"] = meta_snb_full

    # 3. LDBC FinBench Multi-Scale (S, M, L, XL up to 10,000 Accounts / 55,000 Edges)
    res_fin: dict[str, Any] = {}
    for sname, nv, ne in [("S", 200, 1000), ("M", 1000, 5000), ("L", 2500, 12500), ("XL", 10000, 50000)]:
        g_fb, anc_fb = make_finbench_fraud_graph(nv, ne)
        fb_q = [
            ("FB-H3", anc_fb, [("Transfer", 1, 3)], std_modes),
            ("FB-H5", anc_fb, [("Transfer", 1, 5)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("TRAIL", "ALL"), ("SIMPLE", "ALL SHORTEST")]),
            ("FB-H6", anc_fb, [("Transfer", 1, 6)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("WALK", "ANY SHORTEST")]),
            ("FB-MS-TransferGuarantee", anc_fb, [("Transfer", 1, 3), ("Guarantee", 1, 2)], [("WALK", "ALL"), ("WALK", "ALL SHORTEST"), ("SIMPLE", "ALL SHORTEST")]),
        ]
        res_fin[sname] = run_dataset_queries(f"finbench_{sname}", g_fb, engines, fb_q, runs=3 if sname == "XL" else 5)

    for eng in engines:
        if hasattr(eng, "stop"):
            eng.stop()

    out = {
        "host_start": h_start,
        "host_end": host_meta(),
        "wdbench_wikidata": res_wd,
        "ldbc_snb_sf1_core": res_snb_core,
        "ldbc_snb_sf1_full": res_snb_full,
        "finbench_multiscale": res_fin,
    }
    out_p = ROOT / "results" / "external_benchmarks.json"
    out_p.write_text(json.dumps(out, indent=2) + "\n")
    print(f"\nWrote {out_p}", flush=True)
    return 0


if __name__ == "__main__":
    rc = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)
