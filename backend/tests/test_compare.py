"""POST /compare and GET /compare: three runs (favour NDA, fair, favour INDIA) from one start, queued together, on a small
BR res 6 scenario. The job queue is replaced by a recorder, so the dev worker never takes these runs."""

import asyncio

import pytest

from hexmander.api.routes import compare as compare_routes
from hexmander.districting import store
from hexmander.worker import pubsub, runs, settings

SEED = 4_260_000_001  # test rows use seeds from 4e9 up and are removed afterwards (cascading to their runs and compares)
SEATS = 8
OBJECTIVES = ["favour_nda", "fair", "favour_india"]


class RecordingQueue:
    """Stands in for the arq pool: records what the API enqueues instead of letting the worker run it."""

    def __init__(self, fail: bool = False) -> None:
        self.jobs: list[tuple[str, tuple, dict]] = []
        self.fail = fail

    async def enqueue_job(self, name, *args, **kwargs):
        if self.fail:
            raise ConnectionError("redis is down")
        self.jobs.append((name, args, kwargs))
        return object()


@pytest.fixture(scope="module", autouse=True)
def cleanup(conn):
    yield
    conn.execute("DELETE FROM scenarios WHERE seed >= 4000000000")


@pytest.fixture
def queue(client):
    real = client.app.state.arq
    fake = client.app.state.arq = RecordingQueue()
    yield fake
    client.app.state.arq = real


