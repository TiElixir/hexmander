"""Fair runs, full metrics and the simulated reservation through the API, the worker job and the live stream, on a
small BR res 6 scenario (and the real BR Lok Sabha plan at the default resolution)."""

import asyncio

import numpy as np
import pytest
import redis as redis_lib

from hexmander.config import get_settings
from hexmander.districting import metrics, store
from hexmander.voters import store as voters_store
from hexmander.voters import wire
from hexmander.worker import pubsub, runs

SEED = 4_250_000_301  # test rows use seeds from 4e9 up and are removed afterwards
SEATS = 8
METRIC_KEYS = ("seats", "vote_share", "efficiency_gap", "mean_median", "competitive_seats", "seats_votes", "population", "compactness", "reserved")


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
def bus():
    client = redis_lib.Redis.from_url(get_settings().redis_url)
    yield client
    client.close()


def plan(client, scenario, **over):
    body = {"scenario_id": scenario["id"], "objective": "initial", "seats": SEATS, "tolerance": 0.1, "seed": 11, "reserve_sc": 0.25, "reserve_st": 0.125}
    body.update(over)
    resp = client.post("/runs", json=body)
    assert resp.status_code == 202, resp.text
    assert asyncio.run(runs.execute(resp.json()["id"])) == "done"
    return client.get(f"/runs/{resp.json()['id']}").json()


@pytest.fixture(scope="module")
def start(client, scenario):
    return plan(client, scenario)


def arrays(client, scenario):
    header, data = wire.decode(client.get(f"/scenarios/{scenario['id']}/arrays").content)
    names = header["groups"]
    return {n: data[i].astype(np.float64) for i, n in enumerate(names)}, data[len(names)].astype(np.float64), data[len(names) + 1].astype(np.float64)


def optimise(client, scenario, start, **over):
    body = {
        "scenario_id": scenario["id"], "objective": "fair", "initial_plan": {"kind": "run", "run_id": start["id"]},
        "steps": 300, "seed": 3, "snapshot_steps": 50, "keyframe_every": 1, "reserve_sc": 0.25, "reserve_st": 0.125,
        "temp_start": 0.05, "temp_end": 0.002,
    }
    body.update(over)
    resp = client.post("/runs", json=body)
    assert resp.status_code == 202, resp.text
    assert asyncio.run(runs.execute(resp.json()["id"])) == "done"
    return client.get(f"/runs/{resp.json()['id']}").json()


# --- the metrics of any plan ------------------------------------------------------------------------------------------------


def test_an_initial_plan_carries_every_metric(client, scenario, start):
    m = start["metrics"]
    for key in METRIC_KEYS:
        assert key in m, key
    assert start["reservation"] == {"sc": 0.25, "st": 0.125}
    curve = m["seats_votes"]
    assert len(curve["swing"]) == len(curve["nda_seats"]) == len(curve["nda_vote_share"]) == 31 and curve["districts"] == SEATS
    assert curve["nda_seats"][15] == m["seats"]["NDA"]  # at no swing the curve is the plan's own seat count
    assert m["compactness"]["kind"] == "cut_edges" and m["compactness"]["cut_edges"] > 0 and 0 < m["compactness"]["mean_polsby_popper"] < 1
    assert m["mean_median"] is not None and abs(m["mean_median"]) < 0.5 and m["competitive_seats"] >= 0


def test_the_stored_metrics_agree_with_an_independent_recomputation(client, scenario, start):
    groups, nda, india = arrays(client, scenario)
    a = np.frombuffer(client.get(f"/runs/{start['id']}/assignment").content, dtype="<u2").astype(np.int64)
    pop = sum(groups.values())
    N, I = np.bincount(a, nda, SEATS), np.bincount(a, india, SEATS)
    m = start["metrics"]
    assert m["seats"]["NDA"] == int((N > I).sum()) and m["seats"]["INDIA"] == int((I > N).sum())
    wasted_n = sum((n - (n + i) / 2) if n > i else n for n, i in zip(N, I))
    wasted_i = sum((i - (n + i) / 2) if i > n else i for n, i in zip(N, I))
    assert m["efficiency_gap"] == pytest.approx((wasted_i - wasted_n) / (N.sum() + I.sum()))
    share = N / (N + I)
    assert m["mean_median"] == pytest.approx(float(np.median(share) - share.mean()))
    assert m["competitive_seats"] == int((np.abs((N - I) / (N + I)) < 0.05).sum())
    # uniform swing, one district at a time
    for k, s in ((0, -0.15), (10, -0.05), (20, 0.05), (30, 0.15)):
        assert m["seats_votes"]["nda_seats"][k] == int((share + s > 0.5).sum())
        want = float(((np.clip(share + s, 0, 1)) * (N + I)).sum() / (N + I).sum())
        assert m["seats_votes"]["nda_vote_share"][k] == pytest.approx(want, abs=1e-6)
    # reservation: SC by SC share, then ST by ST share among the others
    P = np.bincount(a, pop, SEATS)
    sc, st = np.bincount(a, groups["SC"], SEATS) / P, np.bincount(a, groups["ST"], SEATS) / P
    order = sorted(range(SEATS), key=lambda d: (-round(sc[d], 12), d))[:2]
    rest = [d for d in range(SEATS) if d not in order]
    order_st = sorted(rest, key=lambda d: (-round(st[d], 12), d))[:1]
    listed = m["reserved"]["seats"]
    assert [s["district"] for s in listed if s["kind"] == "SC"] == order
    assert [s["district"] for s in listed if s["kind"] == "ST"] == order_st
    assert [s["share"] for s in listed if s["kind"] == "SC"] == pytest.approx([sc[d] for d in order])
    assert m["reserved"]["counts"] == {"SC": 2, "ST": 1} and m["reserved"]["simulated"] is True


