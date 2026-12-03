import asyncio
import time

import numpy as np
import pytest

from hexmander.districting import metrics, seed, store
from hexmander.worker import runs

SEED = 4_100_000_001  # test rows use seeds from 4e9 up and are removed afterwards (cascading to their runs)


@pytest.fixture(scope="module", autouse=True)
def cleanup(conn):
    yield
    conn.execute("DELETE FROM scenarios WHERE seed >= 4000000000")


@pytest.fixture(scope="module")
def scenario(client):
    resp = client.post("/scenarios", json={"state": "BR", "res": 6, "seed": SEED, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


@pytest.fixture(scope="module")
def cap(client, scenario):
    return client.get("/runs/seat-cap", params={"scenario_id": scenario["id"], "tolerance": 0.1}).json()


def new_run(conn, scenario, seats=12, tolerance=0.1, seed_=1):
    return store.create_run(conn, scenario["id"], "initial", seats, tolerance, seed_)


def execute(run_id, **kwargs):
    return asyncio.run(runs.execute(run_id, **kwargs))


# --- the job --------------------------------------------------------------------------------------------------------


def test_job_stores_a_valid_plan_and_marks_done(conn, scenario):
    run = new_run(conn, scenario)
    assert run.status == "queued"
    assert execute(run.id) == "done"
    done = store.get_run(conn, run.id)
    assert done.status == "done" and done.error is None and done.started_at and done.finished_at

    seq, kind, m, blob = store.latest_result(conn, run.id, with_assignment=True)
    assert (seq, kind) == (0, "initial")
    assignment = store.unpack_assignment(blob)
    assert len(assignment) == scenario["n_hexes"]
    assert sorted(set(assignment.tolist())) == list(range(12))
    assert sum(m["seats"].values()) == 12
    assert m["population"]["max_deviation"] <= 0.1 + 1e-9 and m["population"]["min_deviation"] >= -0.1 - 1e-9
    assert m["plan"]["method"] == "bisection"  # the default draw since Milestone 7


def test_job_metrics_match_a_recomputation_from_the_assignment(client, conn, scenario):
    run = new_run(conn, scenario, seats=9, seed_=3)
    execute(run.id)
    _, _, m, blob = store.latest_result(conn, run.id, with_assignment=True)
    assignment = store.unpack_assignment(blob).astype(np.int64)
    from hexmander.voters import store as voters_store

    pop, nda, india = voters_store.load_vote_arrays(conn, scenario["id"])
    again = metrics.plan_metrics(assignment, 9, pop, nda, india)
    again.pop("plan", None)
    m.pop("plan")
    assert again["seats"] == m["seats"]
    assert again["districts"]["winner"] == m["districts"]["winner"]
    assert again["efficiency_gap"] == pytest.approx(m["efficiency_gap"])
    assert sum(m["districts"]["population"]) == pytest.approx(pop.sum(), rel=1e-6)


def test_same_run_inputs_give_the_same_assignment(conn, scenario):
    blobs = []
    for _ in range(2):
        run = new_run(conn, scenario, seats=7, seed_=99)
        execute(run.id)
        blobs.append(store.latest_result(conn, run.id, with_assignment=True)[3])
    assert store.unpack_assignment(blobs[0]).tolist() == store.unpack_assignment(blobs[1]).tolist()


def test_job_marks_an_impossible_run_failed_with_the_reason(conn, scenario, cap):
    run = new_run(conn, scenario, seats=cap["max_seats"] + 1)  # bypasses the API check on purpose
    assert execute(run.id) == "failed"
    failed = store.get_run(conn, run.id)
    assert failed.status == "failed" and "too many" in failed.error and failed.finished_at
    assert store.latest_result(conn, run.id) is None


def test_job_marks_an_unfindable_plan_failed(conn, monkeypatch, scenario):
    def give_up(*args, **kwargs):
        raise seed.PlanError("no plan with 4 districts within 10% population tolerance was found after 3 attempts")

    monkeypatch.setattr(seed, "initial_plan", give_up)
    run = new_run(conn, scenario, seats=4)
    assert execute(run.id) == "failed"
    assert "no plan with 4 districts" in store.get_run(conn, run.id).error


def test_job_marks_a_crash_failed_instead_of_leaving_it_running(conn, monkeypatch, scenario):
    monkeypatch.setattr(seed, "initial_plan", lambda *a, **k: 1 / 0)
    run = new_run(conn, scenario, seats=4)
    assert execute(run.id) == "failed"
    failed = store.get_run(conn, run.id)
    assert failed.status == "failed" and "ZeroDivisionError" in failed.error


def test_job_marks_a_time_limit_failed(conn, scenario):
    run = new_run(conn, scenario, seats=4)
    assert execute(run.id, time_limit_s=0.0) == "failed"
    assert "time limit" in store.get_run(conn, run.id).error


def test_job_that_hangs_is_stopped_by_the_outer_timeout(conn, monkeypatch, scenario):
    monkeypatch.setattr(runs, "KILL_GRACE_S", 0.2)
    monkeypatch.setattr(runs, "compute_plan", lambda *a, **k: time.sleep(2))
    run = new_run(conn, scenario, seats=4)
    assert execute(run.id, time_limit_s=0.1) == "failed"
    assert "did not finish" in store.get_run(conn, run.id).error


def test_job_skips_a_run_that_is_not_queued(conn, scenario):
    run = new_run(conn, scenario)
    conn.execute("UPDATE runs SET status = 'cancelled' WHERE id = %s", (run.id,))
    assert execute(run.id) == "skipped"
    assert store.get_run(conn, run.id).status == "cancelled"
    assert execute(10**12) == "skipped"


def test_interrupted_runs_are_failed_on_worker_start(conn, scenario):
    run = new_run(conn, scenario)
    conn.execute("UPDATE runs SET status = 'running', started_at = now() WHERE id = %s", (run.id,))
    assert runs.fail_interrupted_runs() >= 1
    assert "restarted" in store.get_run(conn, run.id).error


def test_assignment_pack_round_trips():
    a = np.array([0, 65535, 7, 7, 1], dtype=np.uint16)
    assert store.unpack_assignment(store.pack_assignment(a)).tolist() == a.tolist()


# --- the API --------------------------------------------------------------------------------------------------------


def post(client, scenario, **over):
    body = {"scenario_id": scenario["id"], "seats": 6, "tolerance": 0.1, "seed": 5, "objective": "initial"}
    body.update(over)
    return client.post("/runs", json=body)


def test_seat_cap_endpoint_matches_the_formula(client, scenario, cap):
    expect = seed.seat_cap(scenario["n_hexes"], scenario["total_population"], scenario["max_hex_population"], 0.1)
    assert cap["max_seats"] == expect.max_seats == min(scenario["n_hexes"] // 20, cap["by_population"])
    assert cap["min_seats"] == 2 and cap["limit"] in ("hexes", "population")
    tight = client.get("/runs/seat-cap", params={"scenario_id": scenario["id"], "tolerance": 0.01}).json()
    assert tight["by_population"] <= cap["by_population"]


@pytest.mark.parametrize(
    "over",
    [
        {"seats": 1},
        {"seats": 2.5},
        {"seats": "6"},
        {"tolerance": 0},
        {"tolerance": 0.9},
        {"seed": -1},
        {"objective": "anneal"},
        {"extra": 1},
    ],
)
def test_post_rejects_bad_input_with_422(client, scenario, over):
    resp = post(client, scenario, **over)
    assert resp.status_code == 422, resp.text


def test_post_rejects_too_many_seats_with_the_reason(client, scenario, cap):
    resp = post(client, scenario, seats=cap["max_seats"] + 1)
    assert resp.status_code == 422
    detail = resp.json()["detail"][0]
    assert detail["loc"] == ["body", "seats"] and detail["type"] == "infeasible"
    assert "too many" in detail["msg"] and detail["ctx"]["max_seats"] == cap["max_seats"]
    assert detail["ctx"]["limit"] == cap["limit"]


def test_post_rejects_nan_tolerance(client, scenario):
    body = f'{{"scenario_id": {scenario["id"]}, "seats": 6, "tolerance": NaN, "seed": 1, "objective": "initial"}}'
    resp = client.post("/runs", content=body, headers={"content-type": "application/json"})
    assert resp.status_code == 422


def test_unknown_scenario_and_run_are_404(client):
    assert client.post("/runs", json={"scenario_id": 10**12, "seats": 6, "tolerance": 0.1, "seed": 1, "objective": "initial"}).status_code == 404
    assert client.get("/runs/999999999").status_code == 404
    assert client.get("/runs/999999999/assignment").status_code == 404
    assert client.get("/runs/seat-cap", params={"scenario_id": 10**12, "tolerance": 0.1}).status_code == 404


def test_assignment_before_a_plan_exists_is_409(client, conn, scenario):
    run = new_run(conn, scenario)
    assert client.get(f"/runs/{run.id}/assignment").status_code == 409


def test_assignment_round_trip_through_the_api(client, conn, scenario):
    run = new_run(conn, scenario, seats=8, seed_=21)
    execute(run.id)
    resp = client.get(f"/runs/{run.id}/assignment")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/octet-stream"
    assert len(resp.content) == 2 * scenario["n_hexes"]
    from_wire = np.frombuffer(resp.content, dtype="<u2")
    from_db = store.unpack_assignment(store.latest_result(conn, run.id, with_assignment=True)[3])
    assert from_wire.tolist() == from_db.tolist()
    assert from_wire.max() == 7

    etag = resp.headers["etag"]
    cached = client.get(f"/runs/{run.id}/assignment", headers={"If-None-Match": etag})
    assert cached.status_code == 304

    view = client.get(f"/runs/{run.id}").json()
    assert view["status"] == "done" and view["seats"] == 8 and view["scenario_id"] == scenario["id"]
    assert sum(view["metrics"]["seats"].values()) == 8
    assert view["state"] == "BR" and view["result"] == {"seq": 0, "kind": "initial"}


def test_post_enqueues_and_the_worker_finishes_it(client, scenario):
    resp = post(client, scenario, seats=5, seed=77)
    assert resp.status_code == 202, resp.text
    run = resp.json()
    assert run["status"] in ("queued", "running", "done") and run["metrics"] is None or run["status"] == "done"
    deadline = time.time() + 120
    while run["status"] in ("queued", "running") and time.time() < deadline:
        time.sleep(1)
        run = client.get(f"/runs/{run['id']}").json()
    assert run["status"] == "done", run
    blob = client.get(f"/runs/{run['id']}/assignment").content
    assert sorted(set(np.frombuffer(blob, dtype="<u2").tolist())) == list(range(5))
