"""Optimisation runs through the API, the worker job, Redis and the live socket, on a small BR res 6 scenario."""

import asyncio
import threading
import time

import numpy as np
import pytest
import redis as redis_lib
from starlette.websockets import WebSocketDisconnect

from hexmander.config import get_settings
from hexmander.districting import store
from hexmander.worker import pubsub, runs

SEED = 4_250_000_001  # test rows use seeds from 4e9 up and are removed afterwards (cascading to their runs)
SEATS = 8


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
def start(conn, scenario):
    run = store.create_run(conn, scenario["id"], "initial", SEATS, 0.1, 11)
    assert asyncio.run(runs.execute(run.id)) == "done"
    return run


@pytest.fixture(scope="module")
def bus():
    client = redis_lib.Redis.from_url(get_settings().redis_url)
    yield client
    client.close()


def start_assignment(conn, run_id):
    return store.unpack_assignment(store.latest_result(conn, run_id, with_assignment=True)[3])


def post(client, scenario, start_run, **over):
    body = {
        "scenario_id": scenario["id"],
        "objective": "favour_nda",
        "initial_plan": {"kind": "run", "run_id": start_run.id},
        "steps": 40,
        "seed": 3,
        "snapshot_steps": 5,
        "keyframe_every": 2,
    }
    body.update(over)
    return client.post("/runs", json=body)


def execute_in_thread(run_id):
    result = {}
    thread = threading.Thread(target=lambda: result.update(status=asyncio.run(runs.execute(run_id))))
    thread.start()
    return thread, result


# --- the job -----------------------------------------------------------------------------------------------------


def test_a_run_stores_frame_zero_keyframes_and_the_final_plan(client, conn, scenario, start):
    resp = post(client, scenario, start)
    assert resp.status_code == 202, resp.text
    run = resp.json()
    assert run["objective"] == "favour_nda" and run["status"] == "queued"
    assert run["initial_plan"] == {"kind": "run", "run_id": start.id} and run["seats"] == SEATS
    assert asyncio.run(runs.execute(run["id"])) == "done"

    frames = client.get(f"/runs/{run['id']}/frames").json()
    # a snapshot every 5 steps and a keyframe every 2nd snapshot: steps 10, 20, 30, 40
    assert [f["kind"] for f in frames] == ["initial", "keyframe", "keyframe", "keyframe", "keyframe", "final"]
    assert [f["seq"] for f in frames] == [0, 1, 2, 3, 4, 5]
    assert [f["step"] for f in frames[:5]] == [0, 10, 20, 30, 40] and frames[-1]["step"] <= 40

    frame0 = client.get(f"/runs/{run['id']}/frames/0/assignment").content
    assert frame0 == start_assignment(conn, start.id).tobytes()  # frame 0 is the starting plan, byte for byte

    done = client.get(f"/runs/{run['id']}").json()
    assert done["status"] == "done" and done["feasible"] is True and done["note"] is None
    final = client.get(f"/runs/{run['id']}/assignment").content
    assert len(final) == 2 * scenario["n_hexes"]
    assert done["metrics"]["run"]["initial_seats"] == frames[0]["seats"]
    assert done["metrics"]["population"]["max_deviation"] <= 0.1 + 1e-9
    assert done["metrics"]["population"]["min_deviation"] >= -0.1 - 1e-9
    kept = done["metrics"]["run"]["kept_area"]
    assert len(kept) == SEATS and all(0 <= k <= 1 for k in kept)
    assert client.get(f"/runs/{run['id']}/frames/99/assignment").status_code == 404


def test_the_final_plan_is_the_best_found_and_never_worse_than_the_start(client, scenario, start):
    run = post(client, scenario, start, steps=60, temp_start=0.02, temp_end=0.002).json()
    assert asyncio.run(runs.execute(run["id"])) == "done"
    frames = client.get(f"/runs/{run['id']}/frames").json()
    values = [f["objective_value"] for f in frames]
    assert values[-1] >= max(values) - 1e-9  # the final frame carries the best value, not the last state's


