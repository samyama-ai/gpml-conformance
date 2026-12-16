"""External-Turf Public Graph Workloads for GPML v3.0 Evaluation (#11).

Provides deterministic, reproducible loaders and ISO GPML / SQL-PGQ / Cypher
query generators across three external public benchmarks:
  1. WDBench (Vrgoč et al., ISWC 2022; MillenniumDB/WDBench Queries/paths.txt)
     over a real Wikidata truthy subgraph (`data/wdbench_wikidata_real.json`).
  2. LDBC Social Network Benchmark (SNB) SF1 (`10,620` Persons, `219,450` KNOWS
     edges + `STUDY_AT` Organisation edges).
  3. LDBC FinBench Multi-Scale Cyclic Transfer + Loan-Guarantee Fraud Topologies
     (`S`: 200V/1kE, `M`: 1kV/5kE, `L`: 2.5kV/12.5kE, `XL`: 10kV/50kE).
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import random
from typing import Any

from graph import PropertyGraph

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LDBC_SF1_DIR = Path(
    os.environ.get(
        "LDBC_SF1_DYNAMIC_DIR",
        "/home/vm-1/projects/graph_ws/samyama-graph-enterprise/data/ldbc-sf1/"
        "social_network-sf1-CsvBasic-LongDateFormatter/dynamic",
    )
)


def load_wdbench_wikidata() -> tuple[PropertyGraph, dict[str, Any]]:
    """Load the saved real Wikidata truthy subgraph for WDBench `paths.txt`."""
    p = ROOT / "data" / "wdbench_wikidata_real.json"
    meta = json.loads(p.read_text())
    g = PropertyGraph()
    nodes_seen: set[str] = set()
    for idx, (u, pred, v) in enumerate(meta["edges"]):
        if u not in nodes_seen:
            g.add_node(u, labels=("Entity",), name=u)
            nodes_seen.add(u)
        if v not in nodes_seen:
            g.add_node(v, labels=("Entity",), name=v)
            nodes_seen.add(v)
        g.add_edge(f"wd_{idx}", u, v, labels=(pred,))
    return g, meta


def load_ldbc_snb_sf1(max_persons: int | None = None) -> tuple[PropertyGraph, dict[str, Any]]:
    """Load real LDBC SNB SF1 dynamic Person + KNOWS + studyAt CSVs."""
    dyn = DEFAULT_LDBC_SF1_DIR
    g = PropertyGraph()
    persons: list[str] = []
    person_set: set[str] = set()

    with (dyn / "person_0_0.csv").open(newline="", encoding="utf-8") as f:
        rdr = csv.DictReader(f, delimiter="|")
        for row in rdr:
            pid = f"p{row['id']}"
            g.add_node(pid, labels=("Entity",), name=pid)
            persons.append(pid)
            person_set.add(pid)
            if max_persons is not None and len(persons) >= max_persons:
                break

    eid = 0
    out_deg: dict[str, int] = {p: 0 for p in persons}
    with (dyn / "person_knows_person_0_0.csv").open(newline="", encoding="utf-8") as f:
        next(f)  # header `Person.id|Person.id|creationDate`
        for line in f:
            parts = line.rstrip("\n").split("|")
            if len(parts) < 2:
                continue
            u, v = f"p{parts[0]}", f"p{parts[1]}"
            if u in person_set and v in person_set:
                g.add_edge(f"k{eid}", u, v, labels=("KNOWS",))
                eid += 1
                out_deg[u] = out_deg.get(u, 0) + 1
                # LDBC SNB KNOWS is undirected in IC workloads; store symmetric reverse arc
                # only on Core slice or when explicitly testing directed+reverse cycles
                if max_persons is not None:
                    g.add_edge(f"kr{eid}", v, u, labels=("KNOWS",))
                    eid += 1
                    out_deg[v] = out_deg.get(v, 0) + 1

    univ_seen: set[str] = set()
    study_edges = 0
    with (dyn / "person_studyAt_organisation_0_0.csv").open(newline="", encoding="utf-8") as f:
        rdr = csv.DictReader(f, delimiter="|")
        for row in rdr:
            u = f"p{row['PersonId']}"
            if u not in person_set:
                continue
            org = f"org{row['UniversityId']}"
            if org not in univ_seen:
                g.add_node(org, labels=("Entity",), name=org)
                univ_seen.add(org)
            g.add_edge(f"s{eid}", u, org, labels=("STUDY_AT",))
            eid += 1
            study_edges += 1

    # Pick deterministic high-connectivity anchor among first 50 persons
    anchor = max(persons[: min(50, len(persons))], key=lambda p: out_deg.get(p, 0))
    meta = {
        "persons": len(persons),
        "universities": len(univ_seen),
        "total_nodes": len(g.nodes),
        "total_edges": len(g.edges),
        "study_edges": study_edges,
        "anchor": anchor,
        "anchor_out_degree": out_deg.get(anchor, 0),
    }
    return g, meta


def make_finbench_fraud_graph(n_accounts: int, n_transfers: int, seed: int = 47510) -> tuple[PropertyGraph, str]:
    """LDBC FinBench-shaped multi-label cyclic Transfer + Guarantee graph."""
    rng = random.Random(seed + n_accounts)
    g = PropertyGraph()
    accs = [f"a{i}" for i in range(n_accounts)]
    for aid in accs:
        g.add_node(aid, labels=("Entity",), name=aid)

    n_hubs = max(6, n_accounts // 25)
    hubs = accs[:n_hubs]
    eid = 0
    # Seed cyclic clearing ring + parallel transfers + loan guarantee exits around a0
    g.add_edge(f"e{eid}", "a0", "a0", labels=("Transfer",)); eid += 1
    for idx, h in enumerate(hubs[1:6]):
        g.add_edge(f"e{eid}", "a0", h, labels=("Transfer",)); eid += 1
        g.add_edge(f"e{eid}", "a0", h, labels=("Transfer",)); eid += 1
        g.add_edge(f"e{eid}", h, "a0", labels=("Transfer",)); eid += 1
        g.add_edge(f"e{eid}", h, accs[min(n_hubs + idx, n_accounts - 1)], labels=("Guarantee",)); eid += 1

    n_guar = max(20, n_transfers // 10)
    while eid < n_transfers:
        u = rng.choice(hubs) if rng.random() < 0.4 else rng.choice(accs)
        v = rng.choice(hubs if rng.random() < 0.45 else accs)
        g.add_edge(f"e{eid}", u, v, labels=("Transfer",))
        eid += 1
    for _ in range(n_guar):
        u = rng.choice(accs)
        v = rng.choice(accs)
        g.add_edge(f"e{eid}", u, v, labels=("Guarantee",))
        eid += 1
    return g, "a0"


def render_workload_query(
    dialect_kind: str,
    anchor: str,
    segments: list[tuple[str, int, int | None]],
    restrictor: str,
    selector: str,
    node_label: str = "Entity",
    count_only: bool = True,
) -> str | None:
    """Render an ISO GPML / SQL-PGQ / Cypher workload query across engine dialects.

    `segments`: list of `(edge_label, lo, hi)` (`hi=None` means unbounded `*lo..`).
    When `count_only=True`, returns `count(*)` (or `s, t` in SQL/PGQ `COUNT(*)`) so
    query-execution engine time is isolated from JSON/socket serialization of millions
    of rows; we also support `count_only=False` for exact endpoint-multiset checks.
    """
    has_unb = any(hi is None for _, _, hi in segments)
    if restrictor == "WALK" and selector == "ALL" and has_unb:
        return None

    r_kw = "" if restrictor == "WALK" else restrictor
    s_kw = "" if selector == "ALL" else selector

    if dialect_kind == "pgq":
        # DuckPGQ SQL/PGQ supports single & multi-segment quantified patterns in GRAPH_TABLE
        if restrictor in ("TRAIL", "ACYCLIC", "SIMPLE"):
            # DuckPGQ accepts WALK/ANY SHORTEST/ALL SHORTEST; probe non-WALK keywords directly
            pass
        pref = (" ".join(x for x in (s_kw, r_kw) if x)).strip()
        pref = (pref + " ") if pref else ""
        seg_sql = []
        for idx, (el, lo, hi) in enumerate(segments):
            q_str = f"{{{lo},{hi}}}" if hi is not None else ("*" if lo == 0 else ("+" if lo == 1 else f"{{{lo},}}"))
            nxt_v = "y" if idx == len(segments) - 1 else f"m{idx}"
            seg_sql.append(f"-[e{idx}:{el}]->{q_str}({nxt_v}:{node_label})")
        pat_sql = f"(x:{node_label})" + "".join(seg_sql)
        ret = "SELECT count(*) AS cnt" if count_only else "SELECT s, t"
        return (
            f"FROM GRAPH_TABLE(g MATCH {pref}{pat_sql} "
            f"WHERE x.eid='{anchor}' COLUMNS (x.eid AS s, y.eid AS t)) {ret}"
        )

    if dialect_kind == "cypher_gql_legacy":
        # Samyama-Graph / Grafeo GQL prefix + legacy Cypher `*lo..hi`
        p_leg = (" ".join(x for x in (s_kw, restrictor) if x)).strip()
        p_leg = (p_leg + " ") if p_leg else ""
        seg_cyp = []
        for idx, (el, lo, hi) in enumerate(segments):
            if lo == 1 and hi == 1:
                q_str = ""
            elif hi is None:
                q_str = f"*{lo}.."
            else:
                q_str = f"*{lo}..{hi}"
            nxt_v = f"(y:{node_label})" if idx == len(segments) - 1 else f"(:{node_label})"
            seg_cyp.append(f"-[:{el}{q_str}]->{nxt_v}")
        pat_cyp = f'(x:{node_label} {{eid: "{anchor}"}})' + "".join(seg_cyp)
        ret = "RETURN count(y) AS cnt" if count_only else "RETURN x.eid AS s, y.eid AS t"
        return f"MATCH {p_leg}{pat_cyp} {ret}"

    if dialect_kind == "cypher_qpp":
        # Neo4j 2026 GQL Path Modes + Quantified Path Patterns
        r_neo = "REPEATABLE ELEMENTS" if restrictor == "WALK" else ("DIFFERENT RELATIONSHIPS" if restrictor == "TRAIL" else r_kw)
        p_qpp = (" ".join(x for x in (s_kw, r_neo) if x)).strip()
        p_qpp = (p_qpp + " ") if p_qpp else ""
        parts = [f"(x:{node_label} {{eid: '{anchor}'}})"]
        for idx, (el, lo, hi) in enumerate(segments):
            end_v = f"(y:{node_label})" if idx == len(segments) - 1 else f"(m{idx}:{node_label})"
            if lo == 1 and hi == 1:
                parts.append(f"-[:{el}]->{end_v}")
            else:
                hi_s = "" if hi is None else str(hi)
                parts.append(f" (()-[:{el}]->()){{{lo},{hi_s}}} {end_v}")
        ret = "RETURN count(y) AS cnt" if count_only else "RETURN x.eid AS s, y.eid AS t"
        return f"MATCH {p_qpp}{''.join(parts)} {ret}"

    if dialect_kind == "cypher_common":
        # OpenCypher engines without GQL path-mode prefixes (Kuzu, LadybugDB, Neo4j 5.26, Memgraph, FalkorDB):
        # Unannotated Cypher natively defaults to TRAIL (or set-reachability in Kuzu/LadybugDB) under ALL,
        # and shortestPath / allShortestPaths for single-segment shortest!
        if restrictor not in ("TRAIL", "WALK"):
            return None
        if selector in ("ALL SHORTEST", "ANY SHORTEST") and len(segments) == 1 and segments[0][1] <= 1:
            fn = "allShortestPaths" if selector == "ALL SHORTEST" else "shortestPath"
            el, lo, hi = segments[0]
            hi_s = "" if hi is None else str(hi)
            q_str = f"*{lo}..{hi_s}" if not (lo == 1 and hi == 1) else ""
            ret = "RETURN count(p) AS cnt" if count_only else "RETURN x.eid AS s, y.eid AS t"
            return f"MATCH p = {fn}((x:{node_label} {{eid: '{anchor}'}})-[:{el}{q_str}]->(y:{node_label})) {ret}"
        if selector != "ALL":
            return None
        seg_cyp = []
        for idx, (el, lo, hi) in enumerate(segments):
            hi_s = "" if hi is None else str(hi)
            q_str = "" if (lo == 1 and hi == 1) else f"*{lo}..{hi_s}"
            nxt_v = f"(y:{node_label})" if idx == len(segments) - 1 else f"(:{node_label})"
            seg_cyp.append(f"-[:{el}{q_str}]->{nxt_v}")
        pat_cyp = f"(x:{node_label} {{eid: '{anchor}'}})" + "".join(seg_cyp)
        ret = "RETURN count(y) AS cnt" if count_only else "RETURN x.eid AS s, y.eid AS t"
        return f"MATCH {pat_cyp} {ret}"

    return None