def test_reservation_changes_nothing_about_the_votes(client, scenario, start):
    none = plan(client, scenario, reserve_sc=0.0, reserve_st=0.0)["metrics"]
    for key in ("seats", "vote_share", "efficiency_gap", "mean_median", "competitive_seats", "seats_votes", "population", "compactness", "districts"):
        assert none[key] == start["metrics"][key], key
    assert none["reserved"]["seats"] == [] and none["reserved"]["counts"] == {"SC": 0, "ST": 0}
    assert plan(client, scenario)["metrics"]["reserved"] == start["metrics"]["reserved"]  # the same request again: the same seats


def test_a_real_plan_gets_the_simulated_reservation_too(client, conn):
    res = get_settings().h3_resolution
    seed_row = client.post("/scenarios", json={"state": "BR", "res": res, "seed": SEED + 1, "params": {}}).json()
    pc = next(p for p in client.get("/plans", params={"state": "BR"}).json() if p["level"] == "PC")
    resp = client.post("/runs", json={"scenario_id": seed_row["id"], "objective": "initial", "initial_plan": {"kind": "baseline", "plan_id": pc["id"]}, "reserve_sc": 0.25, "reserve_st": 0.05})
    assert resp.status_code == 202, resp.text
    assert asyncio.run(runs.execute(resp.json()["id"])) == "done"
    m = client.get(f"/runs/{resp.json()['id']}").json()["metrics"]
    assert m["reserved"]["counts"] == {"SC": 10, "ST": 2} and len(m["reserved"]["seats"]) == 12  # 10.0 and 2.0 of 40
    assert m["seats_votes"]["nda_seats"][15] == m["seats"]["NDA"] and m["compactness"]["cut_edges"] > 0


# --- the fair objective -----------------------------------------------------------------------------------------------------


def test_fair_lowers_the_absolute_efficiency_gap_on_a_real_grid_and_stores_full_frames(client, conn, scenario, start):
    run = optimise(client, scenario, start, steps=400, compactness_weight=0.0)  # the EG alone: with the compactness term a short run may trade a little EG for shape
    assert run["objective"] == "fair" and run["feasible"] is True
    info, m = run["metrics"]["run"], run["metrics"]
    assert info["objective"] == "fair"
    assert abs(m["efficiency_gap"]) < abs(start["metrics"]["efficiency_gap"]), (start["metrics"]["efficiency_gap"], m["efficiency_gap"])
    assert m["population"]["max_deviation"] <= 0.1 + 1e-9 and m["population"]["min_deviation"] >= -0.1 - 1e-9
    frames = client.get(f"/runs/{run['id']}/frames").json()
    assert len(frames) >= 4
    for frame in frames:
        stored = store.load_frame(conn, run["id"], frame["seq"])
        assert stored is not None
        for key in METRIC_KEYS:
            assert key in stored[1], (frame["seq"], key)
        assert stored[1]["seats_votes"]["nda_seats"][15] == stored[1]["seats"]["NDA"]
        assert stored[1]["reserved"]["counts"] == {"SC": 2, "ST": 1}  # recomputed for every frame
    # Fair runs start at k = 0.02 and end at 0.001, and each frame's value is measured at its own k, so the values of
    # different frames are not comparable (a run at constant k keeps the last value the best: see test_optimize).
    assert run["params"]["anneal"]["k"] == 0.02 and run["params"]["anneal"]["k_end"] == 0.001