def test_both_objectives_from_one_start_are_comparable(client, scenario, start):
    results = {}
    for objective in ("favour_nda", "favour_india"):
        run = post(client, scenario, start, objective=objective, steps=150, temp_start=0.03, temp_end=0.002).json()
        assert asyncio.run(runs.execute(run["id"])) == "done"
        results[objective] = client.get(f"/runs/{run['id']}").json()["metrics"]
        frames = client.get(f"/runs/{run['id']}/frames").json()
        assert frames[-1]["objective_value"] > frames[0]["objective_value"]  # each improves its own score
    base = results["favour_nda"]["run"]["initial_seats"]
    assert base == results["favour_india"]["run"]["initial_seats"]
    assert results["favour_nda"]["seats"]["NDA"] >= base["NDA"] >= results["favour_india"]["seats"]["NDA"]


def test_same_run_inputs_give_the_same_final_assignment(client, scenario, start):
    blobs = []
    for _ in range(2):
        run = post(client, scenario, start, steps=30, seed=21).json()
        asyncio.run(runs.execute(run["id"]))
        blobs.append(client.get(f"/runs/{run['id']}/assignment").content)
    assert blobs[0] == blobs[1]


def test_a_cancel_flag_set_before_the_run_starts_keeps_the_starting_plan(client, conn, scenario, start, bus):
    run = post(client, scenario, start, steps=100000).json()
    bus.set(pubsub.cancel_key(run["id"]), "1", ex=60)
    assert asyncio.run(runs.execute(run["id"])) == "cancelled"
    done = client.get(f"/runs/{run['id']}").json()
    assert done["status"] == "cancelled" and done["metrics"]["run"]["cancelled"] is True
    assert done["metrics"]["run"]["steps_done"] == 0
    assert client.get(f"/runs/{run['id']}/assignment").content == start_assignment(conn, start.id).tobytes()


def test_cancelling_a_running_run_stops_it_and_keeps_the_best_plan_so_far(client, scenario, start, bus):
    run = post(client, scenario, start, steps=200000, snapshot_seconds=0.05).json()
    thread, result = execute_in_thread(run["id"])
    deadline = time.monotonic() + 30
    while not bus.exists(pubsub.latest_key(run["id"])) and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.4)
    resp = client.post(f"/runs/{run['id']}/cancel")
    assert resp.status_code == 202
    thread.join(timeout=30)
    assert not thread.is_alive() and result["status"] == "cancelled"
    done = client.get(f"/runs/{run['id']}").json()
    assert done["status"] == "cancelled" and done["finished_at"]
    info = done["metrics"]["run"]
    assert 0 < info["steps_done"] < 200000 and info["cancelled"] is True and info["feasible"] is True
    assert client.get(f"/runs/{run['id']}/assignment").status_code == 200
    assert client.post(f"/runs/{run['id']}/cancel").status_code == 409  # already over


def test_cancelling_a_queued_run_ends_it_without_running(client, conn, scenario, start):
    run = post(client, scenario, start).json()
    resp = client.post(f"/runs/{run['id']}/cancel")
    assert resp.status_code == 202 and resp.json()["status"] == "cancelled"
    assert asyncio.run(runs.execute(run["id"])) == "skipped"
    assert store.latest_result(conn, run["id"]) is None
    assert client.post("/runs/999999999/cancel").status_code == 404


def test_an_impossible_tolerance_ends_done_but_infeasible_and_says_which_districts(client, scenario, start):
    # a 1% tolerance from a 10% plan, two steps: the run cannot get there and must not claim it did
    run = post(client, scenario, start, tolerance=0.01, steps=2, ramp_fraction=0.2).json()
    assert asyncio.run(runs.execute(run["id"])) == "done"
    done = client.get(f"/runs/{run['id']}").json()
    assert done["feasible"] is False
    assert "outside the 1% population tolerance" in done["note"]
    failing = done["metrics"]["run"]["failing"]
    assert failing and all(abs(f["deviation"]) > 0.01 for f in failing)
    assert done["metrics"]["plan"]["tolerance_enforced"] is False
    assert max(abs(done["metrics"]["population"]["max_deviation"]), abs(done["metrics"]["population"]["min_deviation"])) > 0.01


# --- the API -----------------------------------------------------------------------------------------------------


