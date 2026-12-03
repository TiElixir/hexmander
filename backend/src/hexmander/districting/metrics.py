"""Winners and plan metrics. Pure numpy.

District 0..seats-1 is the value stored in the assignment array; the UI shows it plus one.

Winner. First past the post on the two alliances' vote totals. A district with exactly equal totals (including
none at all) is a tie. It is reported as 'tie', counted separately in `seats`, and given to neither alliance,
rather than handed to one by an arbitrary rule. With expected (non-integer) votes a tie does not occur in practice.

Margin. (NDA - INDIA) / (NDA + INDIA) for a district, in [-1, 1]; positive means NDA ahead, and 0 when there are
no votes. A seat is competitive when |margin| < 0.05.

SIGN CONVENTIONS (the one place they are defined; the README repeats them). Every signed number is positive when it
favours NDA and negative when it favours INDIA:

    margin                (NDA - INDIA) / (NDA + INDIA) of a district, > 0 NDA ahead
    efficiency_gap        (wasted INDIA votes - wasted NDA votes) / all votes, > 0 favours NDA
    mean_median           median(NDA vote share of the districts) - mean(NDA vote share of the districts), > 0 favours
                          NDA: its typical district is better for it than its average district, so its votes are not
                          packed into a few seats. District shares are NDA / (NDA + INDIA), unweighted, and a district
                          with no votes counts as 0.5. The median of an even number of districts is the mean of the
                          two middle ones.
    population deviation  district population / ideal - 1; positive means more people than the equal share (not
                          about either alliance); max_deviation is the largest and min_deviation the smallest
    swing                 a uniform change of every district's NDA vote share in the seats-votes curve, > 0 towards NDA

Seats-votes curve. Add a swing s (in vote share, -0.15 to +0.15 in steps of 0.01) to the NDA share of every district
and count the districts NDA then wins: the NDA share of the district's votes plus s is above 1/2, i.e.
N - I + 2*s*(N + I) > 0 (a district exactly at 1/2 is a tie, counted for neither; a district with no votes is always
a tie). The statewide NDA vote share at that swing is the vote-weighted mean of the districts' shares after the swing,
each limited to [0, 1]. At swing 0 the seat count is the plan's own, exactly. The votes are the plan's synthetic
votes at every swing; nothing is re-simulated.
"""

from typing import Any

import numpy as np
from numpy.typing import NDArray

NDA = "NDA"
INDIA = "INDIA"
TIE = "tie"
COMPETITIVE_MARGIN = 0.05


def district_sums(assignment: NDArray[np.integer], seats: int, values: NDArray[np.floating]) -> NDArray[np.float64]:
    return np.bincount(assignment, weights=values, minlength=seats).astype(np.float64)


def winners(nda: NDArray[np.floating], india: NDArray[np.floating]) -> list[str]:
    return [NDA if a > b else INDIA if b > a else TIE for a, b in zip(nda.tolist(), india.tolist())]


def margins(nda: NDArray[np.floating], india: NDArray[np.floating]) -> NDArray[np.float64]:
    total = nda + india
    return np.divide(nda - india, total, out=np.zeros(len(total)), where=total > 0)


def efficiency_gap(nda: NDArray[np.floating], india: NDArray[np.floating]) -> float | None:
    """Efficiency gap of a set of districts, positive when the plan favours NDA.

    A vote is wasted if it is cast for the loser, or for the winner beyond half of the district's votes (the
    winner needs only a bare majority). With a district's votes N for NDA and I for INDIA, T = N + I:

        NDA wins:    wasted_NDA = N - T/2, wasted_INDIA = I
        INDIA wins:  wasted_INDIA = I - T/2, wasted_NDA = N
        tie:         both alliances count as losing: wasted_NDA = N, wasted_INDIA = I, and N == I

    EG = (sum of wasted_INDIA - sum of wasted_NDA) / (sum of T over all districts).

    So EG > 0 means INDIA wastes more votes than NDA, which is an advantage to NDA, and EG < 0 favours INDIA. A tied
    district wastes equally on both sides and does not move the numerator. Returns None when nobody voted.
    """
    total = float((nda + india).sum())
    if not total > 0:
        return None
    half = (nda + india) / 2
    wasted_nda = np.where(nda > india, nda - half, nda)
    wasted_india = np.where(india > nda, india - half, india)
    return float((wasted_india.sum() - wasted_nda.sum()) / total)


SWING_STEPS = 31  # -15% to +15% in steps of 1 point
SWINGS = np.round(np.linspace(-0.15, 0.15, SWING_STEPS), 10)


def wasted_gap(nda: NDArray[np.floating], india: NDArray[np.floating]) -> NDArray[np.float64]:
    """Per district, wasted INDIA votes minus wasted NDA votes (the numerator of the efficiency gap, summed). A tied
    district wastes the same on both sides, so it gives 0."""
    nda = np.asarray(nda, dtype=np.float64)
    india = np.asarray(india, dtype=np.float64)
    half = (nda + india) / 2
    return np.where(india > nda, india - half, india) - np.where(nda > india, nda - half, nda)