@pytest.fixture(scope="module")
def scenario(client):
    resp = client.post("/scenarios", json={"state": "BR", "res": 6, "seed": SEED, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


@pytest.fixture(scope="module")
def start(conn, scenario):
    run = store.create_run(conn, scenario["id"], "initial", SEATS, 0.1, 11)
    assert asyncio.run(runs.execute(run.id)) == "done"
    return run


def body(scenario, start=None, **over):
    out = {"scenario_id": scenario["id"], "steps": 40, "seed": 3, "snapshot_steps": 10, "keyframe_every": 1}
    out["initial_plan"] = {"kind": "run", "run_id": start.id} if start else {"kind": "random"}
    out.update(over)
    return out


def create(client, scenario, start=None, **over):
    resp = client.post("/compare", json=body(scenario, start, **over))
    assert resp.status_code == 202, resp.text
    return resp.json()


def run_ids(view):
    return [view["runs"][o]["id"] for o in OBJECTIVES]


def frame0(client, run_id):
    return client.get(f"/runs/{run_id}/frames/0/assignment").content


# --- creation ---------------------------------------------------------------------------------------------------------------


def test_a_compare_makes_three_runs_for_the_three_objectives_and_returns_their_ids(client, conn, scenario, start, queue):
    view = create(client, scenario, start)
    assert view["id"] >= 1 and view["status"] == "queued" and view["scenario_id"] == scenario["id"]
    assert list(view["runs"]) == OBJECTIVES
    ids = run_ids(view)
    assert len(set(ids)) == 3
    for objective, run_id in zip(OBJECTIVES, ids, strict=True):
        run = client.get(f"/runs/{run_id}").json()
        assert run["objective"] == objective and run["status"] == "queued" and run["scenario_id"] == scenario["id"]
        assert view["runs"][objective]["objective"] == objective and view["runs"][objective]["status"] == "queued"
    assert view["notice"].startswith("Synthetic data")
    assert view["state"] == "BR" and view["res"] == 6 and view["steps"] == 40


def test_the_three_runs_share_the_start_scenario_seats_tolerance_seed_and_step_count(client, scenario, start, queue):
    view = create(client, scenario, start, tolerance=0.07)
    runs_ = [client.get(f"/runs/{i}").json() for i in run_ids(view)]
    for key in ("scenario_id", "seats", "tolerance", "seed", "initial_plan", "base_seats", "new_seats"):
        assert len({repr(r[key]) for r in runs_}) == 1, key
    assert runs_[0]["initial_plan"] == {"kind": "run", "run_id": start.id}
    assert {r["params"]["anneal"]["steps"] for r in runs_} == {40}
    assert {r["tolerance"] for r in runs_} == {0.07} and {r["seed"] for r in runs_} == {3}
    for key in ("temp_start", "temp_end", "schedule", "proposal", "compactness_weight", "compactness", "flips_per_step"):
        assert len({repr(r["params"]["anneal"].get(key)) for r in runs_}) == 1, key
    assert view["seats"] == SEATS and view["tolerance"] == 0.07 and view["seed"] == 3 and view["initial_plan"] == runs_[0]["initial_plan"]


def test_the_three_jobs_are_enqueued_together_one_per_run(client, scenario, start, queue):
    view = create(client, scenario, start)
    assert [(name, args) for name, args, _ in queue.jobs] == [("execute_run", (i,)) for i in run_ids(view)]
    assert [kw["_job_id"] for _, _, kw in queue.jobs] == [f"run-{i}" for i in run_ids(view)]


def test_the_worker_has_room_for_the_three_runs_at_once(monkeypatch):
    assert settings.WorkerSettings.max_jobs >= 3 and settings.POOL_SIZE >= 3
    assert settings.WorkerSettings.max_jobs == settings.POOL_SIZE  # a job waiting for a child process would only hold a slot


def test_a_real_plan_start_is_the_same_plan_for_all_three(client, scenario, queue):
    plans = client.get("/plans", params={"state": "BR"}).json()
    plan = next(p for p in plans if p["level"] == "PC")
    res = client.post("/scenarios", json={"state": "BR", "res": plan["res"], "seed": SEED + 1, "params": {}}).json()
    view = create(client, res, None, initial_plan={"kind": "baseline", "plan_id": plan["id"]}, seed=None, steps=10)
    runs_ = [client.get(f"/runs/{i}").json() for i in run_ids(view)]
    assert {r["initial_plan"]["plan_id"] for r in runs_} == {plan["id"]} and {r["seats"] for r in runs_} == {plan["n_districts"]}


# --- validation, as for POST /runs ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("over", "loc"),
    [
        ({"seats": SEATS, "tolerance": None, "seed": None}, "tolerance"),
        ({"seats": None, "tolerance": 0.1, "seed": 1}, "seats"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": None}, "seed"),
        ({"seats": 1, "tolerance": 0.1, "seed": 1}, "seats"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": -1}, "seed"),
        ({"seats": SEATS, "tolerance": 5, "seed": 1}, "tolerance"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "steps": 0}, "steps"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "steps": 10**7}, "steps"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "temp_start": -1}, "temp_start"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "new_seats": 10**6}, "new_seats"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "reserve_sc": 0.8, "reserve_st": 0.5}, "reserve_st"),
        ({"seats": 10**5, "tolerance": 0.1, "seed": 1}, "seats"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "objective": "fair"}, "objective"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "surprise": 1}, "surprise"),
        ({"seats": SEATS, "tolerance": 0.1, "seed": 1, "proposal": "magic"}, "proposal"),
    ],
)
def test_a_bad_request_is_a_422_that_creates_nothing(client, conn, scenario, queue, over, loc):
    before = conn.execute("SELECT count(*) FROM runs").fetchone()[0], conn.execute("SELECT count(*) FROM compares").fetchone()[0]
    payload = body(scenario, **over)
    payload = {k: v for k, v in payload.items() if v is not None}
    resp = client.post("/compare", json=payload)
    assert resp.status_code == 422, resp.text
    assert loc in [str(p) for e in resp.json()["detail"] for p in e["loc"]]
    after = conn.execute("SELECT count(*) FROM runs").fetchone()[0], conn.execute("SELECT count(*) FROM compares").fetchone()[0]
    assert after == before and queue.jobs == []