def test_requests_are_validated(client, conn, scenario, start):
    assert post(client, scenario, start, steps=0).status_code == 422
    assert post(client, scenario, start, objective="neutral").status_code == 422
    assert post(client, scenario, start, schedule="cubic").status_code == 422
    assert post(client, scenario, start, relaxed_tolerance=0.05).status_code == 422  # below the tolerance
    assert post(client, scenario, start, initial_plan={"kind": "run", "run_id": 999999999}).status_code == 404
    assert client.post("/runs", json={"scenario_id": scenario["id"], "seats": 4, "tolerance": 0.1, "seed": 1, "objective": "initial", "steps": 10}).status_code == 422
    assert client.post("/runs", json={"scenario_id": scenario["id"], "objective": "initial", "initial_plan": {"kind": "run", "run_id": start.id}}).status_code == 422
    queued = store.create_run(conn, scenario["id"], "initial", 4, 0.1, 1)
    assert post(client, scenario, queued).status_code == 409  # no plan yet
    other = client.post("/scenarios", json={"state": "BR", "res": 6, "seed": SEED + 1, "params": {}}).json()
    assert post(client, other, start).status_code == 422  # another scenario's plan
    assert post(client, scenario, start, seats=SEATS + 1).status_code == 422


def test_runs_of_a_scenario_are_listed_newest_first(client, scenario, start):
    listing = client.get("/runs", params={"scenario_id": scenario["id"]}).json()
    assert listing and [r["id"] for r in listing] == sorted((r["id"] for r in listing), reverse=True)
    assert all(r["metrics"] is None for r in listing)


# --- the live socket ---------------------------------------------------------------------------------------------


def test_the_live_socket_streams_binary_frames_then_a_final_one_and_closes(client, scenario, start):
    run = post(client, scenario, start, steps=120, snapshot_steps=4, keyframe_every=5, temp_start=0.03).json()
    n = scenario["n_hexes"]
    frames = []
    with client.websocket_connect(f"/runs/{run['id']}/live") as ws:
        thread, result = execute_in_thread(run["id"])
        while True:
            data = ws.receive_bytes()
            frames.append(pubsub.decode_frame(data))
            assert int.from_bytes(data[:4], "little") % 4 == 0
            if frames[-1][0]["kind"] == "final":
                break
        with pytest.raises(WebSocketDisconnect):
            ws.receive_bytes()  # closed after the final frame
    thread.join(timeout=30)
    assert result["status"] == "done"
    assert all(len(a) == n for _, a in frames[:-1]) and len(frames) >= 3
    steps = [h["step"] for h, _ in frames]
    assert steps == sorted(steps)
    first, last = frames[0][0], frames[-1][0]
    assert first["kind"] == "snapshot" and last["kind"] == "final" and last["status"] == "done"
    for key in ("step", "steps", "temperature", "objective_value", "seats", "feasible", "initial_seats", "best_seats", "per_district"):
        assert key in first, key
    assert first["steps"] == 120 and last["seats"] == client.get(f"/runs/{run['id']}").json()["metrics"]["seats"]
    assert len(first["per_district"]["kept_area"]) == SEATS
    assert frames[-1][1].tobytes() == client.get(f"/runs/{run['id']}/assignment").content

    # a client that joins after the end gets the stored final plan straight away, and the socket closes
    with client.websocket_connect(f"/runs/{run['id']}/live") as late:
        header, body = pubsub.decode_frame(late.receive_bytes())
        assert header["kind"] == "final" and header["status"] == "done" and len(body) == n
        assert header["per_district"]["kept_area"] == pytest.approx(last["per_district"]["kept_area"])
        with pytest.raises(WebSocketDisconnect):
            late.receive_bytes()


def test_a_late_joiner_gets_the_latest_snapshot_at_once(client, scenario, start, bus):
    run = post(client, scenario, start, steps=300000, snapshot_seconds=0.05).json()
    thread, result = execute_in_thread(run["id"])
    deadline = time.monotonic() + 30
    while not bus.exists(pubsub.latest_key(run["id"])) and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.5)
    t0 = time.monotonic()
    with client.websocket_connect(f"/runs/{run['id']}/live") as ws:
        header, body = pubsub.decode_frame(ws.receive_bytes())
        assert time.monotonic() - t0 < 1.0
        assert header["kind"] == "snapshot" and header["step"] > 0 and len(body) == scenario["n_hexes"]
        client.post(f"/runs/{run['id']}/cancel")
        while header["kind"] != "final":
            header, _ = pubsub.decode_frame(ws.receive_bytes())
        assert header["status"] == "cancelled"
    thread.join(timeout=30)
    assert result["status"] == "cancelled"
    assert bus.ttl(pubsub.latest_key(run["id"])) > 0  # kept with a TTL


