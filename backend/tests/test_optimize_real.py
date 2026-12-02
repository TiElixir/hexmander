"""The acceptance check on the real Bihar grids: each objective moves NDA seats its own way from one start."""

import asyncio

import pytest

from hexmander.districting import store
from hexmander.worker import runs

pytestmark = pytest.mark.slow

SEED = 4_250_000_101  # test rows use seeds from 4e9 up and are removed afterwards (cascading to their runs)

# (grid resolution, seats, steps)
CASES = [(6, 30, 2500), (7, 40, 1500)]


@pytest.fixture(scope="module", autouse=True)
def cleanup(conn):
    yield
    conn.execute("DELETE FROM scenarios WHERE seed >= 4000000000")


@pytest.mark.parametrize("res, seats, steps", CASES, ids=[f"res{c[0]}" for c in CASES])
def test_favour_nda_raises_and_favour_india_lowers_nda_seats_from_the_same_start(client, conn, res, seats, steps):
    resp = client.post("/scenarios", json={"state": "BR", "res": res, "seed": SEED + res, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    scenario = resp.json()
    start = store.create_run(conn, scenario["id"], "initial", seats, 0.1, 11)
    assert asyncio.run(runs.execute(start.id)) == "done"

    final = {}
    for objective in ("favour_nda", "favour_india"):
        body = {
            "scenario_id": scenario["id"],
            "objective": objective,
            "initial_plan": {"kind": "run", "run_id": start.id},
            "steps": steps,
            "seed": 5,
        }
        run = client.post("/runs", json=body)
        assert run.status_code == 202, run.text
        assert asyncio.run(runs.execute(run.json()["id"])) == "done"
        view = client.get(f"/runs/{run.json()['id']}").json()
        assert view["feasible"] is True
        final[objective] = view["metrics"]

    initial = final["favour_nda"]["run"]["initial_seats"]
    assert final["favour_india"]["run"]["initial_seats"] == initial
    assert final["favour_nda"]["seats"]["NDA"] > initial["NDA"]
    assert final["favour_india"]["seats"]["NDA"] < initial["NDA"]


def test_an_expanded_real_assembly_plan_keeps_frame_zero_and_adds_the_seats(client, conn):
    plans = client.get("/plans", params={"state": "BR"}).json()
    plan = next(p for p in plans if p["level"] == "AC" and p["res"] == 7)
    resp = client.post("/scenarios", json={"state": "BR", "res": 7, "seed": SEED + 77, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    scenario = resp.json()
    base = client.post("/runs", json={"scenario_id": scenario["id"], "objective": "initial", "initial_plan": {"kind": "baseline", "plan_id": plan["id"]}}).json()
    assert asyncio.run(runs.execute(base["id"])) == "done"
    body = {"scenario_id": scenario["id"], "objective": "favour_nda", "initial_plan": {"kind": "run", "run_id": base["id"]}, "steps": 150, "new_seats": 20, "snapshot_steps": 50, "keyframe_every": 1}
    run = client.post("/runs", json=body)
    assert run.status_code == 202, run.text
    assert run.json()["seats"] == 263 and run.json()["base_seats"] == 243
    assert asyncio.run(runs.execute(run.json()["id"])) == "done"
    frames = client.get(f"/runs/{run.json()['id']}/frames").json()
    assert [f["districts"] for f in frames][:2] == [243, 263] and frames[-1]["districts"] == 263
    zero = client.get(f"/runs/{run.json()['id']}/frames/0/assignment").content
    assert zero == client.get(f"/runs/{base['id']}/assignment").content  # the real map, untouched
    view = client.get(f"/runs/{run.json()['id']}").json()
    info = view["metrics"]["run"]
    assert len(info["parents"]) == 20 and info["kept_area"][243:] == [None] * 20 and len(view["metrics"]["districts"]["population"]) == 263
    assert sum(info["initial_seats"].values()) == 243 and sum(view["metrics"]["seats"].values()) == 263


def test_after_a_repair_favour_nda_beats_the_repaired_plan_and_favour_india_stays_below_it(client, conn):
    """BR res 6: a plan that was feasible at 20 seats is split to 30, which is far outside the tolerance. Both
    objectives start from the same repaired plan, and the comparison is made against it, not against the 20 seat start."""
    resp = client.post("/scenarios", json={"state": "BR", "res": 6, "seed": SEED + 66, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    scenario = resp.json()
    start = store.create_run(conn, scenario["id"], "initial", 20, 0.1, 11)
    assert asyncio.run(runs.execute(start.id)) == "done"
    seen = {}
    for objective in ("favour_nda", "favour_india"):
        body = {
            "scenario_id": scenario["id"],
            "objective": objective,
            "initial_plan": {"kind": "run", "run_id": start.id},
            "new_seats": 10,
            "steps": 3000,
            "seed": 5,
        }
        run = client.post("/runs", json=body)
        assert run.status_code == 202, run.text
        assert asyncio.run(runs.execute(run.json()["id"])) == "done"
        view = client.get(f"/runs/{run.json()['id']}").json()
        info = view["metrics"]["run"]
        assert view["feasible"] is True and info["started_feasible"] is False
        assert 0 < info["repair"]["feasible_step"] <= 6 * 30
        seen[objective] = (info["repair"]["feasible_seats"]["NDA"], view["metrics"]["seats"]["NDA"], info["initial_seats"]["NDA"])
    repaired_nda, final_nda, _ = seen["favour_nda"]
    repaired_india, final_india, _ = seen["favour_india"]
    assert final_nda > repaired_nda, seen
    assert final_india < repaired_india, seen