def test_unknown_scenario_run_or_plan_and_a_scenario_mismatch(client, scenario, start, queue):
    assert client.post("/compare", json={**body(scenario, start), "scenario_id": 2**62}).status_code == 404
    assert client.post("/compare", json=body(scenario, start, initial_plan={"kind": "run", "run_id": 2**62})).status_code == 404
    assert client.post("/compare", json=body(scenario, start, initial_plan={"kind": "baseline", "plan_id": 2**62})).status_code == 404
    other = client.post("/scenarios", json={"state": "BR", "res": 6, "seed": SEED + 2, "params": {}}).json()
    resp = client.post("/compare", json=body(other, start))
    assert resp.status_code == 422 and "belongs to scenario" in resp.text
    assert client.post("/compare", json={"steps": 10}).status_code == 422
    assert queue.jobs == []


def test_a_start_run_without_a_plan_is_a_409(client, conn, scenario, queue):
    waiting = store.create_run(conn, scenario["id"], "initial", SEATS, 0.1, 12)
    assert client.post("/compare", json=body(scenario, waiting)).status_code == 409


def test_when_the_queue_is_down_it_is_a_503_and_the_runs_are_marked_failed(client, scenario, start, queue):
    queue.fail = True
    resp = client.post("/compare", json=body(scenario, start))
    assert resp.status_code == 503
    newest = client.get("/compare").json()[0]
    assert newest["status"] == "failed"
    assert client.get(f"/runs/{newest['runs']['fair']['id']}").json()["error"] == "the job queue is unavailable"


def test_get_and_cancel_an_unknown_compare_are_404_and_a_bad_id_is_422(client):
    assert client.get("/compare/999999999").status_code == 404
    assert client.post("/compare/999999999/cancel").status_code == 404
    assert client.get("/compare/0").status_code == 422
    assert client.get("/compare/abc").status_code == 422


# --- running ----------------------------------------------------------------------------------------------------------------


def test_all_three_runs_from_a_run_start_begin_at_the_same_plan_and_end_with_their_own_metrics(client, scenario, start, queue):
    view = create(client, scenario, start)

    async def together():
        return await asyncio.gather(*(runs.execute(i) for i in run_ids(view)))

    assert asyncio.run(together()) == ["done", "done", "done"]  # the three share one event loop and thread pool, as in the worker
    done = client.get(f"/compare/{view['id']}").json()
    assert done["status"] == "done"
    ids = run_ids(done)
    assert len({frame0(client, i) for i in ids}) == 1
    for objective in OBJECTIVES:
        r = done["runs"][objective]
        assert r["status"] == "done" and r["step"] == 40 and r["steps"] == 40 and r["frame"]["kind"] == "final"
        assert set(r["metrics"]) >= {"seats", "vote_share", "efficiency_gap", "mean_median", "competitive_seats", "compactness"}
        assert r["initial_seats"] == done["start"]["seats"] and r["seconds"] is not None
        assert r["metrics"]["seats"]["NDA"] + r["metrics"]["seats"]["INDIA"] + r["metrics"]["seats"]["tie"] == SEATS
    assert done["start"]["districts"] == SEATS
    assert done["runs"]["favour_nda"]["metrics"]["seats"]["NDA"] >= done["runs"]["favour_india"]["metrics"]["seats"]["NDA"]


def test_a_random_start_is_drawn_again_from_the_same_seed_so_all_three_have_the_same_plan(client, scenario, queue):
    view = create(client, scenario, None, seats=SEATS, tolerance=0.1, seed=21, steps=15)
    assert [asyncio.run(runs.execute(i)) for i in run_ids(view)] == ["done"] * 3
    assert len({frame0(client, i) for i in run_ids(view)}) == 1
    assert client.get(f"/compare/{view['id']}").json()["start"]["districts"] == SEATS


def test_new_seats_apply_to_all_three(client, scenario, start, queue):
    view = create(client, scenario, start, new_seats=2, steps=15)
    assert view["seats"] == SEATS + 2 and view["base_seats"] == SEATS and view["new_seats"] == 2
    assert [asyncio.run(runs.execute(i)) for i in run_ids(view)] == ["done"] * 3
    done = client.get(f"/compare/{view['id']}").json()
    assert {done["runs"][o]["metrics"]["seats"]["NDA"] + done["runs"][o]["metrics"]["seats"]["INDIA"] + done["runs"][o]["metrics"]["seats"]["tie"] for o in OBJECTIVES} == {SEATS + 2}
    assert len({frame0(client, i) for i in run_ids(done)}) == 1