def test_the_live_socket_rejects_unknown_runs(client):
    for bad in ("999999999", "0"):
        with pytest.raises(WebSocketDisconnect) as info:
            with client.websocket_connect(f"/runs/{bad}/live"):
                pass
        assert info.value.code in (4404, 1008, 1006, 403)
    with pytest.raises(Exception):
        with client.websocket_connect("/runs/abc/live"):
            pass


def test_a_failed_run_sends_a_failure_frame(client, conn, scenario, start, monkeypatch):
    from hexmander.worker import optimize

    run = post(client, scenario, start).json()
    monkeypatch.setattr(optimize, "optimize_run", lambda *a, **k: 1 / 0)
    with client.websocket_connect(f"/runs/{run['id']}/live") as ws:
        thread, result = execute_in_thread(run["id"])
        header, body = pubsub.decode_frame(ws.receive_bytes())
    thread.join(timeout=30)
    assert result["status"] == "failed"
    assert header["kind"] == "final" and header["status"] == "failed" and "ZeroDivisionError" in header["error"] and len(body) == 0


def test_the_latest_frame_holder_keeps_only_the_newest_frame():
    from hexmander.api.ws import LatestFrame

    async def go():
        holder = LatestFrame()
        for step in range(5):
            holder.put(pubsub.encode_frame({"kind": "snapshot", "step": step}, None))
        data, final = await holder.take()
        assert pubsub.decode_header(data)["step"] == 4 and not final and holder.dropped == 4
        holder.put(pubsub.encode_frame({"kind": "final"}, None))
        data, final = await holder.take()
        assert final and holder.has_final

    asyncio.run(go())


def test_a_run_that_fails_after_its_first_frames_keeps_them_but_is_not_shown_as_finished(client, conn, scenario, start, monkeypatch):
    from hexmander.districting import seed as seeding
    from hexmander.optimize.anneal import Annealer

    calls = []
    real_step = Annealer.step

    def flaky(self):
        calls.append(1)
        if len(calls) > 12:
            raise seeding.PlanError("boom after a few steps")
        return real_step(self)

    monkeypatch.setattr(Annealer, "step", flaky)
    run = post(client, scenario, start, steps=100, snapshot_steps=2, keyframe_every=1).json()
    assert asyncio.run(runs.execute(run["id"])) == "failed"
    view = client.get(f"/runs/{run['id']}").json()
    assert view["status"] == "failed" and "boom" in view["error"]
    assert view["metrics"] is None and view["result"] is None and view["feasible"] is None
    assert client.get(f"/runs/{run['id']}/assignment").status_code == 409
    frames = client.get(f"/runs/{run['id']}/frames").json()
    assert frames[0]["kind"] == "initial" and frames[0]["step"] == 0 and len(frames) > 1
    assert all(f["kind"] != "final" for f in frames)
    assert client.get(f"/runs/{run['id']}/frames/0/assignment").content == start_assignment(conn, start.id).tobytes()


def test_a_run_that_reaches_its_time_limit_ends_done_with_its_best_plan_marked_stopped_by_time(client, conn, scenario, start):
    run = post(client, scenario, start, steps=100000, snapshot_steps=50, keyframe_every=1).json()
    assert asyncio.run(runs.execute(run["id"], opt_time_limit_s=0.5)) == "done"
    view = client.get(f"/runs/{run['id']}").json()
    info = view["metrics"]["run"]
    assert view["status"] == "done" and view["error"] is None and view["metrics"] is not None
    assert info["stopped_by_time"] is True and info["steps_done"] < 100000
    assert "time limit" in view["note"] and "best plan" in view["note"]
    frames = client.get(f"/runs/{run['id']}/frames").json()
    assert frames[0]["kind"] == "initial" and frames[-1]["kind"] == "final"
    assert client.get(f"/runs/{run['id']}/assignment").status_code == 200
    ended = pubsub.decode_header(
        __import__("hexmander.api.ws", fromlist=["_stored_final"])._stored_final(
            run["id"], "done", view["metrics"], store.latest_result(conn, run["id"], with_assignment=True)[3]
        )
    )
    assert ended["stopped_by_time"] is True and ended["kind"] == "final"


