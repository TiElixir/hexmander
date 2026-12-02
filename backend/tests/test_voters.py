import copy

import numpy as np
import pytest

from hexmander.voters import density, groups, scenario, wire

AREA = 5.16


@pytest.fixture(scope="module")
def lattice():
    lat, lng = np.meshgrid(np.linspace(24.0, 30.0, 70), np.linspace(77.0, 84.0, 70), indexing="ij")
    return lat.ravel(), lng.ravel()


def resolved(**patch) -> scenario.Params:
    return scenario.resolve_params("UP", patch)


def run(lattice, params=None, seed=7) -> scenario.Result:
    return scenario.generate(params or resolved(), seed, *lattice, AREA)


def group_patch(**per_group) -> dict:
    return {"groups": {name: values for name, values in per_group.items()}}


def all_groups(**values) -> dict:
    return {"groups": {n: dict(values) for n in scenario.default_params("UP")["groups"]}}


def dispersion(result: scenario.Result, g: int) -> float:
    """Population-weighted squared coefficient of variation of the group's share across hexes."""
    total = result.hex_population
    frac = result.population[:, g] / total
    mean = np.average(frac, weights=total)
    return float(np.average((frac - mean) ** 2, weights=total) / mean**2)


def test_same_seed_and_params_give_identical_bytes(lattice):
    a, b = run(lattice), run(lattice)
    for x, y in zip(a.wire_arrays(), b.wire_arrays(), strict=True):
        assert x.tobytes() == y.tobytes()


def test_different_seed_differs(lattice):
    a, b = run(lattice, seed=7), run(lattice, seed=8)
    assert not np.array_equal(a.population, b.population)
    assert not np.array_equal(a.nda, b.nda)


def test_changing_one_p_nda_leaves_populations_unchanged(lattice):
    base = run(lattice)
    changed = run(lattice, resolved(**group_patch(SC={"p_nda": 0.9})))
    assert np.array_equal(base.population, changed.population)
    sc = base.names.index("SC")
    assert not np.array_equal(base.nda[:, sc], changed.nda[:, sc])
    others = [i for i in range(len(base.names)) if i != sc]
    assert np.array_equal(base.nda[:, others], changed.nda[:, others])


def test_changing_turnout_leaves_populations_unchanged(lattice):
    base = run(lattice)
    changed = run(lattice, resolved(**group_patch(ST={"turnout": 0.3})))
    assert np.array_equal(base.population, changed.population)


@pytest.mark.parametrize("clumping", [0.0, 0.5, 1.0])
def test_statewide_totals_match_shares_and_hex_totals_match_density(lattice, clumping):
    params = resolved(**all_groups(clumping=clumping))
    res = run(lattice, params)
    total = res.population.sum()
    np.testing.assert_allclose(res.population.sum(axis=0) / total, res.shares, rtol=1e-8)
    d = params.density
    peaks = [density.Peak(c.lat, c.lng, d.peak_height, d.spread_km) for c in d.cities]
    expected = density.density_per_km2(*lattice, baseline=d.baseline, peaks=peaks, noise=d.noise,
                                       rng=scenario.stream(7, "density", "noise")) * AREA
    np.testing.assert_allclose(res.hex_population, expected, rtol=1e-12)
    assert res.fit.max_relative_error < 1e-8
    assert (res.population >= 0).all()


def test_shares_are_normalised_and_scale_free(lattice):
    a = run(lattice, resolved(**group_patch(General={"share": 0.2}, OBC={"share": 0.2})))
    scaled = {n: {"share": 3 * g["share"]} for n, g in scenario.default_params("UP")["groups"].items()}
    b = run(lattice, resolved(groups=scaled))
    c = run(lattice)
    assert a.shares.sum() == pytest.approx(1.0)
    np.testing.assert_allclose(b.population, c.population, rtol=1e-9)
    np.testing.assert_allclose(b.shares, c.shares, rtol=1e-12)


def test_zero_clumping_gives_the_same_share_in_every_hex(lattice):
    res = run(lattice, resolved(**all_groups(clumping=0.0)))
    share = res.population / res.hex_population[:, None]
    assert np.ptp(share, axis=0).max() < 1e-15
    np.testing.assert_allclose(share[0], res.shares, rtol=1e-12)


def test_higher_clumping_raises_concentration(lattice):
    measures = []
    for c in (0.0, 0.3, 0.6, 0.9):
        patch = all_groups(clumping=0.0)
        patch["groups"]["ST"]["clumping"] = c
        res = run(lattice, resolved(**patch))
        measures.append(dispersion(res, res.names.index("ST")))
    assert measures[0] == pytest.approx(0.0, abs=1e-12)
    assert measures == sorted(measures)
    assert measures[-1] > 5 * measures[1] > 0


def test_cluster_streams_are_independent_of_other_parameters(lattice):
    lat, lng = lattice
    f = lambda seed=3, count=3, spread=60.0, name="SC": groups.cluster_field(  # noqa: E731
        lat, lng, scenario.stream(seed, "cluster", name), count, spread
    )
    assert np.array_equal(f(), f())
    assert not np.array_equal(f(), f(name="ST"))
    assert not np.array_equal(f(), f(seed=4))
    # raising the count only adds clusters
    assert (f(count=4) >= f(count=3)).all() and (f(count=4) > f(count=3)).any()


