"""Projection of constituencies onto hexes, on synthetic polygons. Degrees stand in for planar coordinates here."""

import h3.api.basic_int as h3
import networkx as nx
import numpy as np
import pytest
from shapely.geometry import Point, Polygon, box

from hexmander.geo import baseline, constituencies

CENTRE = h3.latlng_to_cell(26.8, 80.9, 7)


@pytest.fixture(scope="module")
def disk():
    """127 cells around one centre, sorted like the real grid, with their adjacency and planar centres."""
    cells = sorted(h3.grid_disk(CENTRE, 6))
    index = {c: i for i, c in enumerate(cells)}
    neighbours = [sorted(index[n] for n in h3.grid_disk(c, 1) if n != c and n in index) for c in cells]
    points = np.array([(lng, lat) for lat, lng in (h3.cell_to_latlng(c) for c in cells)])

    def shape(i):
        return Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(cells[i])])

    return cells, neighbours, points, shape


def connected(neighbours, members):
    g = nx.Graph()
    g.add_nodes_from(members)
    g.add_edges_from((i, j) for i in members for j in neighbours[i] if j in set(members))
    return nx.is_connected(g)


def test_a_hex_goes_to_the_polygon_containing_its_centre(disk):
    cells, neighbours, points, shape = disk
    mid = float(points[:, 0].mean())
    west, east = box(78, 25, mid, 28), box(mid, 25, 83, 28)
    result = baseline.project(points, [west, east], neighbours, shape)
    expected = np.where(points[:, 0] < mid, 0, 1)
    assert result.log["contained"] == len(cells) and result.log["uncovered"] == 0 and result.log["reassigned"] == 0
    assert (result.assignment == expected).all()
    assert baseline.piece_counts(result.assignment, 2, neighbours) == [1, 1]


def test_a_centre_in_two_polygons_takes_the_lower_index_and_is_counted(disk):
    cells, neighbours, points, shape = disk
    everywhere = box(78, 25, 83, 28)
    owner, ambiguous = baseline.contain(points, [everywhere, box(80.9, 25, 83, 28)])
    assert (owner == 0).all() and ambiguous > 0


def test_uncovered_hexes_take_the_polygon_that_is_nearest_not_the_nearest_centroid():
    # P1 is long and thin, P2 small. The point is 2 from P1 but its centroid is far; P2's centroid is closer.
    p1, p2 = box(0, 0, 20, 1), box(5.5, 2.5, 6.5, 3.5)
    owner, gap = baseline.nearest(np.array([[2.0, 3.0]]), [p1, p2])
    assert owner[0] == 0 and gap[0] == pytest.approx(2.0)
    assert Point(2, 3).distance(p1.centroid) > Point(2, 3).distance(p2.centroid)


def test_hexes_outside_every_polygon_are_assigned_and_counted(disk):
    cells, neighbours, points, shape = disk
    lo, hi = float(points[:, 0].min()), float(points[:, 0].max())
    third = (hi - lo) / 3
    left, right = box(lo - 1, 25, lo + third, 28), box(hi - third, 25, hi + 1, 28)  # a gap in the middle
    result = baseline.project(points, [left, right], neighbours, shape)
    gap_hexes = (points[:, 0] > lo + third) & (points[:, 0] < hi - third)
    assert result.log["uncovered"] == gap_hexes.sum() > 0
    assert result.log["contained"] + result.log["uncovered"] == len(cells)
    middle = (lo + hi) / 2
    assert (result.assignment[gap_hexes & (points[:, 0] < middle - 1e-6)] == 0).all()
    assert (result.assignment[gap_hexes & (points[:, 0] > middle + 1e-6)] == 1).all()


def test_a_cut_off_piece_joins_the_neighbour_it_shares_most_edges_with(disk):
    cells, neighbours, points, shape = disk
    centre = cells.index(CENTRE)
    labels = np.zeros(len(cells), dtype=np.int32)
    labels[points[:, 0] > points[centre, 0] + 0.05] = 1  # an eastern block
    stray = [n for n in neighbours[centre]][0]
    labels[stray] = 1  # a hex of label 1 inside the western block
    edges = baseline.edge_array(neighbours)
    assert [p for p in baseline.fragments(labels, edges)] == [[stray]]
    fixed, stats = baseline.merge_fragments(labels, neighbours, edges)
    assert fixed[stray] == 0 and stats["fragments"] == 1 and stats["hex_moves"] == 1
    assert baseline.piece_counts(fixed, 2, neighbours) == [1, 1]
    assert (fixed != labels).sum() == 1


def test_the_largest_piece_always_stays_so_no_constituency_is_emptied(disk):
    cells, neighbours, points, shape = disk
    labels = np.zeros(len(cells), dtype=np.int32)
    far = [i for i in range(len(cells)) if i not in neighbours[0] and i != 0 and not set(neighbours[i]) & {0}]
    labels[0] = 1
    labels[far[-1]] = 1  # label 1 is two single hexes, apart
    fixed, _ = baseline.merge_fragments(labels, neighbours, baseline.edge_array(neighbours))
    counts = np.bincount(fixed, minlength=2)
    assert counts[1] == 1 and fixed[0] == 1  # the lower hex id stays on a tie in size
    assert baseline.piece_counts(fixed, 2, neighbours) == [1, 1]


