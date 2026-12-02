"""The real-boundary baseline plans as stored by `init`, checked against the raw shapefile and the stored grid."""

import json
from collections import Counter

import geopandas as gpd
import h3.api.basic_int as h3
import networkx as nx
import numpy as np
import pytest

from hexmander.config import get_settings
from hexmander.geo import build_baseline, constituencies, plans
from hexmander.geo import store as geo_store

COUNTS = {("UP", "AC"): 403, ("UP", "PC"): 80, ("BR", "AC"): 243, ("BR", "PC"): 40}
STATES = ["UP", "BR"]


@pytest.fixture(scope="module")
def res():
    return get_settings().h3_resolution


@pytest.fixture(scope="module")
def stored(conn, res):
    out = {}
    for state in STATES:
        for p in plans.list_for(conn, state, res):
            out[(state, p.level)] = (p, plans.load_assignment(conn, p.id).astype(np.int64))
    return out


@pytest.fixture(scope="module")
def grids(conn, res):
    return {s: geo_store.load_neighbours(conn, s, res) for s in STATES}


@pytest.mark.parametrize("key", COUNTS)
def test_exact_counts_and_every_district_is_contiguous_and_non_empty(stored, grids, key):
    plan, a = stored[key]
    neighbours = grids[key[0]]
    n = COUNTS[key]
    assert plan.n_districts == n == len(plan.names)
    assert len(a) == len(neighbours)
    assert set(a.tolist()) == set(range(n))  # no hex unassigned, no district empty

    g = nx.Graph()
    g.add_nodes_from(range(len(a)))
    g.add_edges_from((i, j) for i, ns in enumerate(neighbours) for j in ns if i < j)
    inside = g.edge_subgraph([(i, j) for i, j in g.edges if a[i] == a[j]])
    comps = list(nx.connected_components(inside))
    assert len(comps) + (len(a) - inside.number_of_nodes()) == n  # one piece per district; lone hexes count as one
    per_label = Counter(int(a[next(iter(c))]) for c in comps)
    lone = [i for i in range(len(a)) if i not in inside]
    per_label.update(int(a[i]) for i in lone)
    assert all(per_label[d] == 1 for d in range(n))


@pytest.mark.parametrize("key", COUNTS)
def test_names_are_present_and_numbered_in_order(stored, key):
    plan, _ = stored[key]
    assert [x["number"] for x in plan.names] == list(range(1, COUNTS[key] + 1))
    assert all(isinstance(x["name"], str) and x["name"].strip() and "(" not in x["name"] for x in plan.names)
    if key[1] == "AC":
        assert all(x["pc_name"] for x in plan.names)


def test_two_bihar_constituencies_that_share_a_name_stay_apart(stored):
    names = stored[("BR", "AC")][0].names
    by_name = Counter(x["name"] for x in names)
    assert by_name["Kalyanpur"] == 2 and by_name["Pipra"] == 2
    assert len({x["number"] for x in names if x["name"] == "Pipra"}) == 2


def test_the_noorpur_override_is_applied_and_logged(stored):
    ac = stored[("UP", "AC")][0].names
    assert [(x["pc_no"], x["pc_name"]) for x in ac if x["name"] == "Noorpur"] == [(5, "Nagina")]
    pc, _ = stored[("UP", "PC")]
    assert pc.log["overrides"][0]["ac_no"] == 24 and pc.log["overrides"][0]["pc_no"] == 5
    assert {x["number"]: x["acs"] for x in pc.names}[5] == 5 and {x["number"]: x["acs"] for x in pc.names}[6] == 5
    assert pc.source.endswith("+pc-overrides") and stored[("UP", "AC")][0].source.endswith("+pc-overrides")
    assert not stored[("BR", "PC")][0].source.endswith("+pc-overrides")


@pytest.mark.parametrize("state", STATES)
def test_lok_sabha_seats_are_the_union_of_the_assembly_plan_up_to_the_logged_repairs(stored, state):
    ac_plan, ac = stored[(state, "AC")]
    pc_plan, pc = stored[(state, "PC")]
    data = constituencies.read_state(
        get_settings().data_dir / "raw" / constituencies.SHAPEFILE,
        get_settings().states[state].ac_state_name,
        get_settings().states[state].acs,
        get_settings().states[state].pcs,
        constituencies.load_overrides(get_settings().config_dir / "baseline.yaml").get(state, []),
    )
    union = np.asarray(data.pc_of_ac)[ac]
    assert int((union != pc).sum()) == pc_plan.log["reassigned"]
    assert sum(1 for x in pc_plan.names if x["acs"] == 0) == 0
    assert sum(x["acs"] for x in pc_plan.names) == COUNTS[(state, "AC")]