def test_fair_with_the_mean_median_flag_and_a_validated_request(client, scenario, start):
    run = optimise(client, scenario, start, steps=300, fair_mean_median=True, compactness_weight=0.0)  # the fair loss alone, as above
    assert run["params"]["anneal"]["fair_mean_median"] is True
    # with the flag the run lowers |EG| + |mean-median| together, so either one alone may rise a little
    def loss(m):
        return abs(m["efficiency_gap"]) + abs(m["mean_median"])
    assert loss(run["metrics"]) < loss(start["metrics"]), (start["metrics"]["efficiency_gap"], start["metrics"]["mean_median"], run["metrics"]["efficiency_gap"], run["metrics"]["mean_median"])
    base = {"scenario_id": scenario["id"], "initial_plan": {"kind": "run", "run_id": start["id"]}, "steps": 10}
    assert client.post("/runs", json={**base, "objective": "favour_nda", "fair_mean_median": True}).status_code == 422
    assert client.post("/runs", json={**base, "objective": "fair", "reserve_sc": 0.7, "reserve_st": 0.4}).status_code == 422
    assert client.post("/runs", json={**base, "objective": "fair", "reserve_sc": -0.1}).status_code == 422
    assert client.post("/runs", json={**base, "objective": "fair", "reserve_sc": 1.5}).status_code == 422
    assert client.post("/runs", json={**base, "objective": "fair", "reservation_weight": -1}).status_code == 422
    plain = {"scenario_id": scenario["id"], "objective": "initial", "seats": SEATS, "tolerance": 0.1, "seed": 1}
    assert client.post("/runs", json={**plain, "reservation_objective": True}).status_code == 422  # optimisation only
    assert client.post("/runs", json={**plain, "fair_mean_median": True}).status_code == 422
    assert client.post("/runs", json={**plain, "reserve_sc": 0.6, "reserve_st": 0.6}).status_code == 422
    assert client.post("/runs", json={**plain, "reserve_sc": 0.2}).status_code == 202


def test_a_fair_run_is_deterministic_through_the_api(client, scenario, start):
    blobs = []
    for _ in range(2):
        run = optimise(client, scenario, start, steps=120, seed=21)
        blobs.append((client.get(f"/runs/{run['id']}/assignment").content, run["metrics"]["efficiency_gap"], run["metrics"]["run"]["objective_value"]))
    assert blobs[0] == blobs[1]


def test_the_reservation_objective_is_off_unless_asked_and_is_recorded(client, scenario, start):
    run = optimise(client, scenario, start, steps=60)
    assert run["params"]["anneal"]["reservation_objective"] is False and run["params"]["anneal"]["reserve_sc"] == 0.25
    on = optimise(client, scenario, start, steps=60, reservation_objective=True, reservation_weight=5.0)
    assert on["params"]["anneal"]["reservation_objective"] is True and on["params"]["anneal"]["reservation_weight"] == 5.0


def test_the_live_header_carries_the_metrics_and_a_late_joiner_gets_the_same_block(client, scenario, start, bus):
    run = optimise(client, scenario, start, steps=100, snapshot_steps=20)
    header, body = pubsub.decode_frame(bus.get(pubsub.latest_key(run["id"])))
    assert header["kind"] == "final" and header["objective"] == "fair" and len(body) == scenario["n_hexes"]
    m = header["metrics"]
    for key in ("vote_share", "efficiency_gap", "mean_median", "competitive_seats", "seats_votes", "compactness", "reserved"):
        assert key in m, key
    assert m["efficiency_gap"] == pytest.approx(run["metrics"]["efficiency_gap"]) and m["reserved"] == run["metrics"]["reserved"]
    assert header["best_objective_value"] == pytest.approx(run["metrics"]["run"]["objective_value"])
    assert header["best_efficiency_gap"] == pytest.approx(run["metrics"]["efficiency_gap"])
    with client.websocket_connect(f"/runs/{run['id']}/live") as late:
        stored, _ = pubsub.decode_frame(late.receive_bytes())
    assert stored["metrics"] == m


def test_the_hybrid_search_is_the_default_and_pair_recom_alone_stays_selectable(client, scenario, start):
    hybrid = optimise(client, scenario, start, objective="favour_nda", steps=60, flips_per_step=40)
    assert hybrid["params"]["anneal"]["proposal"] == "hybrid" and hybrid["params"]["anneal"]["flips_per_step"] == 40
    assert hybrid["feasible"] is True
    alone = optimise(client, scenario, start, objective="favour_nda", steps=60, proposal="pair_recom")
    assert alone["params"]["anneal"]["proposal"] == "pair_recom"
    for bad in ({"flips_per_step": -1}, {"k_end": 0}, {"flip_temperature": 0}, {"proposal": "nonsense"}):
        body = {"scenario_id": scenario["id"], "objective": "favour_nda", "initial_plan": {"kind": "run", "run_id": start["id"]}, **bad}
        assert client.post("/runs", json=body).status_code == 422, bad
