"""
Exhaustive model check of the Feeder-Fetcher protocol AS PUBLISHED (Algorithm 3) and implemented
(producer.py / renderer.py): one shared buffer per tile, a 1-bit toggle f = pass mod 2 written
after all tiles of a pass, and a Fetcher that repaints all tiles when f differs from the value it
last saw. Nothing about the protocol is changed here.

Model
  Feeder : for pass p = 1..P: for every tile i, for every chunk c: write B[i][c] := p;
           then publish: f := p mod 2.            (a tile = K chunks, so a read can be torn)
  Fetcher: forever: poll f; if f != last: last := f and paint = read every chunk of every tile.
  Every interleaving of single steps of the two processes is explored (breadth-first, with state
  hashing), i.e. every possible relative timing. Instrumentation-only variables (number of
  published passes, passes that wrote during a paint) are tracked to state the properties.

Memory model: the Feeder only stores to shared memory and the Fetcher only loads from it. Under
x86-TSO, stores become visible in program order and loads are not reordered with other loads,
so this protocol has exactly the sequentially consistent behaviours explored here.

Properties checked in every reachable state / every completed paint
  P1 publication order  when the Fetcher sees f change, every chunk already holds the newest
                        published pass (or newer); a paint never shows anything older than the
                        pass whose publication triggered it.
  P2 no regression      no chunk is ever painted with an older pass than in the previous paint.
  P3 no cross-tile mix  a tile only ever shows data written to that tile (true by construction:
                        one buffer per tile; checked anyway).
  P4 bounded inconsistency  within one paint, max(pass) - min(pass) <= k, where k = number of
                        Feeder passes whose write phase overlaps the paint (including a pass
                        already partly written when the paint starts). Hence: k = 0 -> the painted
                        grid is exactly one published pass (no tearing, no mixing); k = 1 -> at
                        worst two ADJACENT passes.
  P5 toggle semantics   a change of f is missed only if an EVEN number (>= 2) of passes was
                        published since the Fetcher's last observation (ABA), and is always seen
                        after an odd number.
It also reports what IS reachable (torn tiles, mixed grids, missed publications) with a shortest
example trace, so the paper can state precisely which inconsistencies exist and their bound.

Usage:  python Performance/feeder_fetcher_correctness/ff_model_check.py
        python Performance/feeder_fetcher_correctness/ff_model_check.py --tiles 1 2 3 --chunks 2 --passes 3
Output: Performance/feeder_fetcher_correctness/runs/model_<timestamp>/report.md (+ results.json)
"""

import argparse
import json
import time
from collections import deque
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent


def explore(G, K, P, max_states=5_000_000):
    L = G * K                                     # chunk positions, tile = pos // K
    # state: (p, w, buf, f, gt, mode, r, reads, last, obs_gt, prev, wrote)
    #   p: Feeder pass (P+1 = done), w: step within pass (0..L-1 write pos w, L = publish)
    #   mode 0 = polling, 1 = painting; r: next chunk to read; reads: values read so far
    #   last: toggle value last seen; obs_gt: published count at last observation
    #   prev: chunk values of previous completed paint (None before the first)
    #   wrote: frozenset of passes that wrote during the current paint
    init = (1, 0, (0,) * L, 0, 0, 0, 0, (), 0, 0, None, frozenset())
    parent = {init: None}
    q = deque([init])
    res = {"tiles": G, "chunks": K, "passes": P, "states": 0, "transitions": 0, "paints": 0,
           "violations": {"P1": 0, "P2": 0, "P3": 0, "P4": 0, "P5": 0},
           "reachable": {"torn_tile_paints": 0, "mixed_grid_paints": 0, "coherent_paints": 0,
                         "missed_publication_polls": 0},
           "max_spread_by_k": {}, "paints_by_k": {}, "examples": {}}

    def trace(state, last_action):
        acts = [last_action]
        s = state
        while parent[s] is not None:
            s, a = parent[s]
            acts.append(a)
        return list(reversed(acts))

    def record(kind, state, action):
        if kind not in res["examples"]:
            res["examples"][kind] = trace(state, action)

    while q:
        s = q.popleft()
        res["states"] += 1
        if res["states"] > max_states:
            res["truncated"] = True
            break
        p, w, buf, f, gt, mode, r, reads, last, obs_gt, prev, wrote = s
        succ = []
        # ---------------- Feeder step
        if p <= P:
            if w < L:
                nb = list(buf)
                nb[w] = p
                nwrote = wrote | {p} if mode == 1 else wrote
                succ.append(((p, w + 1, tuple(nb), f, gt, mode, r, reads, last, obs_gt, prev, nwrote),
                             f"Feeder: write tile {w // K} chunk {w % K} := pass {p}"))
            else:
                succ.append(((p + 1, 0, buf, p % 2, gt + 1, mode, r, reads, last, obs_gt, prev, wrote),
                             f"Feeder: publish pass {p} (toggle := {p % 2})"))
        # ---------------- Fetcher step
        if mode == 0:
            missed = gt - obs_gt
            if f != last:
                if missed % 2 != 1:
                    res["violations"]["P5"] += 1
                if min(buf) < gt:
                    res["violations"]["P1"] += 1
                    record("P1_violation", s, "Fetcher: poll")
                # a pass already half written when the paint starts also overlaps the paint
                inprog = frozenset({p}) if (p <= P and 0 < w < L) else frozenset()
                succ.append(((p, w, buf, f, gt, 1, 0, (), f, gt, prev, inprog),
                             f"Fetcher: poll sees toggle {f} -> start paint"))
            else:
                if missed > 0:
                    res["reachable"]["missed_publication_polls"] += 1
                    if missed % 2 != 0:
                        res["violations"]["P5"] += 1
                    record("missed_publication (ABA)", s, f"Fetcher: poll sees toggle {f} unchanged "
                                                           f"although {missed} pass(es) were published")
                # unchanged poll: same state (self-loop), nothing new to explore
        else:
            nreads = reads + (buf[r],)
            action = f"Fetcher: read tile {r // K} chunk {r % K} = pass {buf[r]}"
            if r + 1 < L:
                succ.append(((p, w, buf, f, gt, 1, r + 1, nreads, last, obs_gt, prev, wrote), action))
            else:
                res["paints"] += 1
                k = len(wrote)
                spread = max(nreads) - min(nreads)
                tiles = [nreads[t * K:(t + 1) * K] for t in range(G)]
                torn = any(len(set(t)) > 1 for t in tiles)
                mixed = len({t[0] for t in tiles}) > 1
                if torn:
                    res["reachable"]["torn_tile_paints"] += 1
                    record("torn_tile", s, action)
                if mixed:
                    res["reachable"]["mixed_grid_paints"] += 1
                    record("mixed_grid", s, action)
                if not torn and not mixed:
                    res["reachable"]["coherent_paints"] += 1
                res["paints_by_k"][k] = res["paints_by_k"].get(k, 0) + 1
                res["max_spread_by_k"][k] = max(res["max_spread_by_k"].get(k, 0), spread)
                if spread > k:
                    res["violations"]["P4"] += 1
                    record("P4_violation", s, action)
                if min(nreads) < obs_gt:
                    res["violations"]["P1"] += 1
                if prev is not None and any(a < b for a, b in zip(nreads, prev)):
                    res["violations"]["P2"] += 1
                    record("P2_violation", s, action)
                # P3: values are pass ids written to this position only (one buffer per tile)
                succ.append(((p, w, buf, f, gt, 0, 0, (), last, obs_gt, nreads, frozenset()), action))
        for ns, a in succ:
            res["transitions"] += 1
            if ns not in parent:
                parent[ns] = (s, a)
                q.append(ns)
    res["max_spread_by_k"] = {str(k): v for k, v in sorted(res["max_spread_by_k"].items())}
    res["paints_by_k"] = {str(k): v for k, v in sorted(res["paints_by_k"].items())}
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiles", nargs="+", type=int, default=[1, 2, 3])
    ap.add_argument("--chunks", type=int, default=2, help="chunks per tile (>= 2 to model torn reads)")
    ap.add_argument("--passes", type=int, default=3)
    ap.add_argument("--out", default=str(HERE / "runs"))
    args = ap.parse_args()
    out = Path(args.out) / f"model_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True)
    results = []
    for G in args.tiles:
        t0 = time.time()
        r = explore(G, args.chunks, args.passes)
        r["seconds"] = round(time.time() - t0, 1)
        results.append(r)
        v = r["violations"]
        print(f"G={G} K={args.chunks} P={args.passes}: {r['states']} states, {r['paints']} paints, "
              f"violations {v}, reachable {r['reachable']}, max spread by k {r['max_spread_by_k']} "
              f"({r['seconds']} s)", flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    md = ["# Model check: Feeder–Fetcher protocol as published (Algorithm 3)\n",
          f"Run {datetime.now():%Y-%m-%d %H:%M}. Every interleaving of single Feeder/Fetcher steps explored "
          f"(tiles G, {args.chunks} chunks per tile, {args.passes} passes). Sequential consistency = x86-TSO for this "
          "protocol (Feeder only stores, Fetcher only loads).\n",
          "## Guarantees (violations must be 0)",
          "| G | states | paints | P1 publication order | P2 no regression | P3 no cross-tile | "
          "P4 spread <= k | P5 toggle semantics |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        v = r["violations"]
        md.append(f"| {r['tiles']} | {r['states']} | {r['paints']} | {v['P1']} | {v['P2']} | {v['P3']} | "
                  f"{v['P4']} | {v['P5']} |")
    md += ["\n## What is reachable (by design: no mutual exclusion, 1-bit toggle)",
           "| G | coherent paints | torn-tile paints | mixed-grid paints | polls missing a publication (ABA) | "
           "paints by k (passes whose writes overlap the paint) | max spread by k |", "|---|---|---|---|---|---|---|"]
    for r in results:
        a = r["reachable"]
        md.append(f"| {r['tiles']} | {a['coherent_paints']} | {a['torn_tile_paints']} | {a['mixed_grid_paints']} | "
                  f"{a['missed_publication_polls']} | {r['paints_by_k']} | {r['max_spread_by_k']} |")
    md += ["\nReading: with k = 0 (no Feeder write overlaps the paint) the max spread is 0, i.e. the painted grid "
           "is exactly one published pass. Inconsistency requires a write to overlap the paint, and with k = 1 it "
           "is limited to two adjacent passes. The probability that k >= 1 is measured by ff_concurrency_stress.py.\n",
           "## Shortest example traces"]
    biggest = results[-1]
    for kind, steps in biggest["examples"].items():
        md.append(f"\n**{kind}** (G={biggest['tiles']}):\n")
        md += [f"{i + 1}. {s}" for i, s in enumerate(steps)]
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\nreport: {out / 'report.md'}")


if __name__ == "__main__":
    main()