def test_a_running_compare_reports_the_progress_of_each_run(client, conn, scenario, start, queue):
    view = create(client, scenario, start)
    ids = run_ids(view)
    store.mark_running(conn, ids[0])
    assert client.get(f"/compare/{view['id']}").json()["status"] == "running"
    store.mark_failed(conn, ids[0], "boom")
    for i in ids[1:]:
        store.cancel_if_queued(conn, i)
    shown = client.get(f"/compare/{view['id']}").json()
    assert shown["status"] == "failed" and shown["runs"]["favour_nda"]["error"] == "boom" and shown["runs"]["favour_nda"]["metrics"] is None
    assert client.post(f"/compare/{view['id']}/cancel").status_code == 409  # nothing left to cancel


def test_cancelling_a_compare_cancels_the_runs_that_have_not_started(client, scenario, start, queue):
    view = create(client, scenario, start)
    resp = client.post(f"/compare/{view['id']}/cancel")
    assert resp.status_code == 202 and resp.json()["status"] == "cancelled"
    assert {r["status"] for r in resp.json()["runs"].values()} == {"cancelled"}
    assert [asyncio.run(runs.execute(i)) for i in run_ids(view)] == ["skipped"] * 3  # a cancelled run is never started


def test_the_overall_status(client):
    f = compare_routes.overall
    assert f(["done"] * 3) == "done" and f(["queued"] * 3) == "queued"
    assert f(["running", "queued", "done"]) == "running" and f(["done", "done", "queued"]) == "running"
    assert f(["done", "failed", "cancelled"]) == "failed" and f(["done", "cancelled", "done"]) == "cancelled"


def test_the_list_gives_the_newest_first_with_each_runs_progress(client, scenario, start, queue):
    a = create(client, scenario, start)
    b = create(client, scenario, start)
    listed = client.get("/compare", params={"scenario_id": scenario["id"], "limit": 2}).json()
    assert [c["id"] for c in listed] == [b["id"], a["id"]]
    assert set(listed[0]["runs"]["fair"]) == {"id", "status", "step", "steps"}
    assert client.get("/compare", params={"limit": 0}).status_code == 422


# --- replaying a stored frame -----------------------------------------------------------------------------------------------


def test_a_stored_frame_is_served_as_a_live_frame(client, conn, scenario, start, queue):
    view = create(client, scenario, start)
    nda = view["runs"]["favour_nda"]["id"]
    assert asyncio.run(runs.execute(nda)) == "done"
    frames = client.get(f"/runs/{nda}/frames").json()
    assert [f["kind"] for f in frames][0] == "initial" and frames[-1]["kind"] == "final" and len(frames) >= 4
    for f in frames:
        resp = client.get(f"/runs/{nda}/frames/{f['seq']}/live")
        assert resp.status_code == 200 and resp.headers["x-result-kind"] == f["kind"]
        header, assignment = pubsub.decode_frame(resp.content)
        assert header["kind"] == ("final" if f["kind"] == "final" else "snapshot") and header["frame"] == f["seq"]
        assert header["seats"] == f["seats"] and header["step"] == f["step"] or f["kind"] == "final"
        assert header["districts"] == f["districts"] and len(header["per_district"]["winner"]) == f["districts"]
        assert assignment.tobytes() == client.get(f"/runs/{nda}/frames/{f['seq']}/assignment").content
        assert {"efficiency_gap", "competitive_seats", "vote_share"} <= set(header["metrics"])
        n_nda = sum(w == "NDA" for w in header["per_district"]["winner"])
        assert n_nda == header["seats"]["NDA"]
    assert client.get(f"/runs/{nda}/frames/9999/live").status_code == 404
    assert client.get("/runs/999999999/frames/0/live").status_code == 404