def test_density_noise_does_not_move_cluster_fields(lattice):
    a = run(lattice, resolved(density={"noise": 0.0}))
    b = run(lattice, resolved(density={"noise": 0.8}))
    assert not np.array_equal(a.hex_population, b.hex_population)
    # group mix is a function of the cluster fields and shares only through hex totals, so shares stay close
    sa = a.population[:, 0] / a.hex_population
    sb = b.population[:, 0] / b.hex_population
    assert np.corrcoef(sa, sb)[0, 1] > 0.9


def test_votes_sum_to_turnout_weighted_population(lattice):
    res = run(lattice)
    turnout = np.array([scenario.default_params("UP")["groups"][n]["turnout"] for n in res.names])
    np.testing.assert_allclose(res.nda.sum(axis=1) + res.india.sum(axis=1), res.population @ turnout, rtol=1e-12)
    p = np.array([scenario.default_params("UP")["groups"][n]["p_nda"] for n in res.names])
    np.testing.assert_allclose(res.nda, res.population * turnout * p, rtol=1e-12)


def test_summary_vote_shares_and_max_hex(lattice):
    res = run(lattice)
    s = res.summary()
    assert s["votes"]["nda_share"] + s["votes"]["india_share"] == pytest.approx(1.0)
    assert s["max_hex_population"] == pytest.approx(res.hex_population.max())
    assert s["total_population"] == pytest.approx(res.population.sum())
    assert sum(g["effective_share"] for g in s["groups"]) == pytest.approx(1.0)


def test_binomial_mode_is_deterministic_and_bounded(lattice):
    params = resolved(binomial=True)
    a, b = run(lattice, params), run(lattice, params)
    assert np.array_equal(a.nda, b.nda) and np.array_equal(a.india, b.india)
    assert not np.array_equal(a.nda, run(lattice, params, seed=8).nda)
    assert (a.nda == np.round(a.nda)).all()
    assert ((a.nda + a.india) <= np.rint(a.population) + 1e-9).all()
    expected = run(lattice)
    assert a.nda.sum() == pytest.approx(expected.nda.sum(), rel=0.01)
    assert np.array_equal(a.population, expected.population)


def test_binomial_group_draws_are_independent(lattice):
    base = run(lattice, resolved(binomial=True))
    changed = run(lattice, resolved(binomial=True, **group_patch(SC={"p_nda": 0.9})))
    sc = base.names.index("SC")
    others = [i for i in range(len(base.names)) if i != sc]
    assert np.array_equal(base.nda[:, others], changed.nda[:, others])
    assert not np.array_equal(base.nda[:, sc], changed.nda[:, sc])


def test_wire_round_trip(lattice):
    res = run(lattice)
    pop, nda, india = res.wire_arrays()
    blob = wire.encode(list(res.names), pop, nda, india)
    assert int.from_bytes(blob[:4], "little") % 4 == 0
    header, data = wire.decode(blob)
    assert header["groups"] == list(res.names) and header["n_hexes"] == len(nda)
    assert [a["name"] for a in header["arrays"]] == ["population"] * len(res.names) + ["nda_votes", "india_votes"]
    assert np.array_equal(data[: len(res.names)], pop)
    assert np.array_equal(data[-2], nda) and np.array_equal(data[-1], india)


def test_hash_ignores_key_order_and_int_vs_float():
    a = resolved(density={"baseline": 400, "noise": 0.2})
    b = resolved(density={"noise": 0.2, "baseline": 400.0})
    assert scenario.params_hash(a) == scenario.params_hash(b)
    assert scenario.params_hash(a) != scenario.params_hash(resolved(density={"baseline": 401}))


@pytest.mark.parametrize(
    ("patch", "loc"),
    [
        ({"density": {"baseline": -1}}, ["body", "params", "density", "baseline"]),
        ({"density": {"spread_km": 0}}, ["body", "params", "density", "spread_km"]),
        ({"density": {"noise": float("nan")}}, ["body", "params", "density", "noise"]),
        ({"density": {"peak_height": float("inf")}}, ["body", "params", "density", "peak_height"]),
        ({"density": {"baseline": "400"}}, ["body", "params", "density", "baseline"]),
        ({"density": {"baseline": True}}, ["body", "params", "density", "baseline"]),
        ({"density": {"colour": 1}}, ["body", "params", "density", "colour"]),
        ({"clusters": {"count": 0}}, ["body", "params", "clusters", "count"]),
        ({"clusters": {"count": 2.5}}, ["body", "params", "clusters", "count"]),
        ({"groups": {"SC": {"p_nda": 1.2}}}, ["body", "params", "groups", "SC", "p_nda"]),
        ({"groups": {"SC": {"turnout": float("nan")}}}, ["body", "params", "groups", "SC", "turnout"]),
        ({"groups": {"Martian": {"share": 0.1}}}, ["body", "params", "groups", "Martian"]),
        ({"binomial": "yes"}, ["body", "params", "binomial"]),
        ({"extra": 1}, ["body", "params", "extra"]),
    ],
)
def test_validation_errors_name_the_field(patch, loc):
    with pytest.raises(scenario.ParamsError) as exc:
        scenario.resolve_params("UP", copy.deepcopy(patch))
    assert loc in [e["loc"] for e in exc.value.errors]
    assert all(e["msg"] for e in exc.value.errors)


def test_all_zero_shares_are_rejected():
    zero = {n: {"share": 0.0} for n in scenario.default_params("UP")["groups"]}
    with pytest.raises(scenario.ParamsError) as exc:
        scenario.resolve_params("UP", {"groups": zero})
    assert "shares" in exc.value.errors[0]["msg"]


def test_zero_population_is_reported(lattice):
    params = resolved(density={"baseline": 0, "peak_height": 0})
    with pytest.raises(ValueError, match="total population is zero"):
        run(lattice, params)