def soft_wasted_gap(nda: NDArray[np.floating], india: NDArray[np.floating], k: float) -> NDArray[np.float64]:
    """`wasted_gap` with the winner smoothed: NDA wins with probability p = sigmoid(margin / k), and the gap is
    (INDIA - NDA) + half * (2p - 1) with half = (NDA + INDIA) / 2, which is the expected `wasted_gap` over that win
    probability. As k goes to 0 it is `wasted_gap` (a tie gives p = 1/2 and 0). The optimiser uses it so that the
    efficiency gap has no jump when a district changes hands; every number reported is the hard one."""
    nda = np.asarray(nda, dtype=np.float64)
    india = np.asarray(india, dtype=np.float64)
    total = nda + india
    margin = np.divide(nda - india, total, out=np.zeros(len(total)), where=total > 0)
    p = 0.5 * (1.0 + np.tanh(0.5 * margin / k))
    return (india - nda) + (total / 2) * (2 * p - 1)


def district_shares(nda: NDArray[np.floating], india: NDArray[np.floating]) -> NDArray[np.float64]:
    """NDA share of each district's votes; 0.5 where nobody voted."""
    nda = np.asarray(nda, dtype=np.float64)
    total = nda + np.asarray(india, dtype=np.float64)
    return np.divide(nda, total, out=np.full(len(total), 0.5), where=total > 0)


def mean_median(nda: NDArray[np.floating], india: NDArray[np.floating]) -> float | None:
    """median - mean of the districts' NDA vote shares; positive favours NDA (see the module docstring)."""
    if len(nda) == 0:
        return None
    share = district_shares(nda, india)
    return float(np.median(share) - share.mean())


def seats_votes_curve(nda: NDArray[np.floating], india: NDArray[np.floating]) -> dict[str, Any]:
    """NDA seats and statewide NDA vote share at every uniform swing in SWINGS, in one matrix operation."""
    nda = np.asarray(nda, dtype=np.float64)
    india = np.asarray(india, dtype=np.float64)
    total = nda + india
    swing = SWINGS[:, None]
    wins = ((nda - india)[None, :] + 2.0 * swing * total[None, :]) > 0.0
    votes = float(total.sum())
    shifted = np.clip(district_shares(nda, india)[None, :] + swing, 0.0, 1.0)
    share = (shifted * total[None, :]).sum(axis=1) / votes if votes > 0 else np.full(len(SWINGS), np.nan)
    return {
        "swing": SWINGS.tolist(),
        "nda_vote_share": [None if np.isnan(v) else round(float(v), 6) for v in share],
        "nda_seats": wins.sum(axis=1).astype(int).tolist(),
        "districts": int(len(nda)),
    }


def electoral(nda: NDArray[np.floating], india: NDArray[np.floating]) -> dict[str, Any]:
    """The vote-based metrics of a plan from its district totals: statewide vote share, efficiency gap, mean-median
    difference, competitive seats and the seats-votes curve. The same block is in the live header and in the stored
    frames."""
    votes = float(nda.sum() + india.sum())
    return {
        "vote_share": {
            NDA: float(nda.sum()) / votes if votes > 0 else None,
            INDIA: float(india.sum()) / votes if votes > 0 else None,
        },
        "efficiency_gap": efficiency_gap(nda, india),
        "mean_median": mean_median(nda, india),
        "competitive_seats": int((np.abs(margins(nda, india)) < COMPETITIVE_MARGIN).sum()),
        "seats_votes": seats_votes_curve(nda, india),
    }


def plan_metrics(
    assignment: NDArray[np.integer],
    seats: int,
    population: NDArray[np.floating],
    nda_votes: NDArray[np.floating],
    india_votes: NDArray[np.floating],
) -> dict[str, Any]:
    pop = district_sums(assignment, seats, population)
    nda = district_sums(assignment, seats, nda_votes)
    india = district_sums(assignment, seats, india_votes)
    ideal = float(pop.sum()) / seats
    deviation = pop / ideal - 1.0
    margin = margins(nda, india)
    who = winners(nda, india)
    return {
        "seats": {NDA: who.count(NDA), INDIA: who.count(INDIA), TIE: who.count(TIE)},
        **electoral(nda, india),
        "population": {
            "total": float(pop.sum()),
            "ideal": ideal,
            "max_deviation": float(deviation.max()),
            "min_deviation": float(deviation.min()),
        },
        "districts": {
            "population": pop.tolist(),
            "nda": nda.tolist(),
            "india": india.tolist(),
            "margin": margin.tolist(),
            "deviation": deviation.tolist(),
            "winner": who,
        },
    }
