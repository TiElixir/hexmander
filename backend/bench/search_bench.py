"""Steps per second of the search at H3 res 7, from a seeded random plan, one case at a time.

    docker compose exec api python bench/search_bench.py                          # UP 80 and 400 seats, hybrid and pair_recom
    docker compose exec api python bench/search_bench.py --cases up80 --steps 300

Each row is measured alone, one after the other, on an otherwise idle machine: the script refuses to start while a run
is queued or running (`--force` to override) and prints the 1-minute load average so a busy machine shows. Do not run it
beside pytest or another benchmark.

The start is the plan `seed.initial_plan` draws for `--seed` (the same plan every time), inside the tolerance, so the
flips are active from the first step. `--steps` is the length of the run, and the temperature schedule is the default
one stretched over it, so the rate is an average over the whole schedule. The columns are steps per second, flip
tries per second (hybrid only), seconds per 1,000 steps and the time 20,000 steps (the default run in the README)
would take at that rate.
"""

import argparse
import os
import platform
import time

from hexmander.db import connect
from hexmander.districting import graph as graphs
from hexmander.districting import seed as seeding
from hexmander.geo import store as geo_store
from hexmander.optimize import base
from hexmander.optimize.anneal import Annealer, AnnealParams
from hexmander.voters import store as voters_store

CASES = {  # name: (state, scenario id, seats, steps to time)
    "up80": ("UP", 137, 80, 600),
    "up400": ("UP", 137, 400, 600),
    "br40": ("BR", 135, 40, 600),
    "br243": ("BR", 135, 243, 1000),
}


def cpu() -> str:
    model = platform.processor() or "unknown"
    try:
        with open("/proc/cpuinfo") as f:
            model = next(line.split(":", 1)[1].strip() for line in f if line.startswith("model name"))
    except (OSError, StopIteration):
        pass
    return f"{model}, {os.cpu_count()} logical cores"


def busy(conn) -> list[tuple[int, str]]:
    return conn.execute("SELECT id, status FROM runs WHERE status IN ('queued', 'running')").fetchall()


def measure(name: str, proposal: str, steps: int | None, seed: int, tolerance: float, objective: str) -> dict:
    state, scenario, seats, default_steps = CASES[name]
    steps = steps or default_steps
    with connect() as conn:
        pop, nda, india = voters_store.load_vote_arrays(conn, scenario)
        neighbours = geo_store.load_neighbours(conn, state, 7)
    drawn = time.monotonic()
    plan = seeding.initial_plan(graphs.build_graph(neighbours, pop), seats, tolerance, seed)
    draw_s = time.monotonic() - drawn
    opt = Annealer()
    opt.init(
        base.Instance.build(neighbours, pop, nda, india, plan.assignment, seats),
        AnnealParams(objective=objective, steps=steps, seed=seed, tolerance=tolerance, proposal=proposal),
    )
    start = opt.metrics()["seats"]
    began = time.perf_counter()
    while not opt.done:
        opt.step()
    wall = time.perf_counter() - began
    end = opt.metrics()
    rate = steps / wall
    return {
        "case": f"{state} {seats} seats ({len(pop):,} hexes)",
        "move": proposal,
        "steps": steps,
        "wall": wall,
        "steps_per_s": rate,
        "flip_tries_per_s": end["counts"]["flip_tries"] / wall,
        "s_per_1000": 1000.0 / rate,
        "run_20000_s": 20000.0 / rate,
        "draw_s": draw_s,
        "seats": f"{start['NDA']} -> {end['seats']['NDA']}",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", default="up80,up400", help=f"comma list of {sorted(CASES)}")
    ap.add_argument("--proposals", default="hybrid,pair_recom")
    ap.add_argument("--steps", type=int, help="steps to time per row (default depends on the case)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--tolerance", type=float, default=0.10)
    ap.add_argument("--objective", default="favour_nda")
    ap.add_argument("--force", action="store_true", help="measure even if a run is queued or running")
    args = ap.parse_args()

    with connect() as conn:
        pending = busy(conn)
    if pending and not args.force:
        raise SystemExit(f"runs are queued or running: {pending}. A benchmark must be alone; wait, or pass --force")
    print(f"machine: {cpu()}; load average {os.getloadavg()[0]:.2f}; python {platform.python_version()}")
    rows = []
    for name in args.cases.split(","):
        for proposal in args.proposals.split(","):
            row = measure(name, proposal, args.steps, args.seed, args.tolerance, args.objective)
            rows.append(row)
            print(f"  done {row['case']} {proposal}: {row['steps_per_s']:.2f} steps/s", flush=True)
    print()
    print("| Case | Move | Steps timed | Steps/s | Flip tries/s | s per 1,000 steps | 20,000 steps | Random draw | NDA seats |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in rows:
        tries = f"{r['flip_tries_per_s']:,.0f}" if r["flip_tries_per_s"] else "-"
        print(
            f"| {r['case']} | {r['move']} | {r['steps']} | {r['steps_per_s']:.2f} | {tries} | {r['s_per_1000']:.0f} s "
            f"| {r['run_20000_s'] / 60:.0f} min ({r['run_20000_s']:,.0f} s) | {r['draw_s']:.1f} s | {r['seats']} |"
        )


if __name__ == "__main__":
    main()
