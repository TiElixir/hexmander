"""Single-hex boundary flips: the fine moves of the hybrid search.

`pair_recom` re-splits two whole districts, which is a large move: it finds the broad shape of a plan, and it
re-splits near the pair's own mean, so it barely uses the population tolerance. A flip moves one hex across a
district boundary. Flips are what lets the search put a few hundred votes where they decide a seat, use the whole
tolerance (small districts where one alliance is strong, large ones where the other is) and tidy the shapes up.

A step of the hybrid search is one `pair_recom` move followed by a batch of `flips` flip proposals (tries).

* **Contiguity** stays hard. A hex may leave its district only if the district's neighbours of that hex are connected
  to each other through the adjacency among themselves, so the district stays in one piece (a sufficient test: it
  looks only at the ring of the hex, so it can refuse a flip that would be harmless, never allow a harmful one), the
  district keeps at least one other hex, and the hex touches the district it joins, which stays in one piece because
  the hex is adjacent to it. The adjacency is the stored `neighbours`, bridge edges included, so holes in the grid and
  hexes at the state border (fewer than six neighbours) are handled by the same test.
* **Population** stays hard. Flips run only once the plan is within the tolerance (after the repair, or from the
  start if it began inside) and a flip is refused if it takes any district outside it.
* **Score.** The same score as the recom steps: the seat score (smooth seats, or the efficiency gap and optional
  mean-median for `fair`) minus the compactness penalty, and Metropolis acceptance at the step's temperature. Only
  the two districts a flip touches are re-scored. The reservation secondary objective is not seen by flips, so it is
  off (the search is recom alone) when it is on.
* **Determinism.** Flips draw from their own stream, seeded from the run's seed, so the recom stream is the same with
  or without them, and the same start, parameters and seed give the same plan.

The inner loop is plain Python on lists (a flip is a handful of float operations; numpy costs more than it saves for
two districts). The per-hex assignment list is kept between batches (the recom and repair moves update it through
`note`); the per-district lists are rebuilt from the optimiser's arrays at the start of a batch, and after a batch the
numpy bookkeeping of `PlanState` is written back and the optimiser's derived arrays are recomputed from it, so the
lists can never drift.
"""

import math
import random
from bisect import bisect_left, insort
from typing import TYPE_CHECKING

import numpy as np

from hexmander.optimize.objectives import HEX_PP, HEX_SIDES

if TYPE_CHECKING:
    from hexmander.optimize.anneal import Annealer

CLAMP = 40.0