def test_the_time_limit_is_a_run_parameter_with_bounds_and_a_run_that_finishes_is_not_marked(client, scenario, start):
    assert post(client, scenario, start, time_limit_seconds=4.0).status_code == 422
    assert post(client, scenario, start, time_limit_seconds=7 * 3600).status_code == 422
    run = post(client, scenario, start, time_limit_seconds=600, steps=20).json()
    assert run["params"]["time_limit_seconds"] == 600
    assert asyncio.run(runs.execute(run["id"])) == "done"
    info = client.get(f"/runs/{run['id']}").json()["metrics"]["run"]
    assert info["stopped_by_time"] is False and info["time_limit_seconds"] == 600


def test_a_run_started_outside_the_tolerance_reports_when_it_was_repaired_and_the_seats_then(client, conn, scenario):
    base = store.create_run(conn, scenario["id"], "initial", SEATS, 0.1, 11)
    assert asyncio.run(runs.execute(base.id)) == "done"
    run = post(client, scenario, base, new_seats=4, steps=300, snapshot_steps=50).json()
    assert asyncio.run(runs.execute(run["id"])) == "done"
    view = client.get(f"/runs/{run['id']}").json()
    info = view["metrics"]["run"]
    assert view["feasible"] is True and info["started_feasible"] is False
    assert info["repair"]["enabled"] and 0 < info["repair"]["feasible_step"] <= 6 * (SEATS + 4)
    assert sum(info["repair"]["feasible_seats"].values()) == SEATS + 4 and info["repair"]["seconds"] is not None
    assert info["counts"]["repair_moves"] > 0


def test_a_cancelled_run_keeps_frame_zero_and_ends_cancelled(client, conn, scenario, start, bus):
    run = post(client, scenario, start, steps=100000, snapshot_steps=50, keyframe_every=1).json()
    bus.set(pubsub.cancel_key(run["id"]), 1, ex=60)
    assert asyncio.run(runs.execute(run["id"])) == "cancelled"
    view = client.get(f"/runs/{run['id']}").json()
    assert view["status"] == "cancelled" and view["metrics"] is not None
    kinds = [f["kind"] for f in client.get(f"/runs/{run['id']}/frames").json()]
    assert kinds[0] == "initial" and kinds[-1] == "final"


def test_a_missing_start_kind_means_random_everywhere():
    from types import SimpleNamespace

    from hexmander.worker import optimize

    assert optimize._start_kind(SimpleNamespace(params={})) == "random"
    assert optimize._start_kind(SimpleNamespace(params={"initial_plan": {}})) == "random"
    assert optimize._start_kind(SimpleNamespace(params={"initial_plan": {"kind": "run"}})) == "run"


# --- new_seats ---------------------------------------------------------------------------------------------------


def test_new_seats_add_districts_after_frame_zero_and_each_frame_states_its_own_count(client, conn, scenario, start):
    run = post(client, scenario, start, new_seats=3, steps=30, snapshot_steps=5, keyframe_every=1).json()
    assert run["seats"] == SEATS + 3 and run["base_seats"] == SEATS and run["new_seats"] == 3
    frames = []
    with client.websocket_connect(f"/runs/{run['id']}/live") as ws:
        thread, result = execute_in_thread(run["id"])
        while True:
            frames.append(pubsub.decode_frame(ws.receive_bytes()))
            if frames[-1][0]["kind"] == "final":
                break
    thread.join(timeout=60)
    assert result["status"] == "done"
    counts = [h["districts"] for h, _ in frames]
    assert counts[0] == SEATS and set(counts[1:]) == {SEATS + 3}
    assert [h["step"] for h, _ in frames][:2] == [0, 0]  # frame 0, then the expanded plan before any step
    for header, body in frames:
        assert len(header["per_district"]["population"]) == header["districts"]
        assert int(body.max()) + 1 == header["districts"]
        assert sum(header["seats"].values()) == header["districts"]
    assert sum(frames[0][0]["initial_seats"].values()) == SEATS
    assert frames[1][0]["parents"] and len(frames[1][0]["parents"]) == 3 and frames[1][0]["base_districts"] == SEATS
    assert frames[1][0]["per_district"]["kept_area"][SEATS:] == [None, None, None]

    stored = client.get(f"/runs/{run['id']}/frames").json()
    assert [f["districts"] for f in stored][:2] == [SEATS, SEATS + 3] and stored[-1]["kind"] == "final"
    assert stored[0]["kind"] == "initial" and stored[1]["step"] == 0
    assert client.get(f"/runs/{run['id']}/frames/0/assignment").content == start_assignment(conn, start.id).tobytes()
    view = client.get(f"/runs/{run['id']}").json()
    info = view["metrics"]["run"]
    assert info["districts"] == SEATS + 3 and info["base_seats"] == SEATS and len(info["parents"]) == 3
    assert info["kept_area"][SEATS:] == [None, None, None] and all(0 <= k <= 1 for k in info["kept_area"][:SEATS])
    assert sum(info["initial_seats"].values()) == SEATS and sum(view["metrics"]["seats"].values()) == SEATS + 3
    assert len(view["metrics"]["districts"]["population"]) == SEATS + 3
    assert len(client.get(f"/runs/{run['id']}/assignment").content) == 2 * scenario["n_hexes"]


