"""Repair of a plan that starts outside the population tolerance, by moving population along a tree.

Annealing moves equalise a pair of districts, so a surplus diffuses across the map one pair at a time and a plan that
starts far out (real borders carry synthetic population) takes tens of thousands of steps. Here the surplus is carried
instead. The districts form a graph; a breadth-first tree of it gives every district except the root a parent. For a
district v, the population of v and everything below it, minus what that many districts should hold, is the flow that
must cross the edge from v to its parent (negative: the parent must send). Each edge is one move, run in an order in
which a district has received everything coming into it before it sends on, so a district never has to give what it
does not yet hold and a deficit larger than a leaf and its parent together is passed down from further up.

A move takes hexes from the sending district one at a time, always the one with the most neighbours already in the
receiving district, until the population moved is closest to the flow. A hex that used to belong to the receiver is
preferred and one that belongs to the sender is avoided, which keeps districts' original areas where it can. If that
leaves the sender in pieces the largest piece stays and the rest go to the receiver, which they touch, so both
districts stay in one piece. Flows are recomputed from the populations just before each move, so errors of a hex do
not add up. A move that cannot be made (two districts stopped touching, or the flow is smaller than any hex on the
border) is set aside until one of the two districts changes. Flows below a threshold are not moved; when a whole sweep
finds nothing to move the threshold is halved, down to a fraction of a percent of the ideal population.

Nothing here looks at votes, and while the repair is running nothing else changes the plan: a step in which the repair
has no move to make (the cooldown, COOLDOWN steps after a sweep found nothing to move) is spent idle (`repair_idle` in
the run's counts) and not on a search move, and the flips of the hybrid search wait until the plan is feasible. So the
repaired plan, and the step at which it becomes feasible, are the same whichever objective and party the search has,
as long as the repair itself finishes the job. (Before this was true only of the repair's own moves: the cooldown steps
ran ordinary, objective-dependent search moves. On UP with 403 seats + 100 new seats, favour NDA became feasible at step
2,165 and favour INDIA at 2,168, with 164 and 165 NDA seats; the README gives the numbers after the change.) When the
repair gives up (no lower total excess for five sweeps), the ramp of anneal.py finishes the repair with ordinary search
moves, which do depend on the objective: this happened on a BR assembly start with 5 districts left out of tolerance
(step 3,143), and the plans at the moment of feasibility then differ a little between objectives.
"""

import heapq
import random
from collections import deque

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import breadth_first_order, connected_components

from hexmander.optimize.base import Move, PlanState

START_FLOW = 0.3  # flows below this share of the tolerance (times the ideal population) are not moved at first
MIN_FLOW = 0.003  # the smallest flow worth a move, as a share of the ideal population
COOLDOWN = 25  # steps the search runs on its own after a sweep found nothing to move
ROOT_CANDIDATES = 24
GIVE_BACK = 2.0  # extra priority for a hex that originally belonged to the receiving district
KEEP_OWN = 1.0  # less priority for one that belongs to the sender
MAX_GIVEN = 0.9  # a district never gives more than this share of its population in one move


