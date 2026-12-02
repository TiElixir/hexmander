"""Real-boundary plans over the API, and runs that start from them."""

import asyncio
import time

import numpy as np
import pytest

from hexmander.config import get_settings
from hexmander.districting import metrics, store
from hexmander.geo import plans as plan_store
from hexmander.voters import store as voters_store
from hexmander.worker import runs

SEED = 4_200_000_001  # test rows use seeds from 4e9 up and are removed afterwards


@pytest.fixture(scope="module", autouse=True)
def cleanup(conn):
    yield
    conn.execute("DELETE FROM scenarios WHERE seed >= 4000000000")


@pytest.fixture(scope="module")
def res():
    return get_settings().h3_resolution


@pytest.fixture(scope="module")
def listing(client):
    return {s: client.get("/plans", params={"state": s}).json() for s in ("UP", "BR")}


@pytest.fixture(scope="module")
def pc40(listing):
    return next(p for p in listing["BR"] if p["level"] == "PC")


@pytest.fixture(scope="module")
def ac243(listing):
    return next(p for p in listing["BR"] if p["level"] == "AC")


@pytest.fixture(scope="module")
def scenario(client, res):
    resp = client.post("/scenarios", json={"state": "BR", "res": res, "seed": SEED, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def post(client, scenario, **over):
    body = {"scenario_id": scenario["id"], "objective": "initial"}
    body.update(over)
    return client.post("/runs", json=body)


def wait(client, run, seconds=60):
    deadline = time.time() + seconds
    while run["status"] in ("queued", "running") and time.time() < deadline:
        time.sleep(0.5)
        run = client.get(f"/runs/{run['id']}").json()
    return run


# --- /plans ---------------------------------------------------------------------------------------------------------


def test_plans_are_listed_per_state_with_real_counts_and_names(listing):
    counts = {(s, p["level"]): p["n_districts"] for s, ps in listing.items() for p in ps}
    assert counts == {("UP", "AC"): 403, ("UP", "PC"): 80, ("BR", "AC"): 243, ("BR", "PC"): 40}
    for ps in listing.values():
        for p in ps:
            assert len(p["names"]) == p["n_districts"] and p["res"] == get_settings().h3_resolution
            assert p["log"]["reassigned"] >= 0 and p["source"].startswith("datameet-ac@")


def test_plans_without_a_state_list_both_and_an_unknown_state_is_404(client):
    both = client.get("/plans").json()
    assert {p["state"] for p in both} == {"UP", "BR"} and len(both) == 4
    assert client.get("/plans", params={"state": "XX"}).status_code == 404
    assert client.get("/plans", params={"state": "UP", "res": 3}).json() == []


def test_assignment_endpoint_returns_the_stored_array_with_an_etag(client, conn, pc40, res):
    resp = client.get(f"/plans/{pc40['id']}/assignment")
    assert resp.status_code == 200 and resp.headers["content-type"] == "application/octet-stream"
    wire = np.frombuffer(resp.content, dtype="<u2")
    assert wire.tolist() == plan_store.load_assignment(conn, pc40["id"]).tolist()
    assert sorted(set(wire.tolist())) == list(range(40))
    assert client.get(f"/plans/{pc40['id']}/assignment", headers={"If-None-Match": resp.headers["etag"]}).status_code == 304
    assert client.get("/plans/999999999/assignment").status_code == 404


# --- runs that start from a real plan -------------------------------------------------------------------------------


def execute(run_id):
    return asyncio.run(runs.execute(run_id))


def test_a_baseline_run_keeps_the_real_districts_and_records_the_deviation(client, conn, scenario, pc40):
    resp = post(client, scenario, initial_plan={"kind": "baseline", "plan_id": pc40["id"]})
    assert resp.status_code == 202, resp.text
    run = resp.json()
    assert run["seats"] == 40 and run["tolerance"] is None
    assert run["initial_plan"] == {"kind": "baseline", "plan_id": pc40["id"], "level": "PC", "source": pc40["source"]}
    run = wait(client, run)
    assert run["status"] == "done", run

    served = np.frombuffer(client.get(f"/runs/{run['id']}/assignment").content, dtype="<u2")
    assert served.tolist() == plan_store.load_assignment(conn, pc40["id"]).tolist()  # same order as the plan

    pop, nda, india = voters_store.load_vote_arrays(conn, scenario["id"])
    again = metrics.plan_metrics(served.astype(np.int64), 40, pop, nda, india)
    got = run["metrics"]
    assert got["population"] == pytest.approx(again["population"])
    assert got["districts"]["deviation"] == pytest.approx(again["districts"]["deviation"])
    assert got["plan"]["method"] == "baseline" and got["plan"]["tolerance_enforced"] is False
    assert sum(got["seats"].values()) == 40
    # real constituencies are far from equal on this synthetic density, which is expected and not an error
    assert max(abs(got["population"]["max_deviation"]), abs(got["population"]["min_deviation"])) > 0.30


def test_a_baseline_run_through_the_job_function_matches_the_plan(conn, client, scenario, ac243):
    run = store.create_run(conn, scenario["id"], "initial", 243, None, 0, plan_id=ac243["id"])
    assert execute(run.id) == "done"
    blob = store.latest_result(conn, run.id, with_assignment=True)[3]
    assert store.unpack_assignment(blob).tolist() == plan_store.load_assignment(conn, ac243["id"]).tolist()


def test_seats_may_be_given_when_it_equals_the_real_count(client, scenario, pc40):
    resp = post(client, scenario, seats=40, initial_plan={"kind": "baseline", "plan_id": pc40["id"]})
    assert resp.status_code == 202, resp.text


@pytest.mark.parametrize("seats", [2, 39, 41, 243, 500])
def test_a_different_seat_count_is_rejected_with_the_real_count(client, scenario, pc40, seats):
    resp = post(client, scenario, seats=seats, initial_plan={"kind": "baseline", "plan_id": pc40["id"]})
    assert resp.status_code == 422
    detail = resp.json()["detail"][0]
    assert detail["loc"] == ["body", "seats"] and detail["type"] == "baseline_seats" and detail["ctx"] == {"required": 40}
    assert "40" in detail["msg"]


def test_a_plan_of_another_state_or_an_unknown_plan_is_rejected(client, scenario, listing):
    up = listing["UP"][0]
    resp = post(client, scenario, initial_plan={"kind": "baseline", "plan_id": up["id"]})
    assert resp.status_code == 422 and resp.json()["detail"][0]["loc"] == ["body", "initial_plan", "plan_id"]
    assert post(client, scenario, initial_plan={"kind": "baseline", "plan_id": 999999999}).status_code == 404


@pytest.mark.parametrize(
    "start",
    [{"kind": "baseline"}, {"kind": "baseline", "plan_id": "1"}, {"kind": "voronoi"}, {"kind": "random", "plan_id": 1}, {}],
)
def test_a_malformed_start_is_422(client, scenario, start):
    assert post(client, scenario, seats=5, tolerance=0.1, seed=1, initial_plan=start).status_code == 422


def test_a_random_start_still_needs_seats_tolerance_and_seed(client, scenario):
    for missing in ("seats", "tolerance", "seed"):
        body = {"seats": 5, "tolerance": 0.1, "seed": 1, "initial_plan": {"kind": "random"}}
        del body[missing]
        resp = post(client, scenario, **body)
        assert resp.status_code == 422 and resp.json()["detail"][0]["loc"] == ["body", missing]


def test_a_random_run_reports_a_random_start(client, scenario):
    resp = post(client, scenario, seats=4, tolerance=0.1, seed=3, initial_plan={"kind": "random"})
    assert resp.status_code == 202 and resp.json()["initial_plan"] == {"kind": "random"}
    assert wait(client, resp.json())["metrics"]["plan"]["tolerance_enforced"] is True
