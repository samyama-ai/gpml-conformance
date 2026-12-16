#!/usr/bin/env python3
"""Live G6 Edge-Labeled RPQ 16-Way Separation & Realistic Multi-Scale Latency/Memory Benchmark.

Resolves `samyama-ai/gpml-conformance#8` (items 1 & 3) and PVLDB #2222 Reviewer #1 W2,
Reviewer #2 W2/W4, and Reviewer #3 D4/D5 under `METH-09`, `METH-10`, `METH-15`, and `METH-17`:

  1. Live G6 Labeled-RPQ Separation (`rpq_loop_ab` & `rpq_fig8_ab`):
     Executes Reviewer #2's labeled concatenation `(x)-[:A]->()-[:A]->()-[:B]->(y)` across
     all 4 restrictors (`WALK`, `TRAIL`, `ACYCLIC`, `SIMPLE`) x selectors (`ALL`, `ANY`,
     `ALL SHORTEST`, `ANY SHORTEST`) against the GPML reference oracle AND live engines
     spanning ISO GQL (`Neo4j 2026`, `SurrealDB`, `Grafeo`, `Samyama-Graph`), SQL/PGQ
     (`DuckPGQ`), and openCypher (`Kuzu`, `LadybugDB`, `Neo4j 5.26`, `Memgraph`, `FalkorDB`).

  2. Realistic Multi-Scale Financial Graph Benchmark (`FinBench-Cyclic`, V in {100, 500, 2500},
     E in {400, 2500, 12500}, 1 warm-up + 5 measured runs on a sampled quiet host):
     Measures median/p95 query latency (ms), peak RSS / container memory (MB), and output
     cardinality explosion across `WALK`, `TRAIL`, `ACYCLIC`, `SIMPLE`, `ALL SHORTEST`, and
     `ANY SHORTEST`.

Writes `results/scale_and_rpq.json`.
"""
from __future__ import annotations

import collections
import json
import os
import random
import resource
import statistics
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "src"))

from graph import PropertyGraph  # noqa: E402
from gpml_ref import (  # noqa: E402
    EdgePattern,
    NodePattern,
    PathPattern,
    QuantifiedSegment,
    match,
)
from engines_adapters import (  # noqa: E402
    BoltAdapter,
    EngineError,
    FalkorAdapter,
    GrafeoAdapter,
    IsolatedKuzuAdapter,
    KuzuAdapter,
    SurrealAdapter,
)


def host_load() -> dict[str, float]:
    l1, l5, l15 = os.getloadavg()
    return {"load_1m": round(l1, 2), "load_5m": round(l5, 2), "load_15m": round(l15, 2), "cpus": os.cpu_count() or 1}


def self_rss_mb() -> float:
    # ru_maxrss is KiB on Linux
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def docker_mem_mb(container: str) -> float | None:
    try:
        out = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", container],
            text=True,
            timeout=5,
        ).strip()
        # e.g. "412.5MiB / 3GiB" or "1.12GiB / 62.7GiB"
        used = out.split("/")[0].strip()
        if used.endswith("GiB"):
            return round(float(used[:-3]) * 1024.0, 2)
        if used.endswith("MiB"):
            return round(float(used[:-3]), 2)
        if used.endswith("KiB"):
            return round(float(used[:-3]) / 1024.0, 2)
    except Exception:
        pass
    return None


from scale_adapters import (
    DuckPGQMultiAdapter,
    SamyamaDockerAdapter,
    batch_load_bolt,
    batch_load_kuzu,
    make_finbench_scale,
    make_rpq_fig8_ab,
    make_rpq_loop_ab,
    rpq_oracle_answers,
    eval_rpq_verdict,
    build_rpq_query,
)


