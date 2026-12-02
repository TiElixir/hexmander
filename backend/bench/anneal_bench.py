"""Steps per second of the annealer and where the time goes.

    python bench/anneal_bench.py --run 45 --steps 200                  # start from the plan of run 45
    python bench/anneal_bench.py --plan 9 --scenario 35 --steps 200    # start from a stored real plan
    python bench/anneal_bench.py --run 44 --steps 2000 --objective favour_india --report

Run it alone: it measures wall time.
"""

import argparse
import time
from collections import defaultdict

import numpy as np

from hexmander.db import connect
from hexmander.districting import store
from hexmander.geo import plans as plan_store
from hexmander.geo import store as geo_store
from hexmander.optimize import base, proposals
from hexmander.optimize.anneal import Annealer, AnnealParams
from hexmander.voters import store as voters_store

spent: dict[str, float] = defaultdict(float)


def timed(owner, name, label):
    original = getattr(owner, name)

    def wrapper(*args, **kwargs):
        t = time.perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            spent[label] += time.perf_counter() - t

    setattr(owner, name, wrapper)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=int)
    ap.add_argument("--plan", type=int)
    ap.add_argument("--scenario", type=int)
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--objective", default="favour_nda")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--tolerance", type=float, default=0.1)
    ap.add_argument("--report", action="store_true", help="print the seats at the start and the end")
    ap.add_argument("--set", nargs="*", default=[], help="AnnealParams overrides, key=value")
    args = ap.parse_args()

    with connect() as conn:
        if args.run:
            run = store.get_run(conn, args.run)
            scenario_id, state, res, seats = run.scenario_id, run.state, run.res, run.seats
            latest = store.latest_result(conn, args.run, with_assignment=True)
            initial = store.unpack_assignment(latest[3])
        else:
            plan = plan_store.get(conn, args.plan)
            scenario_id, state, res, seats = args.scenario, plan.state, plan.res, plan.n_districts
            initial = plan_store.load_assignment(conn, args.plan)
        pop, nda, india = voters_store.load_vote_arrays(conn, scenario_id)
        neighbours = geo_store.load_neighbours(conn, state, res)

    extra = {k: type(getattr(AnnealParams, k))(v) if getattr(AnnealParams, k) is not None else v for k, v in (s.split("=") for s in args.set)}
    opt = Annealer()
    opt.init(
        base.Instance.build(neighbours, pop, nda, india, initial, seats),
        AnnealParams(objective=args.objective, steps=args.steps, seed=args.seed, tolerance=args.tolerance, **extra),
    )
    timed(proposals.PairRecom, "_region_graph", "region graph (numpy + networkx)")
    timed(proposals.Graph, "from_networkx", "gerrychain Graph.from_networkx")
    timed(proposals, "bipartition_tree", "bipartition_tree (spanning trees + cut search)")
    timed(base.PlanState, "apply", "state.apply")
    timed(base.PlanState, "commit", "state.commit")
    timed(proposals, "_pick_pair", "pick pair")
    start = opt.metrics()
    t = time.perf_counter()
    while not opt.done:
        opt.step()
    wall = time.perf_counter() - t
    end = opt.metrics()
    print(f"{state} res {res} seats {seats} hexes {len(pop)}: {args.steps} steps in {wall:.1f} s = {args.steps / wall:.1f} steps/s")
    for label, seconds in sorted(spent.items(), key=lambda kv: -kv[1]):
        print(f"  {label:50s} {seconds:7.2f} s  {seconds / wall:6.1%}")
    print(f"  {'everything else':50s} {wall - sum(spent.values()):7.2f} s  {1 - sum(spent.values()) / wall:6.1%}")
    print("  counts", end["counts"])
    if args.report:
        print(f"  start seats {start['seats']} feasible {start['feasible']}")
        print(f"  end   seats {end['seats']}  best {end['best_seats']} best feasible {end['best_feasible']}  kept area {end['mean_kept_area']:.3f}")


if __name__ == "__main__":
    main()
