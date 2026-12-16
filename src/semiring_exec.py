"""Vectorized Semiring & Stratified Bitmask-Automaton GPML Executors.

Implements the two algorithmic pillars of Flagship IDEA-FLAG-01:
  1. Tropical-Counting Semiring Product-Automaton Executor for WALK (`ALL`, `ANY`,
     `ALL SHORTEST`, `ANY SHORTEST`):
       - Exploits Markovian Bellman Optimality on the Segment Product Graph G x A_P:
         under `ALL SHORTEST` / `ANY SHORTEST`, each product state `(node, q)` is
         expanded ONLY at its minimum BFS depth `d[node, q]`, computing exact ISO
         endpoint-partitioned shortest multiplicities and predecessor-DAG Level-2
         witnesses in O(|Q_P| * (|V| + |E|)) per anchor node.
       - Under bounded `WALK ALL`, propagates integer multiplicity vectors across
         layered product frontiers in O(K * |Q_P| * |E|) with zero intermediate
         path-object allocations for Level-1 endpoint counts.
  2. Whole-Path Stratified Bitmask-Automaton Executor for `TRAIL`, `ACYCLIC`, and
     closed-cycle `SIMPLE` (`ALL`, `ANY`, `ALL SHORTEST`, `ANY SHORTEST`):
       - Evaluates multi-segment patterns `N_0 . S_1 ... S_m` over the whole path
         using integer bitmasks (`edge_mask`, `node_mask`), reverse-distance
         lookahead bounds, and length-stratified BFS early-stopping.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Optional

from gpml_ref import (
    Path,
    PathPattern,
    QuantifiedSegment,
    SelectorResult,
    UNBOUNDED,
    apply_selector,
)
from graph import PropertyGraph


@dataclass(frozen=True)
class AutomatonStep:
    seg_idx: int
    next_state: int
    completes_segment: bool


class SegmentAutomaton:
    """Epsilon-free compiled counter automaton A_P for `S_0 ... S_{m-1}`."""

    def __init__(self, graph: PropertyGraph, pat: PathPattern):
        self.pat = pat
        self.m = len(pat.segments)
        # States:
        #   boundary states B_j (0 <= j <= m): ready to start segment j (B_m = accept).
        #   interior states I_{j, r} (1 <= r <= cap_j): inside segment j after r edges.
        self.boundary_state: list[int] = [0] * (self.m + 1)
        self.interior_state: list[dict[int, int]] = [{} for _ in range(self.m)]
        self.steps_from: list[list[AutomatonStep]] = []

        idx = 0
        for j in range(self.m + 1):
            self.boundary_state[j] = idx
            self.steps_from.append([])
            idx += 1

        for j, seg in enumerate(pat.segments):
            if seg.hi == UNBOUNDED:
                if pat.restrictor != "WALK" or "SHORTEST" not in pat.selector:
                    # Bounded by graph size under TRAIL/ACYCLIC/SIMPLE
                    cap = len(graph.edges) if pat.restrictor == "TRAIL" else len(graph.nodes)
                    saturates = False
                else:
                    cap = max(seg.lo, 1)
                    saturates = True
            else:
                cap = seg.hi
                saturates = False

            for r in range(1, cap + 1):
                self.interior_state[j][r] = idx
                self.steps_from.append([])
                idx += 1

            if cap >= 1:
                b_j = self.boundary_state[j]
                s_1 = self.interior_state[j][1]
                self.steps_from[b_j].append(AutomatonStep(j, s_1, 1 >= seg.lo))
                for r in range(1, cap + 1):
                    s_r = self.interior_state[j][r]
                    if r < cap:
                        s_nxt = self.interior_state[j][r + 1]
                        self.steps_from[s_r].append(AutomatonStep(j, s_nxt, (r + 1) >= seg.lo))
                    elif saturates:
                        self.steps_from[s_r].append(AutomatonStep(j, s_r, True))

        self.num_states = idx
        self.accept_state = self.boundary_state[self.m]

    def zero_hop_closure(self, graph: PropertyGraph, node_id: str, start_b_seg: int) -> list[int]:
        """All boundary states B_k (k >= start_b_seg) reachable via 0-hop `lo == 0` segments.

        Returns a list (preserving multiplicity if ever branched, here deterministic chain
        along `lo == 0` segments whose node predicate matches `node_id`).
        """
        out = [self.boundary_state[start_b_seg]]
        cur_seg = start_b_seg
        node = graph.nodes[node_id]
        while cur_seg < self.m:
            seg = self.pat.segments[cur_seg]
            if seg.lo == 0 and seg.node.matches(node):
                cur_seg += 1
                out.append(self.boundary_state[cur_seg])
            else:
                break
        return out


def semiring_walk_counts_only(graph: PropertyGraph, pat: PathPattern) -> dict[tuple[str, str], int]:
    """Level-1 `(start, end) -> multiplicity` using pure Tropical-Counting Semiring arrays.

    Allocates ZERO `Path` objects. Works for `WALK` with `ALL` (bounded), `ANY`,
    `ALL SHORTEST`, and `ANY SHORTEST` (bounded or unbounded).
    """
    if pat.restrictor != "WALK":
        raise ValueError("semiring_walk_counts_only requires WALK restrictor")
    if pat.selector == "ALL" and any(s.hi == UNBOUNDED for s in pat.segments):
        raise ValueError("unbounded WALK ALL is infinite per ISO Sec. 5")

    aut = SegmentAutomaton(graph, pat)
    # Pre-filter valid transitions per `(seg_idx, u) -> list[(edge_id, v, node_matches)]`
    seg_adj: list[dict[str, list[tuple[str, str, bool]]]] = []
    for seg in pat.segments:
        adj: dict[str, list[tuple[str, str, bool]]] = {nid: [] for nid in graph.nodes}
        for nid in graph.nodes:
            for e, to in graph.incident(nid, seg.edge.direction):
                if seg.edge.matches(e):
                    adj[nid].append((e.id, to, seg.node.matches(graph.nodes[to])))
        seg_adj.append(adj)

    starts = [n.id for n in graph.nodes.values() if pat.start.matches(n)]
    totals: dict[tuple[str, str], int] = {}

    if pat.selector in ("ALL SHORTEST", "ANY SHORTEST"):
        # Product-graph Bellman-Optimal Layered BFS: O(|Q_P| * (|V| + |E|)) per start s
        for s in starts:
            dist: dict[tuple[str, int], int] = {}
            ways: dict[tuple[str, int], int] = {}
            best_end_len: dict[str, int] = {}
            end_ways: dict[str, int] = {}

            layer: list[tuple[str, int]] = []
            for b_state in aut.zero_hop_closure(graph, s, 0):
                key = (s, b_state)
                if key not in dist:
                    dist[key] = 0
                    ways[key] = 0
                    layer.append(key)
                ways[key] += 1
                if b_state == aut.accept_state:
                    best_end_len[s] = 0
                    end_ways[s] = end_ways.get(s, 0) + 1

            depth = 0
            while layer:
                depth += 1
                nxt_layer: list[tuple[str, int]] = []
                for u, q in layer:
                    w_uq = ways[(u, q)]
                    for step in aut.steps_from[q]:
                        for _eid, v, node_ok in seg_adj[step.seg_idx][u]:
                            targets = [step.next_state]
                            if step.completes_segment and node_ok:
                                targets.extend(aut.zero_hop_closure(graph, v, step.seg_idx + 1))
                            for tq in targets:
                                if tq == aut.accept_state:
                                    prev = best_end_len.get(v)
                                    if prev is None or depth < prev:
                                        best_end_len[v] = depth
                                        end_ways[v] = w_uq
                                    elif depth == prev:
                                        end_ways[v] += w_uq
                                    continue
                                nkey = (v, tq)
                                prev_d = dist.get(nkey)
                                if prev_d is None:
                                    dist[nkey] = depth
                                    ways[nkey] = w_uq
                                    nxt_layer.append(nkey)
                                elif prev_d == depth:
                                    ways[nkey] += w_uq
                layer = nxt_layer

            for end_n, cnt in end_ways.items():
                totals[(s, end_n)] = 1 if pat.selector == "ANY SHORTEST" else cnt
        return totals

    # Bounded `WALK ALL` or `WALK ANY`: pure Counting-Semiring frontier vector propagation
    max_horizon = sum(s.hi for s in pat.segments)
    for s in starts:
        frontier: dict[tuple[str, int], int] = {}
        end_counts: dict[str, int] = {}
        for b_state in aut.zero_hop_closure(graph, s, 0):
            if b_state == aut.accept_state:
                end_counts[s] = end_counts.get(s, 0) + 1
            else:
                frontier[(s, b_state)] = frontier.get((s, b_state), 0) + 1

        for _d in range(1, max_horizon + 1):
            if not frontier:
                break
            nxt: dict[tuple[str, int], int] = {}
            for (u, q), w_uq in frontier.items():
                for step in aut.steps_from[q]:
                    for _eid, v, node_ok in seg_adj[step.seg_idx][u]:
                        if step.next_state != aut.accept_state:
                            nxt[(v, step.next_state)] = nxt.get((v, step.next_state), 0) + w_uq
                        if step.completes_segment and node_ok:
                            for b_state in aut.zero_hop_closure(graph, v, step.seg_idx + 1):
                                if b_state == aut.accept_state:
                                    end_counts[v] = end_counts.get(v, 0) + w_uq
                                else:
                                    nxt[(v, b_state)] = nxt.get((v, b_state), 0) + w_uq
            frontier = nxt

        for end_n, cnt in end_counts.items():
            totals[(s, end_n)] = 1 if pat.selector == "ANY" else cnt
    return totals


def semiring_walk_match(graph: PropertyGraph, pat: PathPattern) -> SelectorResult:
    """Level-2 full-path Tropical-Counting Predecessor-DAG evaluator for WALK.

    For `ALL SHORTEST` / `ANY SHORTEST`, expands each product state `(node, q)` at most
    once at its minimum depth `d[node, q]`, storing predecessor DAG edges and backtracking
    ONLY optimal shortest witnesses (never enumerating non-shortest exponential walks).
    """
    if pat.restrictor != "WALK":
        raise ValueError("semiring_walk_match requires WALK restrictor")
    if pat.selector in ("ALL", "ANY") and any(s.hi == UNBOUNDED for s in pat.segments):
        raise ValueError("unbounded WALK non-shortest has no finite reference oracle")

    aut = SegmentAutomaton(graph, pat)
    seg_adj: list[dict[str, list[tuple[str, str, bool]]]] = []
    for seg in pat.segments:
        adj: dict[str, list[tuple[str, str, bool]]] = {nid: [] for nid in graph.nodes}
        for nid in graph.nodes:
            for e, to in graph.incident(nid, seg.edge.direction):
                if seg.edge.matches(e):
                    adj[nid].append((e.id, to, seg.node.matches(graph.nodes[to])))
        seg_adj.append(adj)

    starts = [n.id for n in graph.nodes.values() if pat.start.matches(n)]

    if pat.selector in ("ALL SHORTEST", "ANY SHORTEST"):
        all_shortest_paths: list[Path] = []
        for s in starts:
            dist: dict[tuple[str, int], int] = {}
            # preds[(v, q)] = list of `(u, prev_q, eid)` along tight shortest DAG edges
            preds: dict[tuple[str, int], list[tuple[str, int, str]]] = {}
            init_mult: dict[tuple[str, int], int] = {}
            best_end_len: dict[str, int] = {}
            end_preds: dict[str, list[tuple[str, int, Optional[str]]]] = {}

            layer: list[tuple[str, int]] = []
            for b_state in aut.zero_hop_closure(graph, s, 0):
                if b_state == aut.accept_state:
                    best_end_len[s] = 0
                    end_preds.setdefault(s, []).append((s, -1, None))
                else:
                    key = (s, b_state)
                    if key not in dist:
                        dist[key] = 0
                        preds[key] = []
                        layer.append(key)
                    init_mult[key] = init_mult.get(key, 0) + 1

            depth = 0
            while layer:
                depth += 1
                nxt_layer: list[tuple[str, int]] = []
                for u, q in layer:
                    for step in aut.steps_from[q]:
                        for eid, v, node_ok in seg_adj[step.seg_idx][u]:
                            targets = [step.next_state]
                            if step.completes_segment and node_ok:
                                targets.extend(aut.zero_hop_closure(graph, v, step.seg_idx + 1))
                            for tq in targets:
                                if tq == aut.accept_state:
                                    prev = best_end_len.get(v)
                                    if prev is None or depth < prev:
                                        best_end_len[v] = depth
                                        end_preds[v] = [(u, q, eid)]
                                    elif depth == prev:
                                        end_preds[v].append((u, q, eid))
                                    continue
                                nkey = (v, tq)
                                prev_d = dist.get(nkey)
                                if prev_d is None:
                                    dist[nkey] = depth
                                    preds[nkey] = [(u, q, eid)]
                                    nxt_layer.append(nkey)
                                elif prev_d == depth:
                                    preds[nkey].append((u, q, eid))
                layer = nxt_layer

            def backtrack_state(node: str, q_st: int) -> list[Path]:
                if dist[(node, q_st)] == 0:
                    base = [Path((s,), ())] * init_mult.get((node, q_st), 0)
                    # Also include any same-depth=0 chain? No, depth==0 only comes from init_mult!
                    return base
                res: list[Path] = []
                for pu, pq, peid in preds[(node, q_st)]:
                    for prefix in backtrack_state(pu, pq):
                        res.append(prefix.extend(peid, node))
                return res

            for end_v, ep_list in end_preds.items():
                for pu, pq, peid in ep_list:
                    if peid is None:
                        all_shortest_paths.append(Path((s,), ()))
                    else:
                        for prefix in backtrack_state(pu, pq):
                            all_shortest_paths.append(prefix.extend(peid, end_v))

        return apply_selector(all_shortest_paths, pat.selector)

    # Bounded WALK ALL / ANY via stratified automaton
    return stratified_automaton_match(graph, pat)


def stratified_automaton_match(graph: PropertyGraph, pat: PathPattern) -> SelectorResult:
    """Whole-Path Stratified Bitmask-Automaton Executor for TRAIL, ACYCLIC, SIMPLE (and bounded WALK).

    Enforces whole-path bitmask invariants across arbitrary multi-segment concatenations
    `N_0 . S_1 ... S_m`, with length-ordered BFS stratification so `ALL SHORTEST` /
    `ANY SHORTEST` prune per-target search past minimum admissible depth.
    """
    aut = SegmentAutomaton(graph, pat)
    node_bit = {nid: (1 << i) for i, nid in enumerate(graph.nodes)}
    edge_bit = {eid: (1 << i) for i, eid in enumerate(graph.edges)}

    seg_adj: list[dict[str, list[tuple[str, int, str, int, bool]]]] = []
    for seg in pat.segments:
        adj: dict[str, list[tuple[str, int, str, int, bool]]] = {nid: [] for nid in graph.nodes}
        for nid in graph.nodes:
            for e, to in graph.incident(nid, seg.edge.direction):
                if seg.edge.matches(e):
                    adj[nid].append((e.id, edge_bit[e.id], to, node_bit[to], seg.node.matches(graph.nodes[to])))
        seg_adj.append(adj)

    # Reverse-distance lower bound: minimum edges needed from `(node, state)` to reach `accept_state`
    rev_adj: dict[tuple[str, int], list[tuple[str, int]]] = {}
    accept_seeds: deque[tuple[str, int]] = deque()
    rem_lb: dict[tuple[str, int], int] = {}
    for nid in graph.nodes:
        key = (nid, aut.accept_state)
        rem_lb[key] = 0
        accept_seeds.append(key)
    for q in range(aut.num_states):
        for step in aut.steps_from[q]:
            for u, nbrs in seg_adj[step.seg_idx].items():
                for _eid, _eb, v, _vb, node_ok in nbrs:
                    targets = [step.next_state]
                    if step.completes_segment and node_ok:
                        targets.extend(aut.zero_hop_closure(graph, v, step.seg_idx + 1))
                    for tq in targets:
                        rev_adj.setdefault((v, tq), []).append((u, q))
    while accept_seeds:
        cur = accept_seeds.popleft()
        d_cur = rem_lb[cur]
        for prev in rev_adj.get(cur, ()):
            if prev not in rem_lb:
                rem_lb[prev] = d_cur + 1
                accept_seeds.append(prev)

    if any(s.hi == UNBOUNDED for s in pat.segments):
        if pat.restrictor == "TRAIL":
            max_total_hops = len(graph.edges)
        elif pat.restrictor in ("ACYCLIC", "SIMPLE"):
            max_total_hops = len(graph.nodes)
        elif "SHORTEST" in pat.selector:
            max_total_hops = len(graph.nodes) * aut.num_states
        else:
            raise ValueError("unbounded WALK non-shortest has no finite oracle")
    else:
        max_total_hops = sum(s.hi for s in pat.segments)

    restrictor = pat.restrictor
    is_shortest = "SHORTEST" in pat.selector
    starts = [n.id for n in graph.nodes.values() if pat.start.matches(n)]
    collected: list[Path] = []

    for s in starts:
        s_bit = node_bit[s]
        best_len: dict[str, int] = {}
        # state tuple: (u, q, e_mask, interior_n_mask, path)
        layer: list[tuple[str, int, int, int, Path]] = []
        base_path = Path((s,), ())
        for b_state in aut.zero_hop_closure(graph, s, 0):
            if b_state == aut.accept_state:
                collected.append(base_path)
                best_len[s] = 0
            elif (s, b_state) in rem_lb and rem_lb[(s, b_state)] <= max_total_hops:
                layer.append((s, b_state, 0, s_bit, base_path))

        depth = 0
        while layer and depth < max_total_hops:
            depth += 1
            nxt_layer: list[tuple[str, int, int, int, Path]] = []
            for u, q, emask, nmask, p in layer:
                for step in aut.steps_from[q]:
                    for eid, ebit, v, vbit, node_ok in seg_adj[step.seg_idx][u]:
                        if restrictor == "TRAIL" and (emask & ebit):
                            continue
                        if restrictor == "ACYCLIC" and (nmask & vbit):
                            continue
                        if restrictor == "SIMPLE":
                            # `nmask` holds all visited vertices `n_0 .. n_{d-1}`.
                            # Interior vertices are `n_1 .. n_{d-1} = nmask & ~s_bit`.
                            if vbit & (nmask & ~s_bit):
                                continue
                        closed_on_source = (restrictor == "SIMPLE" and v == s)
                        new_p = p.extend(eid, v)
                        new_emask = emask | ebit
                        new_nmask = nmask | vbit

                        if step.completes_segment and node_ok:
                            for b_state in aut.zero_hop_closure(graph, v, step.seg_idx + 1):
                                if b_state == aut.accept_state:
                                    prev_b = best_len.get(v)
                                    if not is_shortest or prev_b is None or depth <= prev_b:
                                        if prev_b is None or depth < prev_b:
                                            best_len[v] = depth
                                        collected.append(new_p)
                                elif not closed_on_source and depth < max_total_hops:
                                    lb = rem_lb.get((v, b_state))
                                    if lb is not None and depth + lb <= max_total_hops:
                                        nxt_layer.append((v, b_state, new_emask, new_nmask, new_p))

                        if step.next_state != aut.accept_state and not closed_on_source and depth < max_total_hops:
                            lb = rem_lb.get((v, step.next_state))
                            if lb is not None and depth + lb <= max_total_hops:
                                nxt_layer.append((v, step.next_state, new_emask, new_nmask, new_p))
            layer = nxt_layer

    return apply_selector(collected, pat.selector)