def test_new_seats_result_is_deterministic_and_zero_new_seats_matches_the_old_behaviour(client, scenario, start):
    results = {}
    for name, extra in (("a", {"new_seats": 2}), ("b", {"new_seats": 2}), ("zero", {"new_seats": 0}), ("plain", {})):
        run = post(client, scenario, start, steps=40, **extra).json()
        assert asyncio.run(runs.execute(run["id"])) == "done"
        results[name] = client.get(f"/runs/{run['id']}/assignment").content
    assert results["a"] == results["b"] and results["zero"] == results["plain"] and results["a"] != results["zero"]


def test_a_run_started_from_an_expanded_run_uses_its_total_as_the_base(client, scenario, start):
    first = post(client, scenario, start, new_seats=2, steps=10).json()
    assert asyncio.run(runs.execute(first["id"])) == "done"
    second = client.post(
        "/runs",
        json={"scenario_id": scenario["id"], "objective": "favour_india", "initial_plan": {"kind": "run", "run_id": first["id"]}, "steps": 10, "new_seats": 1},
    ).json()
    assert second["base_seats"] == SEATS + 2 and second["seats"] == SEATS + 3
    assert asyncio.run(runs.execute(second["id"])) == "done"
    frames = client.get(f"/runs/{second['id']}/frames").json()
    assert frames[0]["districts"] == SEATS + 2 and frames[1]["districts"] == SEATS + 3


def test_new_seats_are_checked_against_the_seat_cap_with_the_total(client, scenario, start):
    cap = client.get("/runs/seat-cap", params={"scenario_id": scenario["id"], "tolerance": 0.1}).json()["max_seats"]
    resp = post(client, scenario, start, new_seats=cap - SEATS + 1)
    assert resp.status_code == 422
    detail = resp.json()["detail"][0]
    assert detail["loc"] == ["body", "new_seats"] and detail["type"] == "infeasible" and str(cap) in detail["msg"]
    assert detail["ctx"]["max_seats"] == cap and detail["ctx"]["base_seats"] == SEATS
    assert post(client, scenario, start, new_seats=cap - SEATS, steps=1).status_code == 202
    assert post(client, scenario, start, new_seats=-1).status_code == 422
    bad = client.post("/runs", json={"scenario_id": scenario["id"], "objective": "initial", "seats": 4, "tolerance": 0.1, "seed": 1, "new_seats": 2})
    assert bad.status_code == 422 and bad.json()["detail"][0]["type"] == "not_applicable"


def test_a_random_start_draws_the_base_plan_with_seats_and_then_adds(client, scenario):
    body = {"scenario_id": scenario["id"], "objective": "favour_nda", "seats": 5, "tolerance": 0.1, "seed": 4, "steps": 10, "new_seats": 2}
    run = client.post("/runs", json=body).json()
    assert run["seats"] == 7 and run["base_seats"] == 5
    assert asyncio.run(runs.execute(run["id"])) == "done"
    frames = client.get(f"/runs/{run['id']}/frames").json()
    assert frames[0]["districts"] == 5 and frames[1]["districts"] == 7
