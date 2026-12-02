import pytest

import h3

from hexmander.geo import store


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_states_lists_built_grids(client, conn):
    body = client.get("/states").json()
    assert [s["code"] for s in body] == ["UP", "BR"]
    built = {(g.state, g.res): g.n_hexes for g in store.list_grids(conn)}
    for state in body:
        for g in state["grids"]:
            assert built[(state["code"], g["res"])] == g["n_hexes"]


@pytest.mark.parametrize("state", ["UP", "BR"])
def test_hexes_are_ordered_by_integer_index(client, conn, state):
    res = client.get("/states").json()[0]["default_res"]
    resp = client.get(f"/states/{state}/hexes", params={"res": res})
    assert resp.status_code == 200
    ids = resp.json()
    assert ids == store.load_hex_ids(conn, state, res)
    ints = [h3.str_to_int(i) for i in ids]
    assert ints == sorted(ints)
    assert len(set(ids)) == len(ids)


def test_default_res_is_the_configured_one(client):
    res = client.get("/states").json()[0]["default_res"]
    assert client.get("/states/UP/hexes").json() == client.get(f"/states/UP/hexes?res={res}").json()


def test_etag_and_304(client):
    first = client.get("/states/BR/hexes")
    etag = first.headers["etag"]
    assert etag

    again = client.get("/states/BR/hexes", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["etag"] == etag

    assert client.get("/states/BR/hexes", headers={"If-None-Match": '"other"'}).status_code == 200
    assert client.get("/states/UP/hexes", headers={"If-None-Match": etag}).status_code == 200


def test_response_is_gzipped(client):
    resp = client.get("/states/UP/hexes", headers={"Accept-Encoding": "gzip"})
    assert resp.headers["content-encoding"] == "gzip"


def test_unknown_state_and_unbuilt_res_are_404(client):
    assert client.get("/states/XX/hexes").status_code == 404
    assert client.get("/states/UP/hexes?res=12").status_code == 404