def test_a_fragment_is_merged_into_the_neighbour_with_most_shared_edges(disk):
    cells, neighbours, points, shape = disk
    centre = cells.index(CENTRE)
    ring = neighbours[centre]
    labels = np.zeros(len(cells), dtype=np.int32)
    labels[points[:, 0] > points[centre, 0] + 0.1] = 1  # label 1's main piece, away from the centre
    labels[centre] = 1  # its fragment: surrounded by label 2 (two hexes) and label 0 (the other four)
    labels[ring[:2]] = 2
    assert sum(labels[n] == 0 for n in ring) == 4
    fixed, stats = baseline.merge_fragments(labels, neighbours, baseline.edge_array(neighbours))
    assert fixed[centre] == 0 and stats["fragments"] == 1
    assert np.bincount(fixed, minlength=3).min() > 0 and baseline.piece_counts(fixed, 3, neighbours) == [1, 1, 1]


def off_centre_polygon(disk, a, b, towards=0.25, radius=0.0017):
    """A small polygon that straddles hexes a and b, nearer a, and contains no hex centre."""
    cells, neighbours, points, shape = disk
    mid = (points[a] + points[b]) / 2
    where = mid + towards * (points[a] - mid)
    poly = Point(where).buffer(radius)
    assert not any(poly.contains(Point(p)) for p in points)
    return poly


def test_a_constituency_without_a_hex_takes_the_hex_it_overlaps_most(disk):
    cells, neighbours, points, shape = disk
    centre = cells.index(CENTRE)
    tiny = off_centre_polygon(disk, centre, neighbours[centre][0])
    big = box(78, 25, 83, 28)
    result = baseline.project(points, [big, tiny], neighbours, shape)
    assert result.log["rescued"][0]["district"] == 1 and result.log["rescued"][0]["method"] == "overlap"
    assert result.assignment[centre] == 1 and (result.assignment == 1).sum() == 1
    assert result.log["rescue_hexes"] == 1 and result.log["reassigned"] == 1
    assert baseline.piece_counts(result.assignment, 2, neighbours) == [1, 1]


def test_a_hex_the_donor_cannot_spare_is_skipped_for_the_next_best(disk):
    cells, neighbours, points, shape = disk
    # donor A is a straight path of hexes, so each inner hex is a cut point; the rest of the disk is donor C
    start = cells.index(CENTRE)
    path = [cells.index(c) for c in h3.grid_path_cells(cells[start], h3.grid_ring(cells[start], 3)[0])]
    a, b = path[len(path) // 2 - 1], path[len(path) // 2]
    outside = next(n for n in neighbours[b] if n not in path)
    poly_a = shape(path[0])
    for i in path[1:]:
        poly_a = poly_a.union(shape(i))
    poly_c = box(78, 25, 83, 28).difference(poly_a)
    tiny = off_centre_polygon(disk, b, outside, towards=0.3)
    result = baseline.project(points, [poly_a, poly_c, tiny], neighbours, shape)
    assert result.assignment[b] != 2  # the cut point stays with its path
    assert result.assignment[outside] == 2
    assert result.log["rescued"][0]["donor"] == 1
    assert baseline.piece_counts(result.assignment, 3, neighbours) == [1, 1, 1]


def test_a_donor_with_one_hex_is_never_emptied(disk):
    cells, neighbours, points, shape = disk
    centre = cells.index(CENTRE)
    solo = shape(centre)
    rest = box(78, 25, 83, 28).difference(solo)
    tiny = off_centre_polygon(disk, centre, neighbours[centre][0])
    result = baseline.project(points, [solo, rest, tiny], neighbours, shape)
    assert result.assignment[centre] == 0
    assert np.bincount(result.assignment, minlength=3).min() >= 1
    assert result.log["rescued"][0]["donor"] == 1


def test_nothing_to_spare_is_an_error(disk):
    cells, neighbours, points, shape = disk
    one = np.zeros(1, dtype=np.int32)  # a one-hex grid: its only hex cannot be given away
    tiny = Point(points[0] + [0.001, 0]).buffer(0.0005)
    with pytest.raises(baseline.BaselineError):
        baseline.rescue_empty(one, 2, [[]], points[:1], [shape(0), tiny], shape)


def test_parents_that_come_out_in_two_pieces_get_the_fragment_rule(disk):
    cells, neighbours, points, shape = disk
    # three side-by-side bands (children 0, 1, 2); parent 0 = children 0 and 2, parent 1 = child 1
    x = points[:, 0]
    third = (x.max() - x.min()) / 3
    child = np.where(x < x.min() + third, 0, np.where(x < x.min() + 2 * third, 1, 2)).astype(np.int32)
    result = baseline.merge_to_parents(child, [0, 1, 0], 2, neighbours)
    union = np.array([0, 1, 0])[child]
    assert result.log["fragments"] == 1 and result.log["reassigned"] > 0
    assert baseline.piece_counts(result.assignment, 2, neighbours) == [1, 1]
    assert (result.assignment != union).sum() == result.log["reassigned"]


def test_names_lose_their_reservation_suffix_but_keep_it_as_a_field():
    assert constituencies.split_reserved("Nagina (SC)") == ("Nagina", "SC")
    assert constituencies.split_reserved("  Kalyanpur   (st) ") == ("Kalyanpur", "ST")
    assert constituencies.split_reserved("Sishamau") == ("Sishamau", None)
    assert constituencies.pc_title("SANT KABIR NAGAR") == "Sant Kabir Nagar"