class Repair:
    def __init__(self, ideal: float, tolerance: float, seed: int, reference: NDArray[np.int32]) -> None:
        self.ideal = ideal
        self.threshold = START_FLOW * tolerance * ideal
        self.rng = random.Random(f"hexmander/repair/{seed}")
        self.reference = reference
        self.queue: deque[tuple[int, int, int]] = deque()  # (child, source, destination)
        self.members: dict[int, NDArray[np.int64]] = {}
        self.root: int | None = None
        self.sweeps = 0
        self.moves = 0
        self.dry_sweeps = 0  # sweeps in a row that made no move
        self.cooldown = 0
        self.blocked: set[tuple[int, int]] = set()
        self._loc: NDArray[np.int64] | None = None

    @property
    def exhausted(self) -> bool:
        return self.dry_sweeps >= 2 and self.threshold <= MIN_FLOW * self.ideal

    def next_move(self, state: PlanState) -> Move | None:
        """The next transfer of the current sweep, planning a new sweep when the last one is used up. None when no
        transfer is worth making (a few of those in a row end the repair, see `exhausted`)."""
        if self.cooldown > 0:
            self.cooldown -= 1
            return None
        for _ in range(3):
            if not self.queue:
                self._plan(state)
                self.sweeps += 1
            while self.queue:
                child, src, dst = self.queue.popleft()
                if state.between[src, dst] <= 0:
                    self.queue.clear()  # the two stopped touching: plan again from the plan as it is
                    break
                members = self.members[child]
                flow = float(state.pop[members].sum()) - self.ideal * len(members)
                if abs(flow) < self.threshold:
                    continue
                if (flow > 0) != (src == child):
                    src, dst = dst, src
                if (src, dst) in self.blocked:
                    continue
                move = self._transfer(state, src, dst, abs(flow))
                if move is None:
                    self.blocked.add((src, dst))
                    continue
                self.blocked = {p for p in self.blocked if src not in p and dst not in p}
                self.moves += 1
                self.dry_sweeps = 0
                return move
        self.dry_sweeps += 1
        self.cooldown = COOLDOWN
        if self.dry_sweeps >= 2 and self.threshold > MIN_FLOW * self.ideal:
            self.threshold = max(self.threshold / 2, MIN_FLOW * self.ideal)
            self.dry_sweeps = 0
        return None

    # -- planning -------------------------------------------------------------------------------------------

    def _plan(self, state: PlanState) -> None:
        seats = state.seats
        graph = csr_matrix(state.between > 0)
        if self.root is None:
            self.root = self._central(graph, seats)
        order, pred = breadth_first_order(graph, self.root, directed=False, return_predecessors=True)
        members: dict[int, list[int]] = {int(v): [int(v)] for v in order}
        for v in order[:0:-1]:
            members[int(pred[v])].extend(members[int(v)])
        self.members = {v: np.asarray(m, dtype=np.int64) for v, m in members.items()}
        edges = []
        for v in order[1:]:
            v = int(v)
            p = int(pred[v])
            m = self.members[v]
            flow = float(state.pop[m].sum()) - self.ideal * len(m)
            if abs(flow) >= self.threshold:
                edges.append((v, v, p) if flow > 0 else (v, p, v))
        waiting = np.zeros(seats, dtype=np.int64)
        for _, _, dst in edges:
            waiting[dst] += 1
        by_source: dict[int, list[tuple[int, int, int]]] = {}
        for e in edges:
            by_source.setdefault(e[1], []).append(e)
        ready = deque(v for v in {e[1] for e in edges} if waiting[v] == 0)
        self.queue.clear()
        while ready:
            v = ready.popleft()
            for e in by_source.pop(v, []):
                self.queue.append(e)
                waiting[e[2]] -= 1
                if waiting[e[2]] == 0 and e[2] in by_source:
                    ready.append(e[2])

    def _central(self, graph: csr_matrix, seats: int) -> int:
        """A district with a small greatest distance to any other, among a sample: the tree then has short paths."""
        candidates = self.rng.sample(range(seats), min(ROOT_CANDIDATES, seats))
        best, best_depth = candidates[0], seats + 1
        for c in candidates:
            order, pred = breadth_first_order(graph, c, directed=False, return_predecessors=True)
            depth = np.zeros(seats, dtype=np.int64)
            for v in order[1:]:
                depth[v] = depth[pred[v]] + 1
            if depth.max() < best_depth:
                best, best_depth = c, int(depth.max())
        return best

    # -- one transfer ---------------------------------------------------------------------------------------

    def _transfer(self, state: PlanState, src: int, dst: int, amount: float) -> Move | None:
        inst = state.inst
        n = inst.n
        asg = state.assign
        nb = inst.neighbours
        pop = inst.population
        nodes_src = np.flatnonzero(asg[:n] == src)
        if len(nodes_src) < 2:
            return None
        touching = (asg[nb[nodes_src]] == dst).sum(axis=1)
        amount = min(amount, MAX_GIVEN * float(pop[nodes_src].sum()))
        gain = {int(h): int(c) for h, c in zip(nodes_src, touching)}
        ref = self.reference

        def priority(h: int) -> float:
            return -(gain[h] + GIVE_BACK * (ref[h] == dst) - KEEP_OWN * (ref[h] == src))

        heap = [(priority(h), self.rng.random(), h) for h, c in gain.items() if c > 0]
        heapq.heapify(heap)
        taken: set[int] = set()
        moved = 0.0
        while heap:
            _, _, h = heapq.heappop(heap)
            if h in taken:
                continue
            if moved + pop[h] / 2 > amount:
                continue  # too big for what is left to move; a smaller hex may fit
            taken.add(h)
            moved += float(pop[h])
            if len(taken) >= len(nodes_src) - 1:
                break
            for g in nb[h]:
                g = int(g)
                if g in gain and g not in taken:
                    gain[g] += 1
                    heapq.heappush(heap, (priority(g), self.rng.random(), g))
        if not taken:
            return None
        keep = np.fromiter((h for h in nodes_src if int(h) not in taken), dtype=np.int64)
        keep = self._largest_piece(state, keep)
        union = np.flatnonzero((asg[:n] == src) | (asg[:n] == dst))
        stays = np.zeros(n, dtype=bool)
        stays[keep] = True
        return Move(src, dst, union, stays[union])

    def _largest_piece(self, state: PlanState, keep: NDArray[np.int64]) -> NDArray[np.int64]:
        """`keep` if it is one piece, else its piece with the most population."""
        inst = state.inst
        if self._loc is None:
            self._loc = np.full(inst.n + 1, -1, dtype=np.int64)
        loc = self._loc
        m = len(keep)
        loc[keep] = np.arange(m)
        local = loc[inst.neighbours[keep]]
        loc[keep] = -1
        rows, cols = np.nonzero(local >= 0)
        graph = coo_matrix((np.ones(len(rows), dtype=np.int8), (rows, local[rows, cols])), shape=(m, m))
        count, labels = connected_components(graph, directed=False)
        if count == 1:
            return keep
        weights = np.bincount(labels, inst.population[keep], count)
        return keep[labels == int(weights.argmax())]
