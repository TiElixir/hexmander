import h3
import networkx as nx
import pytest

from hexmander.config import get_settings
from hexmander.geo import store


@pytest.fixture(scope="module")
def grids(conn):
    found = store.list_grids(conn)
    assert found, "no grids stored; run the init service first"
    return found


def test_configured_resolution_is_built_for_every_state(conn):
    settings = get_settings()
    for code in settings.states:
        assert store.grid_exists(conn, code, settings.h3_resolution)


def test_each_stored_grid_is_one_connected_component(conn, grids):
    for g in grids:
        neighbours = store.load_neighbours(conn, g.state, g.res)
        assert len(neighbours) == g.n_hexes
        graph = nx.Graph()
        graph.add_nodes_from(range(len(neighbours)))
        graph.add_edges_from((i, n) for i, ns in enumerate(neighbours) for n in ns)
        assert nx.is_connected(graph), f"{g.state} res {g.res} is not connected"


def test_stored_neighbours_are_symmetric_same_state_and_bridges_flagged(conn, grids):
    for g in grids:
        bad = conn.execute(
            """
            SELECT count(*) FROM hexes a CROSS JOIN LATERAL unnest(a.neighbours) AS n
            LEFT JOIN hexes b ON b.state = a.state AND b.res = a.res AND b.idx = n
            WHERE a.state = %s AND a.res = %s AND (b.idx IS NULL OR NOT a.idx = ANY (b.neighbours))
            """,
            (g.state, g.res),
        ).fetchone()[0]
        assert bad == 0
        # non-bridge neighbours are true H3 neighbours
        rows = conn.execute(
            """
            SELECT a.h3::text, b.h3::text FROM hexes a CROSS JOIN LATERAL unnest(a.neighbours) AS n
            JOIN hexes b ON b.state = a.state AND b.res = a.res AND b.idx = n
            WHERE a.state = %s AND a.res = %s AND NOT n = ANY (a.bridge_neighbours)
            """,
            (g.state, g.res),
        ).fetchall()
        assert all(h3.are_neighbor_cells(a, b) for a, b in rows)


def test_idx_follows_integer_order_and_is_dense(conn, grids):
    for g in grids:
        rows = conn.execute(
            "SELECT idx, h3::bigint FROM hexes WHERE state = %s AND res = %s ORDER BY idx", (g.state, g.res)
        ).fetchall()
        assert [r[0] for r in rows] == list(range(g.n_hexes))
        ints = [r[1] for r in rows]
        assert ints == sorted(ints)


def test_no_cell_in_two_states(conn):
    assert conn.execute("SELECT count(*) FROM (SELECT h3 FROM hexes GROUP BY h3 HAVING count(*) > 1) d").fetchone()[0] == 0


def test_h3_round_trips_through_postgres(conn):
    for lat, lng in [(26.85, 80.95), (25.6, 85.1), (28.6, 77.2)]:
        for res in (6, 7):
            cell = h3.latlng_to_cell(lat, lng, res)
            as_int = h3.str_to_int(cell)
            text, back_int, back_res, plat, plng = conn.execute(
                "SELECT %s::h3index::text, %s::bigint::h3index::bigint, h3_get_resolution(%s::h3index),"
                " ST_Y(h3_cell_to_geometry(%s::h3index)), ST_X(h3_cell_to_geometry(%s::h3index))",
                (cell, as_int, cell, cell, cell),
            ).fetchone()
            assert text == cell
            assert back_int == as_int
            assert back_res == res
            clat, clng = h3.cell_to_latlng(cell)
            assert (plat, plng) == pytest.approx((clat, clng), abs=1e-6)