def main() -> int:
    workdir = "/tmp/gpml-v21-bench"
    os.makedirs(workdir, exist_ok=True)
    load_start = host_load()

    # Connect to every reachable live engine
    live_engines: list[dict[str, Any]] = []

    # 1. DuckPGQ (embedded)
    dpq = DuckPGQMultiAdapter()
    live_engines.append({"name": "duckpgq", "version": dpq.version, "kind": "pgq", "obj": dpq})

    # 2. Kuzu 0.11.3 (embedded)
    import kuzu
    live_engines.append({"name": "kuzu", "version": kuzu.__version__, "kind": "cypher_common", "obj": "kuzu"})

    # 3. Neo4j 5.26 (Bolt 17688)
    for ename, port, kind, cname in [
        ("neo4j", 17688, "cypher_common", "cf-v21-neo4j5"),
        ("neo4j-2026", 17690, "cypher_qpp", "cf-v21-neo4j2026"),
        ("memgraph", 17689, "cypher_common", "cf-v21-memgraph"),
    ]:
        try:
            auth = None if ename == "memgraph" else ("neo4j", "testpassword123")
            b = BoltAdapter(ename, f"bolt://127.0.0.1:{port}", auth)
            if b.version != "unknown":
                live_engines.append({"name": ename, "version": b.version, "kind": kind, "obj": b, "container": cname})
        except Exception:
            pass

    # 4. FalkorDB (16380)
    try:
        flk = FalkorAdapter(host="127.0.0.1", port=16380)
        if flk.version != "unknown":
            live_engines.append({"name": "falkordb", "version": flk.version, "kind": "cypher_common", "obj": flk, "container": "cf-v21-falkor"})
    except Exception:
        pass

    # 5. Grafeo (17475)
    try:
        grf = GrafeoAdapter(base="http://127.0.0.1:17475")
        live_engines.append({"name": "grafeo", "version": grf.version, "kind": "cypher_gql_legacy", "obj": grf, "container": "cf-v21-grafeo"})
    except Exception:
        pass

    # 6. SurrealDB (18010)
    try:
        sur = SurrealAdapter(base="http://127.0.0.1:18010")
        live_engines.append({"name": "surrealdb", "version": sur.version, "kind": "gql", "obj": sur, "container": "cf-v21-surreal"})
    except Exception:
        pass

    # 7. Samyama-Graph (18099)
    try:
        sam = SamyamaDockerAdapter(base="http://127.0.0.1:18099")
        live_engines.append({"name": "samyama-graph", "version": sam.version, "kind": "cypher_gql_legacy", "obj": sam, "container": "cf-v21-samyama"})
    except Exception:
        pass

    print("Live engines connected:", [(e["name"], e["version"]) for e in live_engines])

    # ------------------------------------------------------------------
    # Experiment 1: G6 Edge-Labeled RPQ 16-Cell Separation Verification
    # ------------------------------------------------------------------
    rpq_fixtures = {
        "rpq_loop_ab": make_rpq_loop_ab(),
        "rpq_fig8_ab": make_rpq_fig8_ab(),
    }
    rpq_results: dict[str, Any] = {
        fname: {"oracle": rpq_oracle_answers(fg), "engines": {}}
        for fname, fg in rpq_fixtures.items()
    }

    for fname, fg in rpq_fixtures.items():
        for eng in live_engines:
            ename, kind, obj = eng["name"], eng["kind"], eng["obj"]
            # Load fixture
            kz_con = None
            if ename == "duckpgq":
                obj.load_rpq(fg)
            elif ename == "kuzu":
                _, kz_con = batch_load_kuzu(workdir, fg)
            elif isinstance(obj, BoltAdapter):
                batch_load_bolt(obj.driver, fg)
            elif ename == "samyama-graph":
                obj.load_graph(fg)
            else:
                obj.load(fg, "Account", "A")

            ecells = {}
            for r in ("WALK", "TRAIL", "ACYCLIC", "SIMPLE"):
                for s in ("ALL", "ANY", "ALL SHORTEST", "ANY SHORTEST"):
                    q = build_rpq_query(kind, r, s)
                    if q is None:
                        ecells[f"{r}|{s}"] = "INEXPRESSIBLE"
                        continue
                    try:
                        if ename == "duckpgq":
                            obs = obj.query_pairs(q)
                        elif ename == "kuzu":
                            res = kz_con.execute(q)
                            rows = []
                            while res.has_next():
                                rows.append(res.get_next())
                            obs = collections.Counter((str(x[0]), str(x[1])) for x in rows)
                        elif ename == "samyama-graph":
                            obs = obj.query_pairs(q)
                        else:
                            obs = obj.run(q).pairs
                        ecells[f"{r}|{s}"] = eval_rpq_verdict(fg, r, s, obs)
                    except Exception as ex:
                        ecells[f"{r}|{s}"] = f"REJECTS({str(ex)[:80]})"
            rpq_results[fname]["engines"][ename] = ecells

    # ------------------------------------------------------------------
    # Experiment 2: Multi-Scale Realistic Graph Runtime & Memory Cost
    # ------------------------------------------------------------------
    scales = [
        ("S_100v_400e", 100, 400),
        ("M_500v_2500e", 500, 2500),
        ("L_2500v_12500e", 2500, 12500),
    ]
    scale_workloads = [
        ("walk_1_3", "WALK", "ALL", 1, 3),
        ("trail_1_3", "TRAIL", "ALL", 1, 3),
        ("acyclic_1_3", "ACYCLIC", "ALL", 1, 3),
        ("simple_1_3", "SIMPLE", "ALL", 1, 3),
        ("all_shortest_1_5", "WALK", "ALL SHORTEST", 1, 5),
        ("any_shortest_1_5", "WALK", "ANY SHORTEST", 1, 5),
    ]

    def scale_query(kind: str, ename: str, restrictor: str, selector: str, lo: int, hi: int) -> str | None:
        if kind == "pgq":
            r_kw = "" if restrictor == "WALK" else restrictor
            s_kw = "" if selector == "ALL" else selector
            pref = (" ".join(p for p in (s_kw, r_kw) if p) + " ").lstrip()
            return (
                f"FROM GRAPH_TABLE(g MATCH {pref}(x:Account)-[e:Transfer]->{{{lo},{hi}}}(y:Account) "
                f"WHERE x.eid='a0' COLUMNS (x.eid AS s, y.eid AS t)) SELECT count(*)"
            )
        if kind == "gql":
            r_kw = "" if restrictor == "WALK" else restrictor
            s_kw = "" if selector == "ALL" else selector
            pref = (" ".join(p for p in (s_kw, r_kw) if p) + " ").lstrip()
            return (
                f"MATCH {pref}(x:Account)-[:Transfer]->{{{lo},{hi}}}(y:Account) "
                f"WHERE x.eid='a0' RETURN count(y) AS c"
            )
        if kind == "cypher_qpp":
            r_kw = "REPEATABLE ELEMENTS" if restrictor == "WALK" else restrictor
            s_kw = "" if selector == "ALL" else selector
            pref = (" ".join(p for p in (s_kw, r_kw) if p) + " ").lstrip()
            return (
                f"MATCH {pref}(x:Account) (()-[:Transfer]->()){{{lo},{hi}}} (y:Account) "
                f"WHERE x.eid='a0' RETURN count(y) AS c"
            )
        if kind == "cypher_gql_legacy":
            r_kw = "WALK" if restrictor == "WALK" else restrictor
            s_kw = "" if selector == "ALL" else selector
            pref = (" ".join(p for p in (s_kw, r_kw) if p) + " ").lstrip()
            return (
                f"MATCH {pref}(x:Account)-[:Transfer*{lo}..{hi}]->(y:Account) "
                f"WHERE x.eid='a0' RETURN count(y) AS c"
            )
        if kind == "cypher_common":
            # Measure each openCypher engine only in its own native mode (Kuzu = WALK, others = TRAIL)
            native_mode = "WALK" if ename == "kuzu" else "TRAIL"
            if selector == "ALL" and restrictor == native_mode:
                return (
                    f"MATCH (x:Account)-[:Transfer*{lo}..{hi}]->(y:Account) "
                    f"WHERE x.eid='a0' RETURN count(y) AS c"
                )
            if selector == "ANY SHORTEST" and ename in ("neo4j", "memgraph", "kuzu"):
                if ename == "kuzu":
                    return f"MATCH p=(x:Account)-[:Transfer* SHORTEST {lo}..{hi}]->(y:Account) WHERE x.eid='a0' RETURN count(y) AS c"
                if ename == "neo4j":
                    return f"MATCH (x:Account {{eid:'a0'}}), (y:Account), p=shortestPath((x)-[:Transfer*{lo}..{hi}]->(y)) WHERE x <> y RETURN count(p) AS c"
            return None
        return None

    scale_results: dict[str, Any] = {}
    for sname, nv, ne in scales:
        sg, anchor = make_finbench_scale(nv, ne)
        # Oracle exact reference path counts on Small & Medium (for ground-truth cardinality comparison)
        oracle_counts = {}
        if nv <= 500:
            for wid, r, sel, lo, hi in scale_workloads:
                if nv == 500 and hi > 3 and sel == "ALL":
                    continue
                res = match(
                    sg,
                    PathPattern(
                        start=NodePattern(labels=("Account",), where=lambda n: n.id == anchor),
                        segments=(
                            QuantifiedSegment(
                                EdgePattern(labels=("Transfer",), direction="right"),
                                NodePattern(labels=("Account",)),
                                lo,
                                hi,
                            ),
                        ),
                        restrictor=r,
                        selector=sel,
                    ),
                )
                oracle_counts[wid] = len(res.exact) if res.deterministic else sum(res.per_partition_count.values())

        eng_perf = {}
        for eng in live_engines:
            ename, kind, obj = eng["name"], eng["kind"], eng["obj"]
            # Grafeo & SurrealDB single-row HTTP loaders are too slow for 12,500 individual HTTP POSTs; cap HTTP row-by-row loaders at S & M
            if ename in ("grafeo", "surrealdb", "falkordb") and nv > 500:
                continue
            t_load0 = time.perf_counter()
            kz_con = None
            try:
                if ename == "duckpgq":
                    obj.load_scale(sg)
                elif ename == "kuzu":
                    _, kz_con = batch_load_kuzu(workdir, sg)
                elif isinstance(obj, BoltAdapter):
                    batch_load_bolt(obj.driver, sg)
                elif ename == "samyama-graph":
                    obj.load_graph(sg)
                else:
                    obj.load(sg, "Account", "Transfer")
            except Exception as ex:
                eng_perf[ename] = {"load_error": str(ex)[:120]}
                continue
            load_ms = round((time.perf_counter() - t_load0) * 1000.0, 2)

            w_stats = {}
            for wid, r, sel, lo, hi in scale_workloads:
                q = scale_query(kind, ename, r, sel, lo, hi)
                if q is None:
                    w_stats[wid] = {"status": "INEXPRESSIBLE"}
                    continue
                times_ms = []
                row_val = None
                err_msg = None
                # 1 warm-up + 5 timed repetitions (METH-10)
                for rep in range(6):
                    t0 = time.perf_counter()
                    try:
                        if ename == "duckpgq":
                            row_val = obj.con.execute(q).fetchone()[0]
                        elif ename == "kuzu":
                            rr = kz_con.execute(q)
                            row_val = rr.get_next()[0] if rr.has_next() else 0
                        elif isinstance(obj, BoltAdapter):
                            with obj.driver.session() as sess:
                                rec = sess.run(q).single()
                                row_val = rec[0] if rec else 0
                        elif ename == "samyama-graph":
                            recs = obj._q(q.replace("'", '"'), dialect="gql").get("records") or [[0]]
                            row_val = recs[0][0] if recs else 0
                        elif ename == "falkordb":
                            rs = obj._graph.query(q).result_set
                            row_val = rs[0][0] if rs else 0
                        elif ename == "grafeo":
                            rows = obj._query(q).get("rows") or [[0]]
                            row_val = rows[0][0] if rows else 0
                        elif ename == "surrealdb":
                            out = obj._post("/gql", q, "text/plain")
                            parts = out if isinstance(out, list) else [out]
                            if isinstance(parts[0], dict) and parts[0].get("status") == "ERR":
                                raise EngineError(str(parts[0].get("result"))[:120])
                            res_list = parts[0].get("result") or [{"c": 0}]
                            row_val = list(res_list[0].values())[0] if res_list and isinstance(res_list[0], dict) else 0
                    except Exception as ex:
                        err_msg = str(ex)[:140]
                        break
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    if rep >= 1:
                        times_ms.append(dt_ms)
                if err_msg is not None:
                    w_stats[wid] = {"status": "REJECTS_OR_TIMEOUT", "error": err_msg}
                else:
                    st = sorted(times_ms)
                    w_stats[wid] = {
                        "status": "OK",
                        "returned_count": int(row_val) if isinstance(row_val, (int, float)) else str(row_val),
                        "median_ms": round(statistics.median(st), 3),
                        "p95_ms": round(st[-1], 3),
                        "min_ms": round(st[0], 3),
                        "iqr_ms": round(st[3] - st[1], 3) if len(st) >= 5 else 0.0,
                        "runs": len(st),
                    }
            mem_mb = docker_mem_mb(eng["container"]) if eng.get("container") else self_rss_mb()
            eng_perf[ename] = {"load_ms": load_ms, "mem_mb": mem_mb, "workloads": w_stats}

        scale_results[sname] = {
            "nodes": nv,
            "edges": ne,
            "oracle_reference_counts": oracle_counts,
            "engines": eng_perf,
        }
        print(f"Completed scale {sname} ({nv} nodes, {ne} edges)")

    out = {
        "host_telemetry_meth09": {"start": load_start, "end": host_load()},
        "live_engines": [{"name": e["name"], "version": e["version"], "surface": e["kind"]} for e in live_engines],
        "g6_labeled_rpq_separation": rpq_results,
        "finbench_multiscale_cost": scale_results,
    }
    dest = os.path.join(HERE, "results", "scale_and_rpq.json")
    with open(dest, "w") as f:
        json.dump(out, f, indent=2)
    print(f"wrote {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