class Flipper:
    def __init__(self, opt: "Annealer") -> None:
        inst = opt.inst
        self.opt = opt
        self.nbl = [row[:deg].tolist() for row, deg in zip(inst.neighbours, inst.degree.tolist(), strict=True)]
        self.nbs = [frozenset(r) for r in self.nbl]
        self.pop = inst.population.tolist()
        self.nda = inst.nda.tolist()
        self.india = inst.india.tolist()
        self.deg = inst.degree.tolist()
        self.rng = random.Random(f"hexmander/flip/{opt.p.seed}")
        self.a: list[int] | None = None  # per-hex district, built on first use
        self.trace: list[float] | None = None  # tests: the score change of every accepted flip

    def note(self, nodes: np.ndarray, to: np.ndarray) -> None:
        """A recom or repair move wrote `to` into the districts of `nodes`: keep the list in step."""
        if self.a is not None:
            a = self.a
            for i, d in zip(nodes.tolist(), to.tolist(), strict=True):
                a[i] = d

    # -- one batch ----------------------------------------------------------------------------------------------

    def batch(self, tries: int, temperature: float) -> int:
        """Propose `tries` flips at `temperature`; returns how many were accepted. The optimiser's arrays are brought
        up to date before it returns."""
        opt = self.opt
        st = opt.state
        p = opt.p
        S = st.seats
        n = len(self.pop)
        if self.a is None:
            self.a = st.assignment.tolist()
        a = self.a
        P, N, I = st.pop.tolist(), st.nda.tolist(), st.india.tolist()
        C, DS, R = st.count.tolist(), st.degree_sum.tolist(), st.rowsum.tolist()
        pop, nda, india, deg, nbl, nbs = self.pop, self.nda, self.india, self.deg, self.nbl, self.nbs
        rng = self.rng
        rand = rng.random
        randrange = rng.randrange
        exp = math.exp
        sign, k = opt.sign, opt.k_now
        fair = opt.fair
        mm_on = fair and p.fair_mean_median
        ideal = opt.ideal
        lo = ideal * (1 - p.tolerance - 1e-9)
        hi = ideal * (1 + p.tolerance + 1e-9)
        comp = opt.compactness
        use_cut = comp.kind == "cut_edges"
        cw = comp.weight * S
        ref = comp.reference
        scale = opt.seat_scale
        inv_t = 1.0 / temperature
        inv_total = 1.0 / opt.total_votes if opt.total_votes > 0 else 0.0

        def sigmoid(z: float) -> float:
            if z > CLAMP:
                return 1.0
            if z < -CLAMP:
                return 0.0
            return 1.0 / (1.0 + exp(-z))

        def margin_value(nn: float, ii: float) -> float:
            t = nn + ii
            return sigmoid(sign * (nn - ii) / t / k) if t > 0 else 0.5

        def pp_of(c: int, ds: int, r: int) -> float:
            return HEX_PP * c / ((HEX_SIDES * c - ds + r) ** 2)

        def waste(nn: float, ii: float) -> float:
            """metrics.soft_wasted_gap of one district."""
            t = nn + ii
            p = sigmoid((nn - ii) / t / k) if t > 0 else 0.5
            return (ii - nn) + t / 2 * (2 * p - 1)

        def share(nn: float, ii: float) -> float:
            t = nn + ii
            return nn / t if t > 0 else 0.5

        if fair:
            W = opt.waste.tolist()
            Wsum = math.fsum(W)
            SH = opt.share.tolist()
            srt = sorted(SH)
            ssum = math.fsum(SH)
            mid, odd = S // 2, S % 2

            def fair_loss(wsum: float, median: float, mean: float) -> float:
                return S * (abs(wsum * inv_total) + (abs(median - mean) if mm_on else 0.0))

            def median_of() -> float:
                return srt[mid] if odd else (srt[mid - 1] + srt[mid]) / 2

            fair_now = fair_loss(Wsum, median_of() if mm_on else 0.0, ssum / S if mm_on else 0.0)
        else:
            V = opt.seat_val.tolist()
        PP = None if use_cut else opt.pp.tolist()

        trace = self.trace
        moved: set[int] = set()
        between: dict[tuple[int, int], int] = {}
        accepted = 0
        for _ in range(tries):
            v = randrange(n)
            A = a[v]
            r = nbl[v]
            nA = 0
            others = []
            for j in r:
                d = a[j]
                if d == A:
                    nA += 1
                else:
                    others.append(d)
            if not others or C[A] <= 1:
                continue
            B = others[int(rand() * len(others))]
            pv = pop[v]
            pa = P[A] - pv
            pb = P[B] + pv
            if pa < lo or pb > hi:
                continue
            nB = others.count(B)
            nO = len(others) - nB
            nv, iv = nda[v], india[v]
            na, ia = N[A] - nv, I[A] - iv
            nb, ib = N[B] + nv, I[B] + iv
            if fair:
                wa, wb = waste(na, ia), waste(nb, ib)
                new_wsum = Wsum - W[A] - W[B] + wa + wb
                if mm_on:
                    sa, sb = share(na, ia), share(nb, ib)
                    oa, ob = SH[A], SH[B]
                    del srt[bisect_left(srt, oa)]
                    del srt[bisect_left(srt, ob)]
                    insort(srt, sa)
                    insort(srt, sb)
                    new_median = median_of()
                    del srt[bisect_left(srt, sa)]
                    del srt[bisect_left(srt, sb)]
                    insort(srt, oa)
                    insort(srt, ob)
                    new_mean = (ssum - oa - ob + sa + sb) / S
                    new_loss = fair_loss(new_wsum, new_median, new_mean)
                else:
                    new_loss = fair_loss(new_wsum, 0.0, 0.0)
                gain = fair_now - new_loss
            else:
                va, vb = margin_value(na, ia), margin_value(nb, ib)
                gain = va + vb - V[A] - V[B]
            if use_cut:
                penalty = cw / ref * (nA - nB)
            else:
                ca, cb = C[A] - 1, C[B] + 1
                pa_new = pp_of(ca, DS[A] - deg[v], R[A] - nB - nO + nA)
                pb_new = pp_of(cb, DS[B] + deg[v], R[B] + nA - nB + nO)
                penalty = -comp.weight * (pa_new + pb_new - PP[A] - PP[B]) / ref
            delta = scale * (gain - penalty)
            if delta < 0 and (delta * inv_t < -CLAMP or rand() >= exp(delta * inv_t)):
                continue
            if nA > 1:  # A must stay in one piece: its neighbours of v must reach each other without v
                src = [j for j in r if a[j] == A]
                todo = [src[0]]
                left = set(src[1:])
                while todo and left:
                    x = todo.pop()
                    hit = left & nbs[x]
                    left -= hit
                    todo.extend(hit)
                if left:
                    continue
            # accept
            if trace is not None:
                trace.append(delta)
            a[v] = B
            moved.add(v)
            P[A], P[B] = pa, pb
            N[A], I[A], N[B], I[B] = na, ia, nb, ib
            C[A] -= 1
            C[B] += 1
            DS[A] -= deg[v]
            DS[B] += deg[v]
            R[A] += nA - nB - nO
            R[B] += nA - nB + nO
            if fair:
                if mm_on:
                    del srt[bisect_left(srt, oa)]
                    del srt[bisect_left(srt, ob)]
                    insort(srt, sa)
                    insort(srt, sb)
                    SH[A], SH[B] = sa, sb
                    ssum += sa + sb - oa - ob
                W[A], W[B] = wa, wb
                Wsum = new_wsum
                fair_now = new_loss
            else:
                V[A], V[B] = va, vb
            if not use_cut:
                PP[A], PP[B] = pa_new, pb_new
            for j in r:
                x = a[j]
                if x == B:
                    key = (A, B) if A < B else (B, A)
                    between[key] = between.get(key, 0) - 1
                elif x == A:
                    key = (A, B) if A < B else (B, A)
                    between[key] = between.get(key, 0) + 1
                else:
                    ka = (A, x) if A < x else (x, A)
                    kb = (B, x) if B < x else (x, B)
                    between[ka] = between.get(ka, 0) - 1
                    between[kb] = between.get(kb, 0) + 1
            accepted += 1

        opt.counts["flip_tries"] += tries
        opt.counts["flip_accepted"] += accepted
        if accepted:
            idx = np.fromiter(moved, dtype=np.int64, count=len(moved))
            st.assign[idx] = np.fromiter((a[i] for i in idx.tolist()), dtype=np.int32, count=len(idx))
            st.pop[:] = P
            st.nda[:] = N
            st.india[:] = I
            st.count[:] = C
            st.degree_sum[:] = DS
            for (i, j), d in between.items():
                st.between[i, j] += d
                st.between[j, i] += d
            st.rowsum[:] = st.between.sum(axis=1)
            opt.after_flips()
        return accepted
