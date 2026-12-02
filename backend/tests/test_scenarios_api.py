import numpy as np
import pytest

from hexmander.voters import scenario, store, wire

SEED = 4_000_000_001  # test rows use seeds from 4e9 up and are removed afterwards


@pytest.fixture(scope="module", autouse=True)
def cleanup(conn):
    yield
    conn.execute("DELETE FROM scenarios WHERE seed >= 4000000000")


def post(client, **body):
    body.setdefault("state", "BR")
    body.setdefault("seed", SEED)
    return client.post("/scenarios", json=body)


@pytest.fixture(scope="module")
def created(client):
    resp = post(client, params={"density": {"noise": 0.3}})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def test_post_is_idempotent(client, created):
    again = post(client, params={"density": {"noise": 0.3}})
    assert again.status_code == 200
    assert again.json()["id"] == created["id"]
    # same request, spelled differently: explicit defaults, key order, int for float
    explicit = post(client, params={"binomial": False, "density": {"noise": 0.3, "baseline": 400}})
    assert explicit.json()["id"] == created["id"]
    assert post(client, seed=SEED + 1, params={"density": {"noise": 0.3}}).json()["id"] != created["id"]


def test_new_scenario_returns_201_and_location(client):
    resp = post(client, seed=SEED + 10, params={"density": {"baseline": 123}})
    assert resp.status_code == 201
    assert resp.headers["location"] == f"/scenarios/{resp.json()['id']}"
    assert post(client, seed=SEED + 10, params={"density": {"baseline": 123}}).status_code == 200


def test_one_row_per_scenario_in_both_tables(client, conn, created):
    n, = conn.execute("SELECT count(*) FROM scenarios WHERE id = %s", (created["id"],)).fetchone()
    h, = conn.execute("SELECT count(*) FROM scenario_hexes WHERE scenario_id = %s", (created["id"],)).fetchone()
    assert (n, h) == (1, 1)


def test_metadata(client, created):
    meta = client.get(f"/scenarios/{created['id']}").json()
    assert meta == created
    assert meta["state"] == "BR" and meta["seed"] == SEED
    assert meta["notice"] == "Synthetic data — not real demographics or results."
    assert meta["n_hexes"] == len(client.get("/states/BR/hexes").json())
    assert [g["name"] for g in meta["groups"]] == ["General", "OBC", "EBC", "SC", "ST", "Muslim", "Other"]
    assert sum(g["effective_share"] for g in meta["groups"]) == pytest.approx(1.0)
    assert sum(g["population"] for g in meta["groups"]) == pytest.approx(meta["total_population"])
    v = meta["votes"]
    assert v["nda_share"] + v["india_share"] == pytest.approx(1.0)
    assert 0 < meta["max_hex_population"] < meta["total_population"]
    assert meta["fit"]["max_relative_error"] < 1e-8
    assert meta["params"]["density"]["noise"] == 0.3


def test_arrays_round_trip(client, conn, created):
    resp = client.get(f"/scenarios/{created['id']}/arrays")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/octet-stream"
    blob = resp.content
    assert (4 + int.from_bytes(blob[:4], "little")) % 4 == 0
    header, data = wire.decode(blob)

    meta = created
    groups = [g["name"] for g in meta["groups"]]
    assert header["groups"] == groups and header["n_hexes"] == meta["n_hexes"]
    assert data.shape == (len(groups) + 2, meta["n_hexes"])
    assert data.dtype == np.dtype("<f4")

    params = scenario.resolve_params("BR", {"density": {"noise": 0.3}})
    lat, lng, area = store.load_geometry(conn, "BR", meta["res"])
    expected = scenario.generate(params, SEED, lat, lng, area)
    pop, nda, india = expected.wire_arrays()
    assert np.array_equal(data[: len(groups)], pop)
    assert np.array_equal(data[-2], nda) and np.array_equal(data[-1], india)

    assert data[: len(groups)].sum(dtype=np.float64) == pytest.approx(meta["total_population"], rel=1e-5)
    assert data[-2].sum(dtype=np.float64) == pytest.approx(meta["votes"]["nda"], rel=1e-5)
    assert data[: len(groups)].sum(axis=0).max() == pytest.approx(meta["max_hex_population"], rel=1e-5)