@pytest.mark.parametrize("state", STATES)
def test_the_log_counts_add_up_and_match_an_independent_recomputation(stored, grids, conn, res, state):
    plan, a = stored[(state, "AC")]
    log = plan.log
    spec = get_settings().states[state]
    n = len(a)
    assert log["hexes"] == n and log["contained"] + log["uncovered"] == n
    assert log["reassigned"] == log["fragment_hexes"] + log["rescue_hexes"] == int(log["reassigned"])
    assert log["rescue_hexes"] == len(log["rescued"])

    ids = geo_store.load_hex_ids(conn, state, res)
    latlng = [h3.cell_to_latlng(h3.str_to_int(i)) for i in ids]
    frame = gpd.read_file(get_settings().data_dir / "raw" / constituencies.SHAPEFILE)
    frame = frame[frame["ST_NAME"] == spec.ac_state_name].sort_values("AC_NO").reset_index(drop=True)
    crs = constituencies.PROJECTED_CRS
    polygons = frame[["AC_NO", "geometry"]].to_crs(crs)
    points = gpd.GeoDataFrame(
        {"idx": range(n)}, geometry=gpd.points_from_xy([p[1] for p in latlng], [p[0] for p in latlng]), crs="EPSG:4326"
    ).to_crs(crs)
    hit = gpd.sjoin(points, polygons, how="left", predicate="intersects").sort_values(["idx", "AC_NO"])
    first = hit.groupby("idx").first()
    step1 = (first["AC_NO"].fillna(0).astype(int) - 1).to_numpy()  # -1 where no polygon contains the centre
    assert int((step1 < 0).sum()) == log["uncovered"]

    out = points[step1 < 0]
    near = gpd.sjoin_nearest(out, polygons, how="left", distance_col="d").sort_values(["idx", "AC_NO"])
    step2 = step1.copy()
    step2[near.groupby("idx").first().index.to_numpy()] = near.groupby("idx").first()["AC_NO"].astype(int).to_numpy() - 1
    assert (step2 >= 0).all()
    assert int((a != step2).sum()) == log["reassigned"]
    assert log["uncovered_max_km"] == pytest.approx(float(near["d"].max()) / 1000, abs=0.01)


@pytest.mark.parametrize("state", STATES)
def test_rebuilding_gives_the_same_plans_byte_for_byte(conn, res, stored, grids, state):
    settings = get_settings()
    cells = [h3.str_to_int(i) for i in geo_store.load_hex_ids(conn, state, res)]
    overrides = constituencies.load_overrides(settings.config_dir / "baseline.yaml").get(state, [])
    built = build_baseline.build_state(
        settings.states[state], res, cells, grids[state], settings.data_dir / "raw" / constituencies.SHAPEFILE, overrides
    )
    for level, (assignment, names, log) in built.items():
        plan, a = stored[(state, level)]
        assert assignment.astype(np.int64).tolist() == a.tolist()
        assert names == plan.names
        assert json.loads(json.dumps(log)) == plan.log


def test_building_again_is_a_no_op(conn, res, stored):
    before = [p.id for p, _ in stored.values()]
    assert build_baseline.build_missing(conn) == []
    assert sorted(p.id for p in plans.list_for(conn, None, res)) == sorted(before)


def test_the_known_small_constituencies_have_a_hex(stored):
    plan, a = stored[("UP", "AC")]
    counts = np.bincount(a, minlength=403)
    by_name = {x["name"]: counts[i] for i, x in enumerate(plan.names)}
    assert by_name["Sishamau"] >= 1 and by_name["Varanasi South"] >= 1 and counts.min() >= 1


def test_the_file_is_refused_when_its_counts_differ_from_the_configured_ones():
    path = get_settings().data_dir / "raw" / constituencies.SHAPEFILE
    with pytest.raises(constituencies.DataError, match="expected 404"):
        constituencies.read_state(path, "UTTAR PRADESH", 404, 80)
    with pytest.raises(constituencies.DataError):
        constituencies.read_state(path, "UTTAR PRADESH", 403, 81)
    with pytest.raises(constituencies.DataError, match="unknown AC"):
        constituencies.read_state(path, "BIHAR", 243, 40, [{"ac_no": 999, "pc_no": 1}])
    assert len(constituencies.read_state(path, "BIHAR", 243, 40).acs) == 243  # exact name match: not "UTTARAKHAND"