def test_arrays_etag_and_304(client, created):
    first = client.get(f"/scenarios/{created['id']}/arrays")
    etag = first.headers["etag"]
    again = client.get(f"/scenarios/{created['id']}/arrays", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert client.get(f"/scenarios/{created['id']}/arrays", headers={"If-None-Match": '"nope"'}).status_code == 200


def test_arrays_are_gzipped_when_asked(client, created):
    resp = client.get(f"/scenarios/{created['id']}/arrays", headers={"Accept-Encoding": "gzip"})
    assert resp.headers["content-encoding"] == "gzip"


def test_binomial_scenario_is_stored_and_repeatable(client):
    a = post(client, seed=SEED + 20, params={"binomial": True}).json()
    b = post(client, seed=SEED + 20, params={"binomial": True}).json()
    assert a["id"] == b["id"] and a["votes"]["mode"] == "binomial"
    expected = post(client, seed=SEED + 20, params={"binomial": False}).json()
    assert expected["id"] != a["id"]


def test_defaults(client):
    body = client.get("/scenarios/defaults", params={"state": "UP"}).json()
    assert body["group_names"] == list(body["params"]["groups"])
    assert len(body["params"]["density"]["cities"]) == 10
    assert len(client.get("/scenarios/defaults", params={"state": "BR"}).json()["params"]["density"]["cities"]) == 6
    assert body["limits"]["group"]["share"] == [0, 1]
    assert client.get("/scenarios/defaults", params={"state": "XX"}).status_code == 404
    assert client.get("/scenarios/defaults").status_code == 422
    assert client.post("/scenarios", json={"state": "UP", "seed": SEED, "params": body["params"]}).status_code in (200, 201)


def test_validation_errors_are_422_with_locations(client):
    resp = post(client, params={"groups": {"SC": {"p_nda": 1.5}, "Nope": {}}, "density": {"baseline": -3}})
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    locs = [e["loc"] for e in errors]
    assert ["body", "params", "groups", "SC", "p_nda"] in locs
    assert ["body", "params", "groups", "Nope"] in locs
    assert ["body", "params", "density", "baseline"] in locs
    assert all(e["msg"] for e in errors)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"state":"BR","seed":1,"params":{"density":{"noise":NaN}}}',
        b'{"state":"BR","seed":1,"params":{"groups":{"SC":{"share":Infinity}}}}',
    ],
)
def test_nan_and_infinity_are_rejected(client, raw):
    resp = client.post("/scenarios", content=raw, headers={"content-type": "application/json"})
    assert resp.status_code == 422
    assert resp.json()["detail"][0]["msg"]


@pytest.mark.parametrize("body", [{"seed": -1}, {"seed": 2**32}, {"seed": 1.5}, {"seed": "1"}, {"extra": 1}, {"res": "7"}])
def test_bad_request_fields_are_422(client, body):
    assert post(client, **body).status_code == 422


def test_all_zero_shares_and_empty_economy_are_422(client):
    zero = {n: {"share": 0} for n in ["General", "OBC", "EBC", "SC", "ST", "Muslim", "Other"]}
    assert post(client, params={"groups": zero}).status_code == 422
    resp = post(client, params={"density": {"baseline": 0, "peak_height": 0}})
    assert resp.status_code == 422
    assert "total population is zero" in resp.json()["detail"][0]["msg"]


def test_unknown_state_res_and_scenario_are_404(client):
    assert post(client, state="XX").status_code == 404
    assert post(client, res=12).status_code == 404
    assert client.get("/scenarios/999999999").status_code == 404
    assert client.get("/scenarios/999999999/arrays").status_code == 404
    assert client.get("/scenarios/0").status_code == 422
