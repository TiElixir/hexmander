# Hexmander

A gerrymandering simulator for the Indian states of Uttar Pradesh (UP) and Bihar (BR). The map is real; the voters
added in later milestones are synthetic.

> **Synthetic data — not real demographics or results.**

Milestone 1 covers the hex grid: both states tiled with H3 cells, their adjacency graph, an API that serves them and a
map that draws them. Milestone 2 adds synthetic voters: a population density, seven social groups, expected NDA and
INDIA votes per hex, saved as scenarios and drawn on the map. Milestone 3 draws an initial district plan for a chosen
number of seats, picks winners and shows the result. Milestone 3b lets that plan start from the real constituencies
(assembly and Lok Sabha seats) instead of a random one. Milestone 4 searches for a plan that gives NDA or INDIA more seats, with a live view of the
search. Milestone 5 adds a fair objective, the full set of metrics, simulated reservation and a hybrid search.
Milestone 6 runs the three objectives side by side from one start (Compare), replays a run frame by frame and saves the replay as a video.
Milestone 7 measures how fast the search is, draws a random plan about 200 times faster at 403 seats, and adds an optional coarse-to-fine search.

## Setup

Needs Docker with the Compose plugin. Nothing else is installed on the host.

```sh
cp .env.example .env        # optional; every value has the same default in docker-compose.yml
docker compose up -d --build
```

`init` runs once (migrate, fetch the boundary files, build any missing grid and real-boundary plan) and exits; `api` and `worker` start after it
succeeds, and `frontend` starts once `api` is healthy. Everything binds to `127.0.0.1`: map on 5173, API on 8000,
Postgres on 5432, Redis on 6379. Open <http://127.0.0.1:5173>.

```sh
curl localhost:8000/health
curl localhost:8000/states
curl -H 'Accept-Encoding: gzip' --compressed 'localhost:8000/states/UP/hexes?res=7'
docker compose exec api pytest
```

The python and frontend services run as `HOST_UID:HOST_GID` (default 1000:1000) so files written to `./data` and
`./frontend` belong to you. The source trees are bind-mounted; the API and the Vite dev server reload on change.
Restarting never rebuilds a grid.

To add resolution 6 next to 7 (the existing grid is not touched):

```sh
HEXMANDER_H3_RESOLUTION=6 docker compose run --rm init
```

Set `HEXMANDER_H3_RESOLUTION=6` in `.env` to make 6 the default for the API as well.

## Architecture diagram

```mermaid
flowchart LR
    browser["Browser<br/>React, MapLibre, deck.gl"]
    api["api<br/>FastAPI"]
    redis[("Redis<br/>job queue, live frames")]
    worker["worker<br/>arq + child processes<br/>(the optimiser)"]
    db[("Postgres<br/>PostGIS + h3-pg")]
    init["init (runs once)<br/>migrate, fetch, build grids"]

    browser -- "REST /api" --> api
    browser <-- "WS /runs/{id}/live" --> api
    api -- "enqueue execute_run" --> redis
    redis -- "job" --> worker
    worker -- "publish snapshots" --> redis
    redis -- "pub/sub" --> api
    api <--> db
    worker <--> db
    init --> db
```

A request never runs the optimiser: `api` writes a `runs` row and enqueues a job, `worker` takes it, runs the search in a child
process, stores frames in Postgres and publishes snapshots to Redis, and `api` relays those to the browser's WebSocket.

## How the optimiser works

Read the Milestone 4 and 5 sections for the details; this is the shape of it.

1. **A start plan.** A real plan (assembly or Lok Sabha constituencies projected onto the hexes), a random plan (recursive bisection of
   random spanning trees, a couple of seconds even at 403 seats), or the final plan of an earlier run. Optionally `new_seats` extra districts are cut from the most
   populous ones first.
2. **Repair.** A start outside the population tolerance is first carried inside it by moving population along a tree of districts,
   looking at no votes, so every objective starts its search from the same feasible plan.
3. **Search.** Simulated annealing over plans. A step re-splits two neighbouring districts (ReCom: merge them, draw a spanning tree,
   cut it in two balanced halves) and then tries a batch of single-hex moves across district borders. Every district stays in one
   piece and inside the tolerance at every step. Optionally (`coarse`, Milestone 7) the first part of the steps runs on the grid one
   resolution coarser, where a step is several times cheaper, and the plan is then projected onto the full grid for the rest.
4. **Objective.** A smooth seat count (each district's margin through a sigmoid, so a close seat is worth part of a seat) for
   *favour NDA* or *favour INDIA*, or the absolute efficiency gap for *fair*, minus a small compactness penalty. A worse plan is
   accepted with a probability that falls with the temperature, which is cooled over the steps.
5. **Result and stream.** The best plan seen is the result. Every half second the run publishes a snapshot to the live view, and
   every tenth snapshot is stored as a keyframe, which is what the replay plays.

## Architecture so far

```
docker-compose.yml     db, redis, init (one-shot), api, worker, frontend
config/app.yaml        resolution, island threshold, states; HEXMANDER_<KEY> env vars override top-level scalars
config/groups.yaml     placeholder scenario defaults: density, clusters, social groups, city centres
config/baseline.yaml   explicit, evidenced corrections to the constituency file (PC overrides)
data/sources.yaml      pinned source URLs, sha256, licence, credit
data/fetch.py          download to data/raw, verify sha256, write per-state outlines to data/processed
docker/db/Dockerfile   postgis/postgis:17-3.7 + postgresql-17-h3
backend/migrations/    plain ordered .sql, applied once each by hexmander.migrate
backend/src/hexmander/
    geo/grid.py        pure functions: cells, adjacency, islands
    geo/store.py       SQL for grids and hexes
    geo/baseline.py    real constituencies onto hexes: containment, nearest, fragment merge, empty-constituency rescue
    geo/constituencies.py  reads the DataMeet shapefile for one state, validates counts, names and PC overrides
    geo/build_baseline.py  builds and stores the missing baseline plans (called by `init`)
    geo/plans.py       SQL for plans
    geo/pc_check.py    optional IoU check of PC_NO against an independent outline file (never used by the app)
    bootstrap.py       build missing grids (the init service)
    voters/density.py  population density from a baseline, Gaussian city peaks and seeded noise
    voters/groups.py   cluster fields, group populations (iterative proportional fitting), expected and binomial votes
    voters/scenario.py parameter models and validation, defaults, named random streams, params hash, `generate`
    voters/wire.py     binary layout of the arrays endpoint
    voters/store.py    SQL for scenarios
    districting/graph.py    adjacency graph (node id = idx, population attribute), district contiguity
    districting/seed.py     seat cap, initial plan (bisection, with gerrychain's recursive_tree_part as the fallback), plan checks
    districting/bisect.py   the random plan: recursive bisection of random spanning trees (Milestone 7)
    districting/metrics.py  FPTP winners, margins, efficiency gap, population deviation (pure numpy)
    districting/store.py    SQL for runs and results
    optimize/coarse.py      the coarse grid derived from the fine one, projecting plans down and up (Milestone 7)
    worker/runs.py          runs a queued plan in a child process, marks it done or failed
    api/               FastAPI app (routes: states, scenarios, plans, runs)
    worker/            arq worker: `ping` and `execute_run`
    api/routes/compare.py   POST /compare: three runs from one start (Milestone 6)
frontend/src/compare/   the Compare view; frontend/src/panels/ReplayPanel.tsx replays one run on the map
backend/bench/         anneal_bench.py (where the time goes) and search_bench.py (steps per second, Milestone 7)
frontend/              Vite + React + TypeScript map (see below)
```

Postgres has `postgis`, `h3`, `postgis_raster` and `h3_postgis` (the last needs the raster extension, which the image
ships).

### Hex order

`geo_to_cells` returns the cells whose centre lies inside the state outline. They are sorted by their 64-bit integer H3
index, islands are dropped, and the position in that list is the hex's `idx`. This is the fixed order that every later
per-hex array uses. A cell cannot belong to both states; the build asserts it.

### Schema

- `grids(state, res, n_hexes, bbox, log jsonb, built_at)`, primary key `(state, res)`. `log` holds the component
  sizes, dropped islands and bridges.
- `hexes(state, res, idx, h3 h3index PRIMARY KEY, centroid geography(Point,4326), neighbours int[], bridge_neighbours int[])`,
  unique `(state, res, idx)`. `neighbours` lists the `idx` of every adjacent hex in the same state; `bridge_neighbours`
  is the subset of those that are bridge edges rather than real adjacency.

### API

| Route | Notes |
| --- | --- |
| `GET /health` | 200 when the database answers |
| `GET /states` | codes, names, default resolution, built grids with hex counts |
| `GET /states/{state}/hexes?res=` | JSON array of H3 id strings in `idx` order. gzip, weak `ETag`, 304 on `If-None-Match`. 404 for an unknown state or an unbuilt `res`. `res` defaults to the configured one |

### Frontend

Vite, React 19, TypeScript (strict), Tailwind 4, MapLibre GL 5.24.1 and deck.gl 9.4.2 (`MapboxOverlay` in overlaid
mode, one `H3HexagonLayer` per state). The dev server proxies `/api` to the `api` service, so the browser only talks to
port 5173.

- The left panel picks Uttar Pradesh, Bihar or both, and lists the hex count per shown state. The map fits to the
  selection. It fits again when its container changes size or it
  finishes loading, unless the person has panned or zoomed since the last fit (a resize between the first fit and the
  first paint used to leave it cropped). Hovering a hex shows its id, its `idx` and its state.
- Hex ids are fetched once per state and resolution and kept in memory. The array keeps the API's `idx` order and the
  same reference is handed to deck.gl every time, so later milestones can recolour by index.
- The basemap is OpenFreeMap Positron. If its style fails, or tiles and fonts have not loaded within 6 s, the map switches to Carto
  Positron and the credits line says so.
- `node_modules` lives in the image at `/app/node_modules`, one level above the bind-mounted `/app/frontend`, so no
  root-owned directory appears in `./frontend`. Vite's cache goes to `/tmp`.
- Checks inside the container: `docker compose exec frontend tsc --noEmit` and `docker compose exec frontend vite build`
  (the build writes `frontend/dist`, which is gitignored).

## Voters (Milestone 2)

> **Synthetic data — not real demographics or results.** Every default in `config/groups.yaml` is a placeholder
> round number. None of it describes a real community, region or election; tune it to taste.

A *scenario* is `(state, res, seed, params)`. Everything is a pure function of those, so the same request always gives
the same bytes. `params` is the full parameter set, saved with the scenario after the defaults have been filled in.

### Model

- **Density.** People per km² at a hex centre is `baseline` plus one Gaussian peak per city (height `peak_height` times
  the city's `height_weight`, standard deviation `spread_km` times its `spread_weight`, great-circle distance), times
  mean-1 lognormal noise with sigma `noise`. UP has ten cities and Bihar six, at their real coordinates; every city
  has weight 1. Population is density times the nominal H3 cell area for the resolution (5.16 km² at res 7), so all
  hexes at a resolution have the same area here; real cells in UP at res 7 range from 4.93 to 5.50 km².
- **Groups.** General, OBC, EBC, SC, ST, Muslim and Other, listed in `config/groups.yaml` (the list there is the list
  the API accepts). Each has a statewide `share`, `clumping` (0 to 1), `p_nda` and `turnout`. `P(INDIA)` is `1 - p_nda`;
  there are only two alliances. Shares are divided by their sum, and the effective shares are returned.
- **Clumping.** Each group gets `count` Gaussian clusters (spread `spread_km`) at seeded hexes with seeded relative
  heights. The group's spatial weight is `(1 - clumping) + clumping * field`, with the field scaled to a
  population-weighted mean of 1. Hex mixes are proportional to `a_g * weight`, and iterative proportional fitting finds
  the scales `a_g` so that statewide group totals equal `share * total` (worst relative error is stored in
  `fit.max_relative_error`, typically 1e-10). Hex totals equal the density exactly. With clumping 0 for every group
  each hex has the same share, bit for bit.
- **People versus voters.** There is no age structure: `turnout` is applied to a group's whole population, so
  "population" here is closer to "electorate".
- **Votes.** Expected: `NDA = pop * turnout * p_nda`, `INDIA = pop * turnout * (1 - p_nda)`. With the binomial toggle on,
  voters are drawn from `Binomial(round(pop), turnout)` and NDA from `Binomial(voters, p_nda)`, per group and hex.
- **Randomness.** Each purpose has its own numpy `SeedSequence` stream, keyed by the seed and by name: `density/noise`,
  `cluster/<group>`, `binomial/<group>`. Changing one group's P(NDA) leaves populations untouched, changing one group
  leaves the other groups' clusters and draws where they were, and raising the cluster count adds clusters without
  moving the earlier ones.

### Storage

```
scenarios(id, state, res, seed, params jsonb, params_hash, created_at)   UNIQUE (state, res, seed, params_hash)
scenario_hexes(scenario_id PK, n_hexes, group_names, population, nda_votes, india_votes, summary jsonb)
```

`scenario_hexes` has one row per scenario; the three arrays are zlib-compressed little-endian float32 `bytea`
(population is `(groups, hexes)`, group-major). The alternative is one row per hex and group, which would be 46,710 x
10 rows (about 470,000) per UP scenario at res 7. Nothing in the application ever asks a question of a single hex or
filters on a vote count: a scenario is written once and read whole, to be streamed to the browser or handed to the
optimiser as numpy arrays in `idx` order. As rows that is slow to insert, costs far more space than the 1.5 MB the
compressed blobs take, and needs an `ORDER BY` and a pivot to get back what was put in. Aggregates that would be SQL
queries on a row-per-hex table (totals, shares, the largest hex) are computed before the float32 cast and kept in
`summary`. `params_hash` is the sha256 of the canonical resolved params plus an algorithm version, so an identical
request returns the existing row, however its keys are ordered or its numbers spelled. `params` is stored fully
resolved, so editing `config/groups.yaml` later cannot change an old scenario.

### API

| Route | Notes |
| --- | --- |
| `GET /scenarios/defaults?state=` | the YAML defaults for the state (including its cities) and the validation limits |
| `POST /scenarios` | body `{state, res?, seed, params}`; `params` is partial, anything omitted comes from the defaults. 201 when generated, 200 when an identical scenario existed. Returns the metadata below |
| `GET /scenarios/{id}` | metadata: `params`, `params_hash`, `n_hexes`, `total_population`, `max_hex_population`, `votes` (totals, expected statewide `nda_share` and `india_share`, turnout, mode), per-group `effective_share`, `realised_share`, `population`, votes, and `fit` |
| `GET /scenarios/{id}/arrays` | binary arrays, below. Weak caching: `ETag`, `no-cache`, 304 |

Validation is strict: ranges are enforced, `NaN` and `Infinity`, booleans and strings where numbers belong, unknown
keys and unknown group names are rejected. Errors are `422` with FastAPI's list shape, `[{loc, msg, type}]`, e.g.
`loc: ["body", "params", "groups", "SC", "p_nda"]`. A state or resolution without a grid is `404`. Parameters that pass
validation but cannot be generated (zero population) are `422` with `loc: ["body", "params"]`.

`max_hex_population` is there for the seat-feasibility check in later milestones.

**Arrays format.** `uint32` little-endian header length `L` (a multiple of 4), then `L` bytes of UTF-8 JSON padded with
spaces, then float32 little-endian arrays that start at byte `4 + L`, so the data is 4-byte aligned. The header is
`{format, version, dtype, byte_order, n_hexes, groups, arrays}`; `arrays` lists, in order, `population` for each group,
then `nda_votes`, then `india_votes`, each `n_hexes` long and in `idx` order. In JavaScript:
`new Float32Array(buffer, 4 + L, arrays.length * n)`. `voters/wire.py` encodes and decodes it, and the frontend has the
same decoder in `src/lib/arrays.ts`.

### Panel and map

- **Scenario** (left panel): seed with a Randomise button, density controls (baseline, city peak height, spread, noise),
  cluster count and spread, a collapsible group editor (share, clumping, P(NDA), turnout, each a slider and a number
  field, with the share sum and the normalised shares shown), a binomial toggle, and Reset parameters to defaults
  (the seed is kept). Edits are debounced by 300 ms, a new request aborts the one in flight, and a response for a
  replaced request is dropped; the last good scenario stays on the map meanwhile. Number fields reject out-of-range
  input in place and keep the last valid value.
- **Map layer**: grid only; population density; density of one chosen group. Density is people per km², drawn on a
  single-hue blue ramp (steps 100 to 700 of the dataviz reference palette) over a log scale, because the city peaks
  give a heavy tail that a linear ramp would flatten into one shade. The scale runs from the 2nd percentile of positive
  values (never more than three decades below the maximum) to the maximum, shared by the states shown. The legend
  gives units, the scale type and ticks. Result and per-group tables give the same numbers as text.
- **Recolouring** does not touch the data: the id array keeps its reference, the layer's `getFillColor` reads a
  `Uint8ClampedArray` by index, and `updateTriggers.getFillColor` carries a version number. Measured in node on the
  real UP res 7 scenario (46,710 hexes): choosing the log domain takes about 3.5 ms (a percentile sort) and writing the
  colours about 0.8 ms. The time deck.gl needs to upload the attribute and redraw was not measured.
- **Hover** shows the hex's population by group and its expected NDA and INDIA votes.
- **Both** keeps one scenario per state with the same seed and params; the server fills in each state's cities.

## Initial plan (Milestone 3)

> **Synthetic data — not real demographics or results.** Winners and seat counts come from synthetic votes.

A *run* is `(scenario, seats, tolerance, seed, objective)`. This milestone only has objective `initial`: one plan, no
optimisation. The plan is drawn by the worker, never inside a request.

### Rules

- **Plan.** Drawn by recursive bisection of random spanning trees (`districting/bisect.py`, Milestone 7; see that section), seeded, so
  the same graph, seats, tolerance and seed give the same assignment. The first implementation, gerrychain 1.0's
  `recursive_tree_part`, is kept as `method="recursive_tree_part"` and is what a draw falls back to if bisection cannot cut. Districts are
  numbered by their lowest hex `idx`, which only makes the numbering stable; the UI shows the number plus one.
- **Population tolerance** is a hard constraint: every district is within `tolerance` of `total / seats`. The default is
  10%, the API accepts 1% to 30%.
- **Contiguity** is a hard constraint, over the stored `neighbours` (bridge edges included). Every plan is re-checked
  after the draw (every hex assigned, exactly `seats` non-empty districts, within tolerance, one connected
  piece each); a plan that fails the check counts as a failed attempt.
- **Attempts are bounded.** One plan gets 3 attempts with fresh seeds per method (bisection, then `recursive_tree_part` with 200 spanning
  trees for each district), and the whole run gets 900 s (`worker/runs.py`). A run that cannot find a plan ends as `failed` with a message,
  never hangs.
- **Seat cap.** `max seats = min(floor(n_hexes / 20), floor(total_population * (1 + tolerance) / largest_hex))`. The
  first term is the 20-hexes-per-district guideline. The second exists because a district may hold at most
  `total / seats * (1 + tolerance)` people, so one very big hex can make a plan impossible. The minimum is 2.
- **Winner.** First past the post on the two alliances' vote totals in the district. Exactly equal totals (including no
  votes) are a tie: reported as `tie`, counted in `seats.tie`, and given to neither alliance.
- **Margin.** `(NDA - INDIA) / (NDA + INDIA)` for a district, positive when NDA leads. A seat is competitive when its
  absolute margin is under 5%.
- **Efficiency gap.** `(wasted INDIA - wasted NDA) / total votes`, positive when the plan favours NDA. A vote is wasted
  if it is cast for the loser, or for the winner beyond half of the district's votes. A tied district wastes equally on
  both sides and does not move the numerator. The derivation is in the docstring of `districting/metrics.py`.

### Storage

```
runs(id, scenario_id, objective, seats, tolerance, params jsonb, seed, status, error, started_at, finished_at, created_at)
run_results(run_id, seq, kind 'initial'|'keyframe'|'final', assignment bytea, metrics jsonb)
```

`status` is `queued`, `running`, `done`, `failed` or `cancelled`. `assignment` is the district of every hex in `idx`
order as a little-endian `uint16` array, zlib-compressed; it is read and written whole, like the scenario arrays. A
plan belongs to exactly one scenario id: a scenario with other parameters or another seed is another id and has no
plan. `metrics` holds the totals below plus per-district columns (`population`, `nda`, `india`, `margin`, `deviation`,
`winner`), and `plan` (method, attempts, seconds).

### API

| Route | Notes |
| --- | --- |
| `GET /runs/seat-cap?scenario_id=&tolerance=` | `min_seats`, `max_seats`, `limit` (`hexes` or `population`, whichever binds), both limits and the numbers behind them |
| `POST /runs` | body `{scenario_id, seats, tolerance, seed, objective: "initial"}`. 202 with the queued run. 422 for bad input, and for too many seats with `loc: ["body", "seats"]`, `type: "infeasible"`, the reason in `msg` and the cap in `ctx`. 404 for an unknown scenario. 503 if the queue is down |
| `GET /runs/{id}` | status, `error`, timestamps, `result` (`seq`, `kind`) and `metrics` once there is a plan |
| `GET /runs/{id}/assignment` | `application/octet-stream`, 2 bytes per hex, little-endian `uint16`, idx order, districts numbered from 0. `ETag`, 304. 409 until the run has a plan |

Metrics: `seats {NDA, INDIA, tie}`, `vote_share {NDA, INDIA}`, `population {total, ideal, max_deviation, min_deviation}`,
`competitive_seats`, `efficiency_gap`.

### Worker

`execute_run` takes a run from `queued` to `running` and then `done` or `failed`. The plan is computed in a child
process (a pool of four since Milestone 6), so the event loop and arq's heartbeat stay alive, a plan that overruns is stopped by an alarm
inside the child, and a hard timeout kills the child. The graph is cached per `(state, res)` in the child; its
population is replaced for every run. When the worker starts, any run still `running` was lost with the previous
worker and is marked `failed`. A restart picks up the new code only after `docker compose restart worker`.

### Time

**These are the Milestone 3 numbers, with gerrychain's `recursive_tree_part`.** Milestone 7 replaced it (see "Random plan draw time"
below: 403 seats in about 2 s). Initial plan, 10% tolerance, res 7, seed 1, one plan on an otherwise idle machine, wall time of `initial_plan`:

| State | Seats | Time | Population deviation |
| --- | --- | --- | --- |
| UP | 80 | 77.7 s | -9.39% to +9.96% |
| UP | 403 | 450.9 s | -9.97% to +9.99% |
| BR | 40 | 12.4 s | -8.97% to +9.76% |
| BR | 243 | 88.9 s | -9.79% to +9.59% |

The cost grows with seats times hexes, because `recursive_tree_part` draws a spanning tree over all remaining hexes to
cut off each district. UP at 403 seats was over the three minutes that count as usable. The fix, splitting hierarchically so that the cost is
hexes times the log of the seat count, is what Milestone 7 does.

### Frontend

- **Districts** panel (left): a seats slider per state whose maximum is the cap from `/runs/seat-cap` (the reason it
  binds is printed under it), a population tolerance slider (default 10%), a plan seed, and a draw button per state.
  A run shows queued, drawing with elapsed time, or the server's failure message. In *Both* each state has its own seat
  count and its own run.
- **Map layer** gains *District winner* (flat saffron for NDA, blue for INDIA, grey for a tie) and *Winning margin*
  (the same hues, darker for a bigger margin, neutral grey at an even split). District colours go through the existing
  `updateTriggers.getFillColor` pattern; the id array keeps its reference.
- **Borders** are one `PathLayer` per state, built from `cellsToMultiPolygon` per district in slices of about 10 ms, and
  rebuilt only when the plan changes. Measured in node on the real BR res 7 plan (17,847 hexes, 40 districts): about
  170 to 215 ms in all, 9,749 vertices, longest slice 35 ms.
- **Plan result** panel: a large `NDA X - Y INDIA` counter, votes and seats per alliance in a table, population
  deviation against the limit, competitive seats and the efficiency gap with the side it favours. Alliances are never
  told apart by colour alone: the names are always written, and the marker beside them is a square for NDA and a
  diamond for INDIA. Saffron against blue stays apart under red-green colour blindness (separation checked with the
  dataviz palette validator: CVD delta E 26.6, normal vision 35.2). The pale end of each margin ramp is under 3:1
  against the basemap, so margins are also given as numbers in the tooltip.
- **Hover** adds the district number, its alliance totals, the winner and margin, and its population against the equal
  share.
- A plan is dropped when its scenario id changes, and a run in flight for the old scenario is abandoned.

## Real borders (Milestone 3b)

A run can start from the real constituencies instead of a random plan. The UI's *Initial plan* selector offers Random,
Real assembly (2008 delimitation) and Real Lok Sabha.

> **Synthetic data, real borders.** The borders are real. The population on them is synthetic, so the real
> constituencies come out far from equal in population here. That is shown as a plain number, not treated as an error.

### Source and derivation

Only assembly constituencies (ACs) are loaded, from the DataMeet shapefile at a pinned commit (four files, each with
its own sha256 in `data/sources.yaml`). Lok Sabha seats (PCs) are not loaded: they are derived by merging the ACs that
carry the same `PC_NO`. Facts checked on the file: `ST_NAME` is `UTTAR PRADESH` or `BIHAR` (matched exactly, never by
substring), 403 / 80 and 243 / 40 ACs / PCs, `AC_NO` is 1..n with no gap or repeat, `PC_NO` is 1..n, every PC has one
name, every geometry is valid. `init` and the builder fail loudly if any of that stops being true. Two Bihar ACs share
a name (Kalyanpur 16 and 131, Pipra 17 and 42), so nothing is keyed by name. `(SC)` and `(ST)` suffixes are cut from
names and kept as a `reserved` field exactly as the file writes them (the file is not consistent about them, so treat
`reserved` as unverified). District order is the official number: district `d` is constituency `d + 1`, so the order
is stable and a later milestone can animate from it.

The dataset's own README warns of some shift and wrong names. Nothing here corrects that beyond the PC override below.

### Projection onto hexes

Done in a projected CRS (EPSG:7755, India NSF Lambert conformal conic), per level, by `geo/baseline.py`:

1. each hex goes to the constituency whose polygon contains its centre (a centre in two polygons takes the lower
   index; none occurs in the real data);
2. a hex inside none goes to the constituency whose polygon is nearest, by distance to the polygon rather than to a
   centroid;
3. a piece of a constituency cut off from its largest piece is merged into the neighbour it shares the most hex edges
   with (lowest index on a tie), repeated until no piece is left. The largest piece always stays, so this never empties
   a constituency;
4. a constituency left with no hex takes the hex that overlaps it most, provided the constituency it is taken from
   stays non-empty and in one piece; otherwise the next best overlap, then the nearest hexes. Each case is logged.

PC plans are the union of the AC plan, then step 3 again at PC level. Every stored plan is checked to have every
district non-empty and in exactly one piece (over the stored `neighbours`) before it is saved.

Cleanup log, res 7 (counted per hex; `reassigned` is every hex whose final constituency differs from the one steps 1
and 2 gave it, split by the last step that moved it):

| State | Level | Hexes | Centre inside | Outside all (nearest) | Fragments merged | Hexes moved by merging | Rescued | Reassigned |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| UP | AC (403) | 46,710 | 46,635 | 75 (farthest 2.65 km) | 43 | 61 | 1 (Varanasi South, from Mughalsarai) | 62 |
| UP | PC (80) | 46,710 | | | 0 | 0 | | 0 |
| BR | AC (243) | 17,847 | 17,809 | 38 (farthest 0.75 km) | 24 | 58 | 0 | 58 |
| BR | PC (40) | 17,847 | | | 0 | 0 | | 0 |

Sishamau (Kanpur, 4.6 km2) ended with 2 hexes by centre containment, so the rescue was not needed there; Varanasi South
was the one AC with no centre inside. The thinnest results: UP Varanasi South and Arya Nagar 1 hex each, BR Bankipur and
Bhagalpur 2 each. At res 6 four UP ACs and three BR ACs need the rescue (checked in memory, not stored). The log is
stored with each plan (`plans.log`) and returned by `GET /plans`; the result panel shows the reassigned count and its
breakdown.

### PC check and override

`python data/fetch.py --only pc_check` downloads the ECI-derived 2024 Lok Sabha outlines (a gist, pinned URL and sha256 in
`data/sources.yaml`) into `data/raw`, and `python -m hexmander.geo.pc_check` compares them with the PC_NO of each AC:
derived PCs are matched to the file's PCs by best IoU, and every AC with more than half its area in a different PC is
listed. That file has no stated licence, so it is a check only: not read by the app, not shipped, not displayed, and it is
not fetched by `init`. Result: the only AC that disagrees is Noorpur (UP AC 24, filed under Moradabad, PC 6): 93.5% of its
area lies in the outlines' Nagina and 1.7% in Moradabad. With it moved, Nagina and Moradabad have 5 ACs each and their IoU
rises from 0.76 to 0.90 and from 0.79 to 0.91. The correction is the one entry in `config/baseline.yaml`, with that
evidence; a state with an override stores both its plans under a source label ending in `+pc-overrides`. Lowest IoU left
after the correction: UP Kanpur 0.74 (a 120 km2 city seat, where outline generalisation counts most), Bihar Patna Sahib 0.88.

### Storage and API

```
plans(id, state, res, level 'AC'|'PC', source, n_districts, assignment bytea, names jsonb, log jsonb, created_at)
      UNIQUE (state, res, level, source)
runs.plan_id  (null for a random start), runs.tolerance is null for a real start
```

`assignment` is stored like a run's (little-endian `uint16`, zlib). `names` has one object per district in order:
`number`, `name`, `reserved`, and for ACs `pc_no` and `pc_name`, for PCs `acs`. `init` builds any plan that is missing
for the configured resolution and does nothing when they exist.

| Route | Notes |
| --- | --- |
| `GET /plans?state=&res=` | stored plans with `n_districts`, `names`, `log`; `res` defaults to the configured one; 404 for an unknown state |
| `GET /plans/{id}/assignment` | `application/octet-stream`, 2 bytes per hex, little-endian `uint16`, idx order, districts from 0. `ETag`, 304 |
| `POST /runs` | `initial_plan` is `{"kind":"random"}` (the default; `seats`, `tolerance`, `seed` required as before) or `{"kind":"baseline","plan_id":N}`. A baseline run takes its seat count from the plan; a different `seats` is a 422 (`loc: ["body","seats"]`, `type: "baseline_seats"`, `ctx.required`), a plan of another state or resolution is a 422, an unknown plan a 404. `tolerance` and `seed` are ignored for it |

A baseline run goes through the same queue and worker. It does not enforce the population tolerance; it records the
metrics, including `population.max_deviation` and `min_deviation` and the per-district `deviation`, and
`plan.tolerance_enforced: false`. `GET /runs/{id}` gains `initial_plan` (`kind`, `plan_id`, `level`, `source`).

Largest population deviation on the default synthetic scenario (seed 42, res 7), real plans against the equal share:

| State | Level | Deviation | Districts more than 10% off |
| --- | --- | --- | --- |
| UP | AC | -98% to +473% | 366 of 403 |
| UP | PC | -58% to +173% | 76 of 80 |
| BR | AC | -82% to +600% | 232 of 243 |
| BR | PC | -63% to +221% | 37 of 40 |

### Frontend

The *Initial plan* selector sits at the top of the Districts panel. With a real plan chosen the seat slider is locked to
the real count with the reason printed under it (the tolerance and seed controls are hidden, since neither applies), the
button loads the real plan, hovering a hex shows the constituency's real name, number, reservation as the file has it
and, for ACs, its Lok Sabha seat, and the result panel states the population deviation and how many districts are more
than 10% off in a bordered note rather than an alert, with the projection log in a details block. The footer credits
DataMeet.

## Annealing and live stream (Milestone 4)

> **Synthetic data, not real demographics or results.** The seat counts below come from synthetic votes. Optimising a
> plan for one alliance is a simulation of what a gerrymander could do, not advice for drawing real boundaries.

Two objectives, `favour_nda` and `favour_india`, search for a plan that gives one alliance more seats than the plan it
starts from. The search is simulated annealing in `backend/src/hexmander/optimize/`; the worker streams its progress
to the browser while it runs.

### Search

- **Interface** (`optimize/base.py`). `Optimizer.init(instance, params)`, `step()` (one proposal, returns the state),
  `metrics()`, plus `done` and `best_assignment`. `Annealer` (`anneal.py`) is the only implementation. The search is
  pure: the same starting assignment, params and seed give the same plan, whatever the machine is doing.
- **Move** (`proposals.py`, pluggable by name; since Milestone 5 the default is `hybrid`, which is `pair_recom` plus single-hex
  flips, see the Milestone 5 section). `pair_recom` picks two adjacent districts, merges them and
  calls gerrychain's `bipartition_tree` to cut the merged region in two, with the pair's own mean population as the
  target. `recom` is gerrychain's `recom` on a `Partition` kept in step with the search. **Why the default is not
  `recom`:** gerrychain's `recom` takes one fixed ideal population for the whole plan. A start plan that is outside the
  tolerance (every real-border start) has pairs whose mean is nowhere near that ideal, and for those the move finds no
  split. `pair_recom` measures a pair against its own mean, and against a tolerance that is wide early and tight late,
  so it can also repair a bad start. It is the same operation otherwise (spanning tree, balanced edge cut) and keeps
  every district in one piece. District ids stay stable: each new half takes the id of the old district it overlaps
  most, which is also what makes the per-district `kept_area` mean something.
- **Objective.** Both maximise `sum over districts of sigmoid(s * margin / k)` minus a compactness penalty, where the
  margin is `(NDA - INDIA) / (NDA + INDIA)` and `s` is `+1` for NDA and `-1` for INDIA. The sigmoid is a smooth seat:
  a district at an even split is half a seat, so a close district gives the search a gradient that the hard count
  would not. `k` is the width: the default is 0.005 because the default scenario's district margins are within a point
  or two (standard deviation about 1.2% at 40 districts); with a larger `k` the sum is almost linear in the margin and
  the search maximises vote share, not seats. Compactness is a penalty in seats and zero at the starting plan:
  `cut_edges` is `w * seats * (cut / cut0 - 1)` and `polsby_popper` is `w * seats * (1 - mean PP / PP0)`; the default
  weight is 0.05.
- **Schedule.** Metropolis acceptance, temperature `temp_start` (0.03) to `temp_end` (0.002), geometric or linear over
  `steps` (default 2000, at most 500,000). Temperature is in seats.
- **Feasibility: repair first.** Contiguity is hard at every step. A start outside the population tolerance (every
  real-border start, and every plan with seats added) is first repaired by carrying population along a tree
  (`optimize/repair.py`), one move per step, until every district is inside; the search proper starts from that plan.
  Moves that only equalise two neighbours (what the search itself does) spread a surplus one pair at a time, which took
  50,000 steps for Bihar's assembly constituencies and did not finish for Uttar Pradesh's in 100,000. Here the
  districts' neighbour graph gets a breadth-first tree from a central district. For each district, what it and
  everything below it hold, minus what that many districts should hold, is the flow that has to cross the edge to its
  parent (or come down it). Each edge is one move, run in an order in which a district has received everything coming
  into it before it sends on, so a deficit larger than a district and its neighbour together is passed down from
  further up, and a surplus of several districts is carried up in one sweep. A move takes hexes from the sender one at a
  time, always the one with the most neighbours already in the receiver, and (to keep area where it was) preferring
  hexes that used to belong to the receiver and not those that belong to the sender; it stops when the population moved
  is closest to the flow. If that splits the sender, the larger piece stays and the rest go to the receiver, which they
  touch, so both stay in one piece. Flows are recomputed from the populations just before each move, so errors of a
  hex do not add up; two districts that stopped touching end the sweep and the next sweep starts from the plan as it is.
  The repair looks at no votes: both objectives get the same repaired plan. `repair=false` turns it off. If it makes no
  progress for five sweeps the search falls back to the ramp below.
- **Feasibility: the ramp (fallback).** Population is a penalty `lambda * total excess` over the tolerance (the part of
  a district's deviation beyond it). A start that is outside and not repaired gets a ramp
  over `ramp_fraction` (0.5) of the steps: `lambda` grows geometrically from 1 to 1000, a pair is judged against a
  relaxed pair-relative tolerance that shrinks from `relaxed_tolerance` (0.5) to the real one, and the seat score and
  compactness penalty are scaled up from 0 to full. After the ramp, or once the plan is
  feasible, a move is rejected if it makes a district that is outside the tolerance worse. While the plan is still
  infeasible a district that is inside may be pushed out, if the pair's total excess falls: that is how a deficit is
  handed along. Once the plan is feasible nothing may leave the tolerance, so a run that starts feasible, or has been
  repaired, never leaves it. Pairs are drawn with weight towards districts that are over or under (`focus`, 100).
- **Result.** The plan returned is the best seen, by `(feasible, objective)`; if nothing was feasible it is the one
  with least total excess. If the final plan is not within tolerance the run still ends `done`, with `feasible: false`
  and a `note` naming the districts that fail and by how much. A cancelled run keeps its best plan and ends
  `cancelled`. **Time limit.** A run that reaches `time_limit_seconds` (default 30 minutes) stops at that step and ends
  `done` with its best plan, `stopped_by_time: true` in `metrics.run` and the final frame, and a `note` saying so
  ("Stopped at the 1800 s time limit after N of M steps"); it is not a failure. Only a worker that does not answer
  at all, for the limit plus 30 s, fails the run.

### Storage and API

`runs.objective` allows `initial`, `favour_nda` and `favour_india` (migration `006_optimize.sql`) and, since Milestone 5, `fair` (migration `007_fair.sql`, additive), and `runs.start_run_id`
points at the run an optimisation started from. Everything else about a run is in `runs.params`.

| Route | Notes |
| --- | --- |
| `POST /runs` | `objective: "favour_nda" or "favour_india"` with `initial_plan` `{"kind":"run","run_id":N}` (the plan of a finished run on the same scenario), `{"kind":"baseline","plan_id":N}` or `{"kind":"random"}` with `seats`, and optionally `steps`, `temp_start`, `temp_end`, `schedule`, `k`, `compactness_weight`, `compactness`, `proposal` (`hybrid` default, `pair_recom`, `recom`), `flips_per_step`, `flip_temperature`, `k_end`, `fair_mean_median`, `reserve_sc`, `reserve_st`, `reservation_objective`, `reservation_weight` (Milestone 5), `coarse` and `coarse_fraction` (Milestone 7), `snapshot_seconds` (default 0.5), `snapshot_steps`, `keyframe_every` (default 10), `ramp_fraction`, `relaxed_tolerance`, `repair`, `tolerance`, `seed`, `new_seats` (below) and `time_limit_seconds` (default 1800, 5 to 21600). 202 with the queued run; 422 for a bad value |
| `GET /runs?scenario_id=` | the newest runs of a scenario |
| `POST /runs/{id}/cancel` | a queued run is cancelled at once; a running one sets a Redis flag that the search reads every step. 409 once the run has ended |
| `GET /runs/{id}` | as before, plus `feasible`, `note`, `base_seats` and `new_seats`. A failed run has no `metrics` or plan (its stored frames stay under `/frames`; `/assignment` is a 409). `metrics.run` has the step, objective value, seats now and at the start, `kept_area` per district and the failing districts |
| `GET /runs/{id}/frames`, `/frames/{seq}/assignment` | the stored frames: `initial` (seq 0, the starting plan), a `keyframe` every `keyframe_every` snapshots, and the `final` plan; each lists its `step`, `seats`, `districts`, `feasible` and number of `failing` districts |
| `WS /runs/{id}/live` | the live stream below |


### Adding seats (`new_seats`)

`new_seats` (default 0) makes the plan bigger before the search starts: the total is the starting plan's seats plus
`new_seats`, for every kind of start (a real plan, a finished run, or a random plan, which is drawn with `seats` and then
grown). A real UP assembly plan with `new_seats: 100` becomes 503 seats. `runs.seats` is the total; `base_seats` and
`new_seats` are in the run and in `params`. The assignment is still one `uint16` per hex.

- **Frames.** Frame 0 is the starting plan untouched, with its own district count. The next frame is the plan with the
  seats added, before any step (the worker waits 0.8 s between them so the change is seen). Every frame's header and
  stored metrics say how many districts it has (`districts`), so a stream has two counts and a client sizes its colours
  and borders per frame. A run started from an expanded run takes that run's total as its base.
- **How seats are added** (`optimize/expand.py`). The most populous district that can be split is cut in two with
  gerrychain's `bipartition_tree` on its own subgraph, trying a pair-relative tolerance of 5%, 15%, 30%, 50% and 90% in
  turn; if no cut is found it moves to the next most populous district. Both parts are connected and non-empty. The
  part with more population keeps the parent's id, the other gets the next free id, so the original ids `0..S-1` stay
  and the new ones are `S..S+N-1`, each with its parent recorded (`parents`). It depends only on the plan, the
  population and the seed. If no district can be split the run fails with a message naming the seat that could not be
  added.
- **Limit.** The total is checked against the same seat limit as a random plan (hexes per district, and the largest hex
  against the population limit), with the same readable 422 on `new_seats`; `GET /runs/seat-cap` gives the maximum, and
  the panel's slider stops at it minus the starting seats.
- **After the split** the equal share is the population over the total, so a feasible start is usually outside the
  tolerance and the repair above fixes it. "Starts feasible" is judged on the expanded plan.
- **kept_area** of an original district is unchanged: the share of its starting hexes it still holds, against the
  untouched starting plan. A new district has no starting area (`null`); the tooltip says which district it was split
  from ("New seat 3 of 503, split from Gunnaur") and names it "New seat k", never a constituency name.
- **Seats are given as counts and shares**, because the totals differ: the starting split beside the final one, such as
  "153 of 403 (38.0%)" and "260 of 503 (51.7%)".

### Live stream

The search publishes a snapshot every `snapshot_seconds` of wall time (checked after every step) to Redis pub/sub
channel `run:{id}:live`, and keeps the latest in `run:{id}:latest` (one hour). The API relays each message to its
WebSocket clients. One frame, the same bytes in Redis and on the socket, is binary:

```
uint32 little-endian   L, the length of the JSON header, a multiple of 4
L bytes                UTF-8 JSON header, padded with spaces
2 * n bytes            district of every hex in idx order, little-endian uint16
```

The body starts at byte `4 + L`, so the client lays a `Uint16Array` straight over it. The header has `kind`
(`snapshot` or `final`), `status`, `step`, `steps`, `temperature`, `phase`, `objective`, `objective_value`, `seats`,
`best_seats`, `initial_seats`, `feasible`, `out_of_tolerance`, `repair` (the step at which the plan first came inside the
tolerance and its seats then), `stopped_by_time`, and `per_district` sums (`population`, `nda`, `india` rounded to two
decimals for display, and `winner`, `margin` and `kept_area`). The winner and margin are the server's, worked out from
the unrounded sums, so a near tie is decided here exactly as in the stored result and the counters agree with the map. A client that connects late gets
the latest snapshot at once, or, for a run that has ended, the final frame built from the database. The final frame
closes the socket. A client that reads slowly only ever gets the newest frame: older ones are dropped, never queued.
An unknown run id closes with code 4404.

A cancelled or failed run still sends its final frame (`status: cancelled` or `failed`, with `error`).

### Worker

`execute_run` branches on the objective. The search runs in the same child process pool as initial plans, so the
event loop stays free; the child writes frame 0 and the keyframes itself and publishes the snapshots, and the parent
stores the final plan and publishes the final frame. Job timeout is two hours. A run that is cancelled while still
queued never starts.

### Dependencies added

`redis` (the client the worker uses for pub/sub; arq already pulled it in at the same version range, now pinned in
`pyproject.toml`) and `websockets` (uvicorn needs a WebSocket implementation to serve `WS /runs/{id}/live`). Nothing
else; the frontend gains no package.

### Frontend

- **Optimise** panel: an objective choice (Favour NDA, Favour INDIA), collapsed *Search settings* (steps, temperature
  at the start and end, cooling, compactness weight and measure, seat sharpness, move), Run and Cancel. In *Both* one
  job runs per state. It starts from the plan drawn under *Districts*; draw one first.
- **Start.** Run starts from the start chosen under Districts, not from whichever plan was drawn last. If the drawn plan
  is that start (the same real plan, or a random plan with the same number of seats) it is used; otherwise a real plan
  is started directly (`initial_plan: baseline`) and a random one is drawn by the worker for the run. The panel says
  what it starts from, and the New seats limit follows it.
- **Result line.** When a run has ended the panel says plainly "Within tolerance (±10%)" or "N districts outside
  tolerance (±10%)" above the notes, and "Stopped at the time limit; showing the best plan found" for a run that hit it.
  A run cancelled before it had a plan says "Cancelled before a plan was made, so there is no plan to show."
  "When first within tolerance (step N)" gives the seats of the repaired plan beside the start and the end.
- **Time limit** is a setting (minutes, default 30).
- **New seats** is a slider per state (default 0, maximum from the seat limit minus the starting seats). The *Districts*
  seat slider stays locked to the real count. Seat counts are shown as "n of total (share)" with the starting split
  beside the current one, never as raw counts across different totals.
- **Live map.** Each frame is decoded in place and recolours the existing layer through the colour array and
  `updateTriggers.getFillColor`; frames are painted at most once per animation frame and a frame that arrives while
  one waits replaces it. District outlines are rebuilt on their own clock: a build takes 170 to 420 ms, so one is
  never started while another runs, and when it ends the newest plan is built (frames in between are skipped). The
  outlines can therefore trail the colours by a few frames while a run is going.
- **Counters.** Step and temperature, the target alliance's seats now with the change from the start, the best so far
  and the starting count, and how many districts are still outside the population limit.
- **Hover** adds how much of its starting area the district still holds (`kept_area`), during and after a run; a new
  seat says "New seat k of N, split from <district>" instead.
- **Reconnect.** The socket reconnects with a back-off until the final frame arrives; the run is checked over REST
  first, so a run that ended while the socket was down is not waited for.
- **Closing the tab** does not stop the run. The last run of each scenario is remembered in `localStorage`
  (`hexmander.lastRun.<scenario id>`) and shown again by id after a reload: finished, it is loaded from the database;
  still running, it is followed live again. Changing the scenario detaches the view and cancels nothing.

### Speed

`backend/bench/anneal_bench.py` times the search and splits the time up. Idle machine, `pair_recom` alone (old default,
Milestone 4), 600 steps, default settings:

| Start | Seats | Hexes | Steps per second |
| --- | --- | --- | --- |
| UP, random plan | 80 | 46,710 | 17.5 |
| UP, real assembly plan (infeasible start) | 403 | 46,710 | 105.9 |
| BR, random plan | 40 | 17,847 | 22.6 |
| BR, feasible plan from a real-assembly run | 243 | 17,847 | 83.5 |

About 85% of the time is gerrychain's `bipartition_tree` (spanning trees and the cut search), about 12% is building the
two-district region graph, and the rest (proposal choice, bookkeeping, scoring) is under 3%. A step costs about as
much as the pair it re-splits is big, so it is cheaper with more seats. This is slow: 2,000 steps take 90 to 130 s at
40 to 80 seats, and a search needs far more steps than that to get all it can. The run is a background job with a live
view for that reason. The way to speed it up is a cheaper split (one tree and a balanced-cut scan in numpy, instead of
gerrychain's retries), not a cheaper bookkeeping; Milestone 7 instead makes most of the steps cheaper by running them on a coarser grid, and
leaves a cheaper split as the next thing to try.

### What it does, measured

> **These numbers (here and in the Speed section above) were measured on the old, flat default scenario and with `pair_recom`
> alone, before the defaults were widened and the hybrid search became the default (Milestone 5). Current numbers are in
> the Milestone 5 section.**

Same starting plan for both objectives, 2,000 steps, defaults, through the API; contiguity, seats and deviation
recomputed from the raw assignment bytes by a separate script (every district one piece, counts and deviation equal to
the API's):

| State | Seats | NDA seats at the start | Favour NDA | Favour INDIA | Time |
| --- | --- | --- | --- | --- | --- |
| BR, random plan | 40 | 8 (20.0%) | 13 (32.5%) | 7 (17.5%) | 102 s and 111 s |
| UP, random plan | 80 | 23 (28.8%) | 33 (41.3%) | 20 (25.0%) | 119 s and 132 s |

Every plan ended inside the 10% tolerance. The gain is large in this scenario because the synthetic votes make most
districts close (district margins within a point or two), so a few hundred hexes moving decide a seat. In a scenario
with wide margins fewer seats are within reach.

**Real borders as the start** (through the API, 20,000 steps, seed 1, defaults, both objectives from the same start; the
final plans recomputed from the raw assignment bytes by a separate script: every district one piece, seats and
deviations equal to the API's, nothing outside 10%). The real plans are far outside any tolerance: BR assembly
constituencies start with 232 of 243 outside 10%, UP with 366 of 403 (the largest about seven times the equal share).
The repair (above) brings them inside in a couple of thousand steps; before it, BR took about 50,000 steps and UP did
not get there in 100,000 (38 districts still out).

| Start | Repaired at | NDA seats: original start | after repair | favour NDA | favour INDIA |
| --- | --- | --- | --- | --- | --- |
| BR assembly, 243 | step 1,149 (2.0 s) | 66 of 243 (27.2%) | 60 (24.7%) | 65 (26.7%) | 55 (22.6%) |
| UP assembly, 403 | step 2,018 (7.0 s) | 153 of 403 (38.0%) | 129 (32.0%) | 147 (36.5%) | 115 (28.5%) |
| UP assembly + 100 new, 503 | step 2,165 (5.4 s) | 153 of 403 (38.0%) | 164 of 503 (32.6%) | 180 (35.8%) | 152 (30.2%) |

The comparison that means something is against the repaired plan, which is the same for both objectives (the repair
looks at no votes): favour NDA ends above it and favour INDIA below it in all three. Against the original start the
gain is smaller, because moving population around to make the plan legal costs seats before the search starts: with
20,000 steps favour NDA on BR assembly ends one seat short of the 66 the real map gives. The run time was about 130 steps
per second (BR 243 and UP 403 + 100) and about 97 (UP 403) while two runs shared the machine; an infeasible start is
the slow part of a run, since each repair move changes a whole district.

The repair keeps part of each district's original area: at the moment the plan first comes inside the tolerance the
mean `kept_area` is 0.42 (BR assembly) and 0.42 (UP assembly), and some districts, on the paths along which a large
surplus is carried, keep none (minimum 0.00). The search then moves hexes about, and by the end of 20,000 steps the
mean is 0.15 to 0.25. Districts that have to be emptied, or filled from nothing, change a lot whatever the method.

**Tuning.** The defaults are `temp_start` 0.03, `temp_end` 0.002, `k` 0.005, `compactness_weight` 0.05. They were chosen
by running the default scenarios: with the larger `k` of 0.05 the smooth seat score was almost linear in the margin and
the search optimised vote share, not seats (NDA seats did not rise, and the two objectives ended with the same plan).
`k` should be smaller than the spread of district margins in your scenario.

**With new seats**, through the API, 20,000 steps, same checks (the UP 403 + 100 run is in the table above):

| Start | Seats | Repaired at | NDA at the start | after repair | favour NDA | favour INDIA |
| --- | --- | --- | --- | --- | --- | --- |
| BR Lok Sabha plan, 40 + 10 | 50 | step 74 (0.2 s) | 11 of 40 (27.5%) | 12 of 50 (24.0%) | 16 (32.0%) | 7 (14.0%) |
| UP assembly plan, 403 + 100 | 503 | step 2,165 (5.4 s) | 153 of 403 (38.0%) | 164 of 503 (32.6%) | 180 (35.8%) | 152 (30.2%) |

The Lok Sabha runs are slow (25 steps per second at 50 districts of about 350 hexes each); the assembly runs 100 to 130.

A longer run helps: BR assembly with 80,000 steps (113 steps per second, 12 minutes) ends with favour NDA at 69 of 243
(28.4%), above both the repaired plan (60) and the real map's 66, and favour INDIA at 52 (21.4%).

### Tests

`tests/test_optimize.py` (objective maths, incremental bookkeeping against a full recomputation, contiguity and
tolerance on every accepted step, determinism, infeasible starts, the ramp, hot schedules, validation, `kept_area`,
the wire format), `tests/test_expand.py` (adding seats: counts, ids, parents, contiguity, determinism, the failure
case, the ideal and `kept_area` on an expanded plan, feasibility reached and kept), `tests/test_optimize_run.py` (the
API, worker, Redis and live socket end to end on a small BR res 6 scenario: frame 0, keyframes and the final plan,
both objectives from one start, cancel before, during and while queued, failed and timed-out runs keep frame 0 and are
not shown as finished, an impossible tolerance ends `done` and infeasible, validation, new seats with their frames,
cap and restart from an expanded run, the stream, a late joiner, an unknown run, the newest-frame-only holder), and
`tests/test_repair.py` (a plan far outside the tolerance becomes feasible within a few sweeps, every district in one piece
after every move; a deficit larger than a district and its neighbour is passed down the tree; the repaired plan is the
same for both objectives; determinism; a feasible start makes no repair moves; the fall back to the ramp; the winner and
margin of a near tie from the unrounded votes), the time-limit and repair-report tests in `tests/test_optimize_run.py`
(a run at its limit ends `done`, `stopped_by_time`, with its best plan), and `tests/test_optimize_real.py` (`-m slow`:
on the real BR grids at res 6 and 7 favour NDA raises and favour INDIA lowers NDA seats from one start; a real assembly
plan with 20 added seats; and, on BR res 6, a plan split from 20 to 30 seats and repaired, where favour NDA ends above
the repaired plan and favour INDIA below it).

## Fair objective, reservation, full metrics and the hybrid search (Milestone 5)

> **Synthetic data, not real demographics or results.** Everything below is computed from synthetic votes and shares.

### Default scenario changed (2026-12-03)

`config/groups.yaml` was widened so that borders matter: clusters are 12 of 25 km (were 5 of 60), every `p_nda` is three
times as far from the statewide 0.495 (0.81, 0.51, 0.21; the statewide share is still exactly 0.495), and clumping is
1.5 times as high, at most 0.95. At seed 42 the hex NDA share runs from 35.3% to 62.3% (1st to 99th percentile) in
Bihar and 31.9% to 67.0% in UP; with the old flat defaults it was 48.2% to 51.2% and 46.8% to 52.6%, so a boundary could
hardly decide a seat. Scenarios already stored keep their old values (the hash changes, nothing is migrated): scenarios
34 (BR) and 35 (UP) are the old ones, 135 to 138 are new (BR and UP at seeds 42 and 7). **Every table in the Milestone 4
section above was measured on the old defaults.** The tables in this section say which scenario they use.

### The hybrid search: recom for the large moves, flips for the fine ones

The Milestone 4 search (`pair_recom` alone) moves whole districts. It finds the broad shape of a plan, but it splits a pair
near the pair's own mean, so it barely uses the 10% tolerance, and it cannot move a few hundred votes across a border.
Measured on the old data it ended favour NDA *below* the real map. The default `proposal` is now **`hybrid`**
(`optimize/flips.py`):

- **A step** is one `pair_recom` proposal followed by a batch of **flip tries** (default `hexes / 25`: 713 for Bihar, 1,868
  for UP; `flips_per_step` sets it). A flip moves one hex across a district boundary: a random hex, a random neighbouring
  district. The step count therefore still means "one big move"; `counts.flip_tries` and `counts.flip_accepted` count the
  flips.
- **Hard rules.** A flip is refused if the hex's district would have no other hex, if the district it leaves would no
  longer be in one piece, or if either district would leave the population tolerance. The connectivity test is local and
  conservative: the hex's neighbours that belong to its district must be connected to each other through adjacency among
  themselves (the stored adjacency, so holes, state borders and bridge edges are handled by the same test). It can refuse a
  harmless flip, never allow a harmful one. The hex joins a district it touches, so that district stays in one piece.
- **Flips wait for a feasible plan.** A start outside the tolerance is repaired first, by repair moves only (below).
- **Score and temperature.** The same score as the recom moves (smooth seats, or the efficiency gap and mean-median for
  `fair`, minus the compactness penalty), Metropolis acceptance at `flip_temperature` (default 0.2) times the step's
  temperature, only the two districts a flip touches are re-scored. The delta of every flip is tested against a full
  recomputation of the objective (`tests/test_flips.py`). Flips draw from their own random stream, so a run is a function
  of its start, parameters and seed as before.
- **Not seen by flips.** The reservation secondary objective (re-ranking the reserved list after each flip is too slow),
  so with `reservation_objective` on the search is recom alone (`flips_per_step` reports 0). `k_end` (optional) lets the seat
  sigmoid's width fall geometrically from `k` to `k_end`; the best plan is re-scored at the current `k` when it moves. It is off
  by default for the favour objectives (constant `k = 0.005` was best on the new default data; a `k` 0.01 to 0.002 schedule matched it there and
  was a few seats worse than a constant 0.002 on the old defaults: no single setting won on both, so the default is the simple one). For `fair` the API sets `k = 0.02` falling to `k_end = 0.001`
  when the request gives none (see Fair objective).
- **Getting the old behaviour.** `proposal: "pair_recom"` (the Milestone 4 search, unchanged for a feasible start) or
  `"recom"` (gerrychain's). Runs stored before this change have `proposal: "pair_recom"` in their params and are not affected.
  In the UI: Search settings, Move.
- **Cost.** Each flip try is about 10 microseconds in plain Python (no new dependency); a step costs one recom (3 to 50 ms)
  plus the batch (7 to 20 ms). Measured on the benchmark machine with ten searches sharing the CPU: BR 243 ran 28 to 69 steps/s (20,000 steps in 230 to 700 s), a flip try about 10 us (100 to 120 thousand tries/s alone). A BR 40 or UP 80 run (hexes per district are 450 to 600) is far slower per step and the default 30-minute limit can end it before the 20,000 steps (below).

**What forces where the seats go.** Equal population is a hard rule, so dense areas must get small districts and sparse ones
large, whichever party is favoured; new seats are added by splitting the most populous districts and repair looks at no votes
(both party-blind by design). The objective acts once the plan is feasible: flips and recom then trade a few hundred
votes across borders, and the tolerance (10%) is what lets it do that.

### Benchmarks (hybrid search, 20,000 steps, 10% tolerance, compactness weight 0.05)

Scenarios: new default groups (`config/groups.yaml` widened by the coordinator) BR/UP seed 42 (scenarios 135, 137) and seed 7
(136, 138); the last two rows are the **old defaults** (scenarios 34, 35, kept for comparison). Columns give NDA seats (share of seats) at the
real/initial plan, after the repair, and at the end of the run. Every favour NDA run ends above the original plan and every favour INDIA
run below it. These were run directly on the `Annealer` (ten at a time, so the seconds are inflated); the "repaired" column of the +100
rows lists several numbers because some of those jobs ran before the repair was made objective-independent (see item a); with the final code both objectives are repaired to the same plan.
| Scenario | Start | Seats | NDA at start | repaired | favour NDA (seed 1, 2) | favour INDIA (seed 1, 2) | fair (seed 1) | secs (nda / india) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BR seed 42 | BR assembly 243 | 243 | 103 (42.4%) | 109 (44.9%) / 110 (45.3%) | 129 (53.1%), 124 (51.0%) | 91 (37.4%), 94 (38.7%) | 112 (46.1%) | 429 / 413 |
| BR seed 42 | BR Lok Sabha 40 | 40 | 17 (42.5%) | 18 (45.0%) / 19 (47.5%) | 25 (62.5%), 25 (62.5%) | 13 (32.5%), 13 (32.5%) | 19 (47.5%) | 2069 / 1929 |
| BR seed 42 | BR Lok Sabha 40 + 10 | 50 | 17 (42.5%) | 24 (48.0%) / 25 (50.0%) | 31 (62.0%), 31 (62.0%) | 15 (30.0%), 16 (32.0%) | 24 (48.0%) | 1787 / 1635 |
| BR seed 42 | BR random 40 | 40 | 20 (50.0%) | 20 (50.0%) | 24 (60.0%), 25 (62.5%) | 12 (30.0%), 12 (30.0%) | 20 (50.0%) | 2189 / 1939 |
| BR seed 7 | BR assembly 243 | 243 | 93 (38.3%) | 95 (39.1%) / 99 (40.7%) | 136 (56.0%), 135 (55.6%) | 69 (28.4%), 67 (27.6%) | 107 (44.0%) | 444 / 355 |
| BR seed 7 | BR Lok Sabha 40 | 40 | 15 (37.5%) | 16 (40.0%) / 17 (42.5%) | 30 (75.0%), 29 (72.5%) | 8 (20.0%), 8 (20.0%) | 19 (47.5%) | 2163 / 2109 |
| BR seed 7 | BR Lok Sabha 40 + 10 | 50 | 15 (37.5%) | 18 (36.0%) / 21 (42.0%) | 35 (70.0%), 36 (72.0%) | 9 (18.0%), 9 (18.0%) | 23 (46.0%) | 1977 / 1705 |
| BR seed 7 | BR random 40 | 40 | 15 (37.5%) | 15 (37.5%) | 29 (72.5%), 29 (72.5%) | 7 (17.5%), 7 (17.5%) | 19 (47.5%) | 2295 / 2178 |
| UP seed 42 | UP assembly 403 | 403 | 212 (52.6%) | 194 (48.1%) / 199 (49.4%) | 258 (64.0%), 258 (64.0%) | 139 (34.5%), 137 (34.0%) | 197 (48.9%) | 766 / 671 |
| UP seed 42 | UP assembly 403 + 100 | 503 | 212 (52.6%) | 235 (46.7%) / 244 (48.5%) / 245 (48.7%) / 247 (49.1%) | 303 (60.2%), 315 (62.6%) | 180 (35.8%), 176 (35.0%) | 244 (48.5%) | 588 / 519 |
| UP seed 42 | UP random 80 | 80 | 39 (48.8%) | 39 (48.8%) | 55 (68.8%), 56 (70.0%) | 20 (25.0%), 19 (23.8%) | 39 (48.8%) | 3174 / 3087 |
| UP seed 7 | UP assembly 403 | 403 | 235 (58.3%) | 241 (59.8%) / 243 (60.3%) | 282 (70.0%), 287 (71.2%) | 184 (45.7%), 178 (44.2%) | 224 (55.6%) | 572 / 519 |
| UP seed 7 | UP assembly 403 + 100 | 503 | 235 (58.3%) | 297 (59.0%) / 300 (59.6%) / 317 (63.0%) | 348 (69.2%), 356 (70.8%) | 233 (46.3%), 227 (45.1%) | 284 (56.5%) | 505 / 423 |
| UP seed 7 | UP random 80 | 80 | 45 (56.2%) | 45 (56.2%) | 60 (75.0%), 61 (76.2%) | 25 (31.2%), 25 (31.2%) | 41 (51.2%) | 2856 / 3296 |
| BR seed 42, old defaults | BR assembly 243 | 243 | 66 (27.2%) | 59 (24.3%) / 60 (24.7%) | 67 (27.6%), 67 (27.6%) | 50 (20.6%), 48 (19.8%) | - | 704 / 690 |
| UP seed 42, old defaults | UP assembly 403 | 403 | 153 (38.0%) | 129 (32.0%) / 131 (32.5%) | 166 (41.2%), 163 (40.4%) | 98 (24.3%), 98 (24.3%) | - | 1374 / 1018 |

The `fair` column of this table was measured with the first Fair implementation (hard efficiency gap, constant `k`). The efficiency gap of
the final plan was 0.000 for most, but on UP seed 7 + 403 it was +0.022 and on the +100 it was +0.033 (the hard gap jumps by a
district's share when a seat flips, so the flips could not climb it). The Fair objective now smooths the winner with `k` in the gap
(`metrics.soft_wasted_gap`) and the API starts at `k = 0.02` and ends at 0.001. Re-measured with that (seed 1, 20,000 steps): BR 243 seed 7: |EG| 0.002 (116 seats), UP 403 seed 42: 0.0008 (198), UP 403 seed 7: 0.0002 (215 of 403, from 0.022).
In all of the measured fair runs the final |EG| was at most 0.003 (the start's is 0.03 for BR 243 and 0.012 for UP 403) while favour NDA and INDIA from the same
start end at +0.017/-0.100 (BR) and +0.122/-0.125 (UP). The other fair table rows were not re-run.

**Through the API and the worker** (seed 1, independently recomputed from the stored assignment and the voters in the database: every
district connected, every deviation within 10%, seats, efficiency gap and mean-median equal to the stored ones; all True):

| Run | start NDA | repaired | end | EG end | cut edges start, repaired, end | mean PP start to end | seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BR 243 fair | 103 (EG -0.032) | 110 @ step 1,149 | 112 | -0.000 | 9,708, 9,326, 6,499 | 0.315 to 0.532 | 241 |
| BR 243 favour NDA | 103 | 110 | 129 | +0.017 | 9,708, 9,326, 6,691 | 0.315 to 0.518 | 232 |
| BR 243 favour INDIA | 103 | 110 | 91 | -0.100 | 9,708, 9,326, 6,675 | | 223 |
| UP 403 fair | 212 (EG -0.012) | 194 @ 2,018 | 197 | 0.000 | 20,121, 20,675, 14,423 | 0.313 to 0.508 | 367 |
| UP 403 favour NDA | 212 | 194 | 258 | +0.122 | 20,121, 20,675, 16,306 | 0.313 to 0.443 | 422 |
| UP 403 favour INDIA | 212 | 194 | 139 | -0.125 | 20,121, 20,675, 15,842 | 0.313 to 0.450 | 373 |
| BR PC 40 favour NDA | 17 | 18 @ 86 | 25 | +0.113 | 3,993, 4,022, 2,924 | 0.235 to 0.362 | 1,932 (stopped by the 30-minute limit at step 19,699) |
| BR PC 40 favour INDIA | 17 | 18 | 13 | -0.154 | 3,993, 4,022, 2,737 | 0.235 to 0.384 | 1,570 |
| BR PC 40 fair | 17 | 18 | 19 | 0.000 | 3,993, 4,022, 2,734 | 0.235 to 0.391 | 947 |
| BR random 40 favour NDA | 20 | 20 | 24 | +0.099 | 4,111, 4,111, 2,923 | 0.210 to 0.364 | 1,970 (stopped by the limit at step 19,580) |
| BR random 40 fair | 20 | 20 | 20 | 0.000 | 4,111, 4,111, 2,653 | 0.210 to 0.390 | 1,395 |
| UP 403 + 100 favour NDA | 212 | 247 | 303 of 503 (60.2%) | +0.084 | 21,978, 22,489, 17,199 | 0.327 to 0.473 | 292 |
| UP 403 + 100 favour INDIA | 212 | 235 | 180 of 503 (35.8%) | -0.108 | 21,978, 22,233, 17,479 | 0.327 to 0.465 | 317 |
| UP 403 + 100 fair | 212 | 246 | 246 of 503 | 0.000 | 21,978, 21,723, 15,854 | 0.327 to 0.528 | 1,985 |

(The +100 rows ran before the repair fix; their repaired seats differ by objective for that reason. The BR 40 + 10 favour NDA API run was
still running when this was written and is not in the table; the direct runs of the same case gave 31 of 50 for NDA.) The 30-minute default
limit therefore ends the BR 40 random/Lok Sabha runs a few hundred steps short of 20,000 on a shared CPU (2 to 4 concurrent jobs). UP random 80 was not
run through the API: directly, with ten jobs sharing the CPU, it needed 2,200 to 3,500 s for 20,000 steps. Milestone 7 measured it alone: 20,000 steps take about 21 minutes (benchmark table below).

**Cut edges and mean Polsby-Popper** (item 3): the final plan has fewer cut edges than the start in every one of the 78 direct runs
(ratio end/start 0.67 to 0.95, mean 0.78 for the favour runs, 0.65 to 0.83 for fair) and the mean Polsby-Popper rises (BR 243 0.315 to about 0.52, UP 403 0.313 to about 0.44). The repair
alone changes the cut edges slightly (BR 243 9,708 to 9,326; UP 403 20,121 to 20,675). Each run stores start, repaired and final in `counts.repair` and the header.

**Upper reference** (flip-test style: a long single-hex flip chain at 0.005 compactness from the repaired plan, 600 s for BR, 900 s for UP):
BR 243 new data (scenario 135): NDA 110 to 128 and INDIA 133 to 149 INDIA seats (so NDA 94 of 243 for INDIA); UP 403 (137): NDA 197 to 249, INDIA seats 206 to 266
(NDA 137); old data BR (34): 60 to 77; old UP (35): 129 to 172. The hybrid at 20,000 steps reached 129 (BR new, above the reference), 258 (UP new, above), 67 to 74 (BR old, below
the 77 and the coordinator's 74 from the old flip test), 166 (UP old, below the 172). INDIA: BR 91 NDA seats = 152 INDIA seats (reference 149), UP 139 = 264 (reference 266). So the hybrid is at or above
the flip chain on the new defaults and a few seats below it on the old defaults.

**Tolerance** (seed 1, favour NDA / favour INDIA NDA seats): BR 243 at 10%: 129 / 91; at 5%: 126 / 95. UP 403 at 10%: 258 / 139; at 5%: 242 / 142 (212 at start).
Most of the gain does not depend on the tolerance; 10% adds a few seats (UP NDA: +46 seats over the start at 10%, +30 at 5%).

**Tuning checked on both data sets.** `flip_temperature` 0.2 (0.1 and 1.0 gave plans that were no better or ragged), `k` 0.005, compactness weight 0.05, flips per step = hexes/25
were chosen from BR 243, UP 403 and random starts on seeds 1 and 2; the old-defaults data keeps a gain of 1 to 8 seats (BR 67 to 74 against 66, UP 163 to 176 against 153) where the new data gives 20 to 50.
Not every constant was best on both (`k` 0.002 was better on the old data, 0.005 on the new); I kept one default.


### Fair objective

`objective: "fair"` minimises `|efficiency gap|` (plus `|mean-median|` with `fair_mean_median: true`) of the plan, with the
compactness penalty as for the other objectives. It has no target alliance and so no seat target; the live header's "best"
for it is `best_objective_value` (higher is fairer; 0 would be a perfect and perfectly compact plan relative to the start).
Score `= - seats * (|EG| + |MM|) - compactness penalty`, in seats like the others, so the temperature means the same for
every objective. The reported efficiency gap uses the hard winners; the score uses a smoothed one (`metrics.soft_wasted_gap`: each district's
winner is a sigmoid of its margin over `k`, as for the smooth seats), because the hard gap jumps by a district's share of the votes when a seat
changes hands and the flips could not climb it. The API gives a fair run `k = 0.02` falling to `k_end = 0.001` when it sets neither; the best plan
is re-scored at the current `k`, and every number shown is the hard one. It works from random and real starts, with new seats, repair, the time
limit, cancel and live frames, under the same contiguity and tolerance rules (`runs.objective` allows it since migration
`007_fair.sql`, which is additive).

### Metrics: definitions and signs (one place: `districting/metrics.py`)

Every signed number is **positive when it favours NDA**. `margin = (NDA - INDIA) / (NDA + INDIA)` of a district.
`efficiency_gap = (wasted INDIA - wasted NDA) / all votes` (a winner wastes votes above half, a loser all of its votes; a tie
wastes half on each side so contributes 0). `mean_median = median(district NDA share) - mean(district NDA share)`, unweighted,
a district without votes counts 0.5, an even count takes the mean of the middle two. Population deviation is `population /
ideal - 1` and says nothing about either alliance. Competitive seats are those with `|margin| < 0.05`. Seats are per
alliance with ties separate. Compactness is the selected measure (`cut_edges` or mean Polsby-Popper), and both are reported.

**Seats-votes curve.** A uniform swing from -15 to +15 points in steps of one (31 points) is added to every district's NDA
share; NDA wins a district if N - I + 2 s (N + I) > 0 (exactly at one half is a tie), and the statewide NDA share is the vote
weighted mean of the shifted shares, each limited to [0, 1]. At swing 0 the seat count is the plan's own, exactly. It is one
matrix operation over districts and swings (0.2 ms for 403 districts).

**Where each metric lives.** *Live header* (small, every snapshot): seats, vote share, efficiency gap, mean-median,
competitive seats, deviation max and min, compactness (selected measure, cut edges and PP), the reserved counts; about 4.5 KB
of a 25.7 KB header for UP 403 (a frame is 119 KB with the assignment). *Stored with every frame and the final record, and
sent in the final frame:* all of those plus the full reserved-seat list (district, kind, share) and the seats-votes curve.
Cost per snapshot on UP 403: the electoral metrics 0.2 ms, reservation 0.3 ms, about 0.1% of the time at one snapshot every
0.5 s.

### Reservation (simulated)

`reserve_sc` and `reserve_st` (fractions of the seats, default 0, together at most 1) are set per run, for initial plans,
real plans and optimisations. After any plan is drawn (initial, real, every live frame, final) the districts with the highest
SC share are reserved for SC, then, among the rest, the highest ST share for ST. The number is `floor(fraction * seats + 0.5)`
(half up; a product that is exactly a half in decimal rounds up, e.g. 0.35 of 10 is 4), and ST is cut to the seats left after SC;
ST may be 0. Shares are rounded to 12 decimals, ties go to the lower district number; a district with none of the group is never
reserved for it (the shortfall is reported). SC and ST are identified by group **name** in the scenario, taken from
`config/groups.yaml` (General, OBC, EBC, SC, ST, Muslim, Other; every scenario has SC and ST; a group set without ST would
reserve none for it). Reservation never changes who votes or how. It is **not** the legal reservation: real plans are labelled
"simulated from synthetic shares", and the source's own `reserved` tag for a real constituency is shown separately, as filed.
Optional secondary objective (`reservation_objective`, off): the score gains `reservation_weight * (R - R0)`, with `R` the SC
share of the SC districts plus the ST share of the ST districts and `R0` its value at the start.
On the map the reserved districts are outlined with dashes (SC) or dots (ST) over a white casing, so they read on any colour,
and the legend, the hover, the metrics list and a layer toggle "Reserved seats" show them.

### Smaller items

- **Repair is party-blind (item a).** The README and `optimize/repair.py` said the repaired plan is the same whichever party is
  favoured; it was not exactly (UP 403 + 100 new seats: favour NDA feasible at step 2,165 with 164 NDA seats, favour INDIA at
  2,168 with 165) because the search ran objective-dependent moves in the repair's cooldown steps. Now those steps are idle
  (`counts.repair_idle`), flips wait for feasibility, and the claim is true as long as the repair finishes by itself. UP 403 + 100 (scenarios 35 and 137), favour NDA and favour INDIA: both become feasible at step 4,681 (repair 4,546 moves, giving up at 4,598, ramp done at 4,681, 19 s) with the same plan (scenario 35: 163 NDA seats, scenario 137: 244); before the fix they were feasible at steps 2,165 and 2,168 with 164 and 165 NDA seats on scenario 35.
  When the repair gives up (no lower total excess in five sweeps) the ramp finishes the job. It used to do that with objective-dependent moves
  (BR 243 on scenario 136: give up at step 3,143 with 5 districts out, plans at feasibility differing by objective); now the seat score
  is switched off until the plan is feasible after a give-up (`gave_up_repair`), so the plan at feasibility is the same for every objective
  (`tests/test_repair.py`). It costs the longer path above (4,681 steps instead of about 2,170 on UP 403 + 100). The claim is true for a
  fixed seed and start; it is party-blind, not optimal, and the plan at feasibility is not the one a favour run would have chosen.
- **Basemap fallback (item b).** `frontend/src/map/MapView.tsx` used one `setTimeout`; a timer set at page load fires as soon as
  a blocked main thread frees up, before the queued `load` event can clear it, so a GPU-process stall of 15 to 40 s would trip
  it. It now uses `map/loadWatch.ts`: a 250 ms ticker that counts only ticks that arrived on time and while the document was
  visible (a late tick, a hidden tab, or a clock going backwards counts nothing), and falls back after the limit of counted
  time. Checked with a node script on a simulated blocked thread (`AwakeClock`); not checked in a browser.
- **StrictMode (item c).** Dev mounts the effect twice: map, `MapboxOverlay` (added as a control), `ResizeObserver`, four
  listeners and the load watch are created twice. The cleanup stops the watch, disconnects the observer, removes the listeners
  and calls `map.remove()`, which calls `onRemove` of every control (the overlay finalises its Deck instance and removes its
  canvas container), releases the WebGL context (`WEBGL_lose_context`) and removes its DOM. From reading maplibre 5.24.1 and
  deck.gl 9.4.2 the double creation is fully cleaned up; the first map's pending style request is aborted by `setStyle(null)`.
  Not observed in a browser (no browser here).

### Frontend

Fair among the objectives (no target alliance; the counter reads "NDA x, INDIA y" and the run block shows the efficiency gap,
now, at the start, when first within tolerance and best); the reservation sliders and secondary-objective option; a "Reserved
seats" layer toggle; the metrics panel with the big "NDA X - Y INDIA" counter, vote share, efficiency gap, mean-median,
competitive seats, deviation, compactness, the reserved list and a hand-drawn SVG seats-vs-votes chart (NDA share of seats
against NDA share of votes, the current point ringed, the proportional diagonal dashed, labelled axes, arrow keys and hover read
the values, a table of values in a details block; no chart library). `tsc --noEmit` is clean. The project has no frontend test
runner, so `lib/seatsVotes.ts`, `lib/reserved.ts`, `lib/borders.ts` and `map/loadWatch.ts` were checked with a node script
(`check.mjs` in the scratch directory, not part of the repository). Nothing was looked at in a browser: map rendering of the
dashes, the chart's interaction and the fallback timer are untested by eye.

### Tests (Milestone 5)

`tests/test_fair.py` (hand-computed first past the post, efficiency gap, mean-median and curve, curve at swing 0 equals the
seats, vectorised timing, fair on a small grid and the mean-median flag, incremental fair bookkeeping, contiguity and tolerance
per step, determinism, reservation ranking, SC before ST, rounding, ties, zero, determinism, votes unchanged, the secondary
objective), `tests/test_fair_run.py` (API, worker, live header, stored frames, independent recomputation, real plan reservation,
validation, determinism, the hybrid default), `tests/test_flips.py` (every single flip keeps every district in one piece and
inside the tolerance on a grid with a hole and state-border cells, a corridor, the delta of each flip against a full
recomputation for every objective and both compactness kinds, nearly-zero temperature never loses score, hybrid steps against a
fresh recomputation, determinism, flips wait for feasibility, `pair_recom` alone selectable and doing no flips, parameter
validation, `k_end`, and on BR res 6 the hybrid beats recom alone for both parties over the same steps). Run tests with
`docker compose exec api python -m pytest` (`pythonpath` is set in `pyproject.toml`; a bare `pytest` works too).

## Compare, replay and video (Milestone 6)

> **Synthetic data — not real demographics or results.** The seat counts below come from synthetic votes. Showing what an
> optimiser can do with the same start is a simulation, not advice for drawing real boundaries.

### What it does

- **Compare view.** One start plan optimised three ways at once, shown as three maps side by side: *Favour NDA*, *Fair*, *Favour INDIA*.
  Each has its seat count large above it ("NDA 125 – 118 INDIA"), how far that is from the real map, the efficiency gap and the number
  of competitive seats. The real map's own count sits in the top bar. The three runs share the start plan, scenario, seats, new seats,
  tolerance, seed and step count; only the objective differs. Progress is live on all three while they run, and the final plans stay
  when they end.
- **Replay.** A slider and Play / Pause move through the stored frames. Frame 0 is the real (start) map. The seat count and the metrics
  follow the frame on show. In the Compare view one slider drives all three maps by fraction of progress (a frame is `step / steps` of
  the way through, the final plan is always 1), so the three maps are always at the same point of their runs. On the Map view, a
  finished run gets a *Replay* section in the left panel that puts its frames on the map.
- **Video.** *Save as video (WebM)* plays the compare from frame 0 and records it with the browser's own `MediaRecorder` (no library),
  writing a 1600 by 900 WebM file. GIF is not offered.
- **Address.** The view is a hash route: `#/compare/12` is compare 12, `#/compare` lists the newest compares, and the Map | Compare switch
  at the top of the left panel (and of the Compare view) moves between them. A reload shows the same compare again, running or finished.

### Using it

1. On the Map view pick **one** state under *Show*, a start under *Districts* (random, real assembly or real Lok Sabha) and the settings
   under *Optimise* (steps, seed, tolerance, new seats, search settings). The objective choice is ignored: all three are run.
2. Press **Compare three ways**. The three runs are created and queued, and the view switches to `#/compare/<id>`.
3. Watch them run; **Cancel all three** stops them and keeps the best plan each has. When all three have ended the slider opens, and the
   frames are fetched in the background (the bar reads "Loading frames n of m" until they are in).
4. Scrub, play, or save the video. The tab has to stay visible while a video is recorded (a hidden tab does not draw).

### API

| Route | Notes |
| --- | --- |
| `POST /compare` | The body is `POST /runs` without `objective`: `scenario_id`, `initial_plan` (`random`, `baseline` or `run`), `seats`, `tolerance` and `seed` for a random start, `steps`, `new_seats`, the search settings. Validated like `POST /runs` (422 with the same messages, 404 for an unknown scenario, plan or run, 409 for a start run with no plan yet); nothing is created when any part is invalid. Creates the three runs (favour NDA, fair, favour INDIA) and one `compares` row, enqueues three `execute_run` jobs, and answers 202 with the compare id and `runs: {favour_nda, fair, favour_india}` (each with its run id). 503 if the queue is down (the runs are then marked failed). `fair_mean_median` is rejected (it only applies to a fair run) |
| `GET /compare/{id}` | `status` (one status for the three: `done` only when all are; `failed` beats `cancelled`), the shared settings, `start` (the real map's seat counts), and for each run its id, status, step and steps, timings, `feasible`, `note`, and the headline metrics of its latest stored plan (seats, vote share, efficiency gap, mean-median, competitive seats, compactness). `GET /runs/{id}` has a run in full. 404 for an unknown id |
| `GET /compare?scenario_id=&limit=` | the newest compares, with each run's id, status and progress |
| `POST /compare/{id}/cancel` | cancels the runs that have not ended (409 if all have) |
| `GET /runs/{id}/frames/{seq}/live` | a stored frame in the wire format of `WS /runs/{id}/live` (JSON header with seats, metrics and per-district votes, winners and margins, then the uint16 assignment), so a replay decodes it with the live-stream decoder. Immutable, cacheable |

The live stream, `GET /runs/{id}/frames` and the rest are the run's own routes; a compare is only the row that names the three runs
(`compares`: `nda_run_id`, `fair_run_id`, `india_run_id`, `params`; migration `008_compare.sql` adds one table and touches nothing else).

**One start, three runs.** A stored real plan or a finished run is the same plan for all three. A random start is drawn by each run from the
same seed, seats and tolerance, which gives the same plan every time (the tests compare the three frame 0 assignments byte for byte); it is
drawn three times, in parallel.

### Worker concurrency

The worker ran two jobs at a time (`max_jobs = 2`, two child processes), so a compare would have run two of its three runs and queued the
third behind them. It now runs **four** (`worker/settings.py`, `POOL_SIZE`, `max_jobs` equal to it, read from `HEXMANDER_WORKER_JOBS` in the worker's environment, which `docker-compose.yml` does not set, so 4, and
refused below 3). One slot per job and one child process per slot, so a job never waits for a process while holding a slot. Three are for a
compare; the fourth keeps a single run or a plan being drawn from waiting behind it. Memory: three BR 243 runs together held 735 MiB in the worker
and 395% CPU (of 16 cores). A UP run holds more; four UP runs at once were not measured.

### Frontend

- **One WebGL context for three maps.** The Compare view is one deck.gl `Deck` with three `MapView` views side by side (one per slot of the
  layout, fitted to the state), not three map instances, so the page holds one GL context. The three `H3HexagonLayer`s share the same hex id
  array, and each recolours through a typed colour array like the main map. There is **no basemap** (so no tile requests and no fallback timer), the
  cameras are fixed (no pan or zoom, so the layout is the same at every load), and nothing is pickable. The hex ids load once per state and are shared
  with the Map view's cache.
- **Frames.** A running compare opens one WebSocket per run (the same stream as a single run) and applies at most one frame per animation frame per run.
  Colours are painted from the frame header's winner and margin per district. District outlines are rebuilt on their own clock (at most every 1.5 s while
  a run is live, and the newest frame only, so they can trail the colours by a frame or two) and kept per frame, so scrubbing back to a frame is instant.
  Stored frames are cached by run and frame number (at most 420) and a replay holds at most 120 frames per run, spread evenly.
- **Video.** Every animation frame the header text and counters are drawn onto a 1600 by 900 2D canvas and the three maps are copied onto it from the GL
  canvas; its `captureStream` is what `MediaRecorder` records (VP9 where the browser has it, else VP8). The replay takes 16 s from start to end, and the last
  frame is held 1.2 s.
- The Map view is mounted when first shown and then kept, hidden, so its state is still there when you come back; a compare opened from its address
  never builds it.
- Not in the Compare view: the reserved-seat outlines, hover details and the layer choices of the Map view.

### Limits

- A compare is one state at a time; with *Both* selected the button explains that.
- A compare takes the objective-independent settings only. `fair_mean_median` is not sent.
- Nothing but the Map view's own *Replay* section replays a single run; a compare's replay needs all three runs ended.
- The video is recorded in real time, so it takes as long as the replay (16 s) plus the hold; it needs a browser with `MediaRecorder` and `canvas.captureStream`
  (checked in Chrome; the button is disabled with a reason elsewhere).
- The replay is only as fine as the stored keyframes: one every 10 snapshots (about every 5 s of a run), at most 120 played per run.

### Tests (Milestone 6)

`tests/test_compare.py` (32 tests, no worker needed: the job queue is replaced by a recorder): three runs with the three objectives, the shared
start, scenario, seats, tolerance, seed, step count and search settings, three jobs enqueued together with their ids, a worker with at least three slots
and as many child processes, a real plan start shared by all three, a table of 15 invalid requests that each create nothing, unknown scenario / run / plan,
a scenario mismatch, a start run with no plan, a down queue, unknown and malformed ids, three runs executed concurrently on one event loop and thread pool with
identical frame 0 and independent results, a random start drawn three times from one seed with identical plans, new seats, progress and the overall status, cancel,
the list, and a stored frame served in the live format (header against the frame list, assignment byte for byte, winners against the seat counts, 404s). The frontend
has no test runner; `lib/replay.ts` (frame sampling and picking by fraction) was checked with a node script, `tsc --noEmit` is clean, and the views were
looked at in a headless Chrome with software WebGL at 1600 by 900 (not a GPU, not your Chrome): the running and finished compare for Bihar and Uttar Pradesh, scrubbing, the
flow from the Map view's button to a new compare, the Map view's replay, and a recorded WebM decoded again (1600 by 900, frames from the real map to the final plans).

### One real compare, measured

BR assembly constituencies (243 seats), scenario 135, seed 1, 8,000 steps, 10% tolerance, defaults otherwise (compare 15, runs 729 to 731). All three started within
0.02 s of each other and ran side by side:

| Run | NDA seats (start 103 of 243) | Efficiency gap | Competitive seats | Seconds |
| --- | --- | --- | --- | --- |
| Favour NDA | 125 | +0.007 | 58 | 113 |
| Fair | 117 | -0.000 | 52 | 111 |
| Favour INDIA | 95 | -0.085 | 58 | 110 |

## Speed, random plans and coarse-to-fine (Milestone 7)

> **Synthetic data, not real demographics or results.** Every seat count here comes from synthetic votes.

Machine for every number in this section: Intel Core i7-11800H @ 2.30 GHz, 8 cores / 16 threads (`nproc` 16), Linux, Python 3.12,
everything inside Docker. The machine is not otherwise idle: the 1-minute load average was about 2.4 before each benchmark started (other
processes of the user, none of them ours), so rates are those of a normal desktop, not a clean-room machine. Runs of the optimiser share
the CPU with whatever else runs.

### Benchmark: steps per second at H3 res 7

`backend/bench/search_bench.py` (seeded, prints a markdown table). It refuses to start while any run is queued or running, draws the random start with
`seed.initial_plan` (seed 1, scenario 137, 10% tolerance), then times `Annealer.step()` for 600 steps with the default settings (favour NDA,
compactness 0.05, schedule over those 600 steps). Each row was measured alone, one after the other, with nothing else of ours running (no pytest,
no run, no other benchmark):

```sh
docker compose exec api python bench/search_bench.py --cases up80,up400
```

| Case (UP res 7, 46,710 hexes) | Move | Steps/s | Flip tries/s | s per 1,000 steps | A default 20,000-step run |
| --- | --- | --- | --- | --- | --- |
| 80 seats (584 hexes per district) | hybrid (default) | 15.86 | 29,635 | 63 s | 21 min (1,261 s) |
| 80 seats | pair_recom alone | 22.20 | none | 45 s | 15 min (901 s) |
| 400 seats (117 hexes per district) | hybrid (default) | 52.00 | 97,133 | 19 s | 6.4 min (385 s) |
| 400 seats | pair_recom alone | 109.69 | none | 9 s | 3.0 min (182 s) |

(Flip tries per second are over the whole step, recom included: a hybrid step at 80 seats is about 45 ms of ReCom and 18 ms of 1,868 flip
tries; at 400 seats about 9 ms and 10 ms.) At 80 seats the default 30-minute limit is therefore enough for 20,000 steps alone on this machine, but
not with other jobs running: through the API the same UP 80 run took 1,850 s with four jobs side by side (below), and a run that is stopped
by the limit returns its best plan so far.

### Random plan draw time

The random start is now drawn by recursive bisection of random spanning trees (`districting/bisect.py`): a region that must hold `k`
districts is cut once into parts for `k // 2` and `k - k // 2`, and each part is cut again, so every level touches every hex once and the
cost is hexes times log2(seats) instead of hexes times seats. gerrychain's `recursive_tree_part` stays as the fallback. Same settings as the
Milestone 3 table (10% tolerance, res 7, seed 1, `initial_plan` alone, nothing else of ours running, load average about 2.2 from other
processes); every plan passes `check_plan` (one piece per district, inside the tolerance):

| State | Seats | Milestone 3 (`recursive_tree_part`) | Now (bisection) | Population deviation now |
| --- | --- | --- | --- | --- |
| UP | 80 | 77.7 s | 1.8 s | -9.48% to +9.61% |
| UP | 403 | 450.9 s | 2.2 s | -9.58% to +9.55% |
| BR | 40 | 12.4 s | 0.7 s | -9.44% to +9.18% |
| BR | 243 | 88.9 s | 0.9 s | -9.66% to +9.71% |

All four came out at the first attempt with bisection, without the fallback.

### Coarse-to-fine (option, off by default)

`coarse: true` on `POST /runs` (the "Resolution" choice in the Search settings) spends `coarse_fraction` of the steps (default 0.5) on the
grid one H3 resolution coarser, derived from the fine grid with `h3.cell_to_parent` (`optimize/coarse.py`: one coarse node per parent, sums of
population and votes, adjacency from the fine adjacency). The best coarse plan is projected onto the fine grid (`plan[parent]`, then any
district in more than one piece is reconnected), the repair runs if the projection left the tolerance, and the rest of the steps are the hybrid
search at full resolution with the temperature carried on from where the coarse stage stopped. A fine start goes down to the coarse grid by
majority population vote. Frames of the coarse stage are shown projected, so the replay is one continuous run.

**Measured** (scenarios 137 and 135, random start seed 1, 10% tolerance, 20,000 steps unless noted, runs 879 to 903). These ran four at a
time on the worker, so the wall times are comparable with each other but are not the solo rates above. Every final plan was recomputed from
its stored assignment (one piece per district, inside 10%, seat count as stored).

| Case | Plain 20,000 | Coarse 0.5 | Coarse 0.8 | Plain 11,000 (≈ coarse 0.5 time) | Plain 6,000 (≈ coarse 0.8 time) |
| --- | --- | --- | --- | --- | --- |
| UP 80, favour NDA (start 35) | 57 NDA, 1,856 s | **58**, 1,061 s | 57, 831 s | 54, 929 s | 54, 921 s |
| UP 80, favour INDIA (start 35) | 20 NDA, 1,849 s | **19**, 968 s | 20, 831 s | 21, 1,034 s | 23, 866 s |
| BR 40, favour NDA (start 17) | 25 NDA, 1,216 s | 25, 655 s | **26**, 740 s | 25, 993 s | 23, 523 s |
| BR 40, favour INDIA (start 17) | 13 NDA, 1,113 s | **11**, 932 s | 12, 560 s | 12, 1,026 s | 13, 463 s |
| UP 403, favour NDA (start 212) | **258** NDA, 464 s | 239, 377 s | 234, 190 s | 246, 386 s | 236, 130 s |

- **Large districts (Lok Sabha size): it helps.** At 80 and 40 seats coarse-to-fine reaches the plain 20,000-step result, or one or two seats
  better, in roughly half the time, and beats a plain run given the same time by 1 to 4 seats.
- **Small districts (assembly size): it costs seats.** At 403 seats the coarse grid has 17 cells per district. The coarse plan does not fit the
  tolerance once projected, so the fine stage spends its steps repairing it (11,000 to 17,000 repair moves) and ends 19 to 24 seats below the
  plain search. The worker therefore refuses the coarse stage when the coarse grid has fewer than 30 cells per district
  (`MIN_COARSE_PER_DISTRICT` in `worker/optimize.py`). Such a run is searched at full resolution, and its note and `metrics.run.coarse` say
  why. In practice it is used for UP 80, BR 40 and UP 80 + 100 new seats, and not for UP 403 or BR 243.
- One seed per case, so a difference of one seat is within noise.

### Tests (Milestone 7)

- `test_bisect.py` (10 tests, parametrised over seats 2 to 90 and two tolerances): every district one piece and inside the tolerance,
  determinism per seed, numbering, tight tolerances, an impossible hex fails quickly with a message, the deadline, the fallback to
  `recursive_tree_part`, and the real UP and Bihar res 7 grids at 40, 80, 243 and 403 seats inside a time limit.
- `test_coarse.py` (17 tests): the derived coarse grid (sums, adjacency, every fine hex has a parent), projection up and down keeps every
  district in one piece and inside the tolerance, the real Bihar PC and AC plans survive down and up, and whole runs through the worker
  (connected, inside the tolerance, seats recomputed from the stored plan, deterministic, repair from a start outside the tolerance,
  fallback with a note, validation, and runs without the option are unchanged).

## Sources and licences

| Data | Source | Licence |
| --- | --- | --- |
| State outlines (ADM1) | [geoBoundaries](https://www.geoboundaries.org/) gbOpen snapshot `1c423398…b6bc`, `IND/ADM1`, itself from DataMeet (2011) | CC BY 2.5 IN |
| Assembly constituencies (AC), 2008 delimitation | [DataMeet maps](https://github.com/datameet/maps) `assembly-constituencies/India_AC.*` at commit `b3fbbde5…a1f`; the Lok Sabha seats are derived from `PC_NO` | CC BY 2.5 India |
| Basemap tiles | [OpenFreeMap](https://openfreemap.org/) Positron, fallback [CARTO](https://carto.com/attributions) Positron; map data © OpenStreetMap contributors | OpenFreeMap terms, ODbL for the data |

The URL and sha256 are pinned in `data/sources.yaml`; `data/fetch.py` fails on a mismatch. States are selected by
`shapeISO` (`IN-UP`, `IN-BR`), never by name: "Uttarakhand" contains "uttar".

Credit: geoBoundaries (Runfola et al. 2020); boundaries originally from DataMeet. Constituency boundaries: DataMeet
community maps project, CC BY 2.5 India. The map footer repeats these and the basemap credits.

The ECI-derived Lok Sabha outlines used by `pc_check` have no stated licence, so they are only a check run on request:
never shipped, never displayed.

## Island handling

Cell adjacency comes from `grid_disk(cell, 1)`, restricted to the same state. The cell set is split into connected
components and:

1. The largest component is always kept.
2. Every other component with fewer than `island_min_hexes` cells (default 20) is dropped.
3. Every other component is joined to the rest by exactly one bridge edge between its nearest pair of hexes, taking
   the closest unjoined component each time. Bridge edges are stored in `bridge_neighbours` so a later district
   check can tell when a district is contiguous only through one.
4. `idx` is assigned after dropping, and the final graph is asserted to be one connected component.

Counts, component sizes and bridge endpoints are logged and stored in `grids.log`. Numbers from the real data:

| State | Res | Cells in outline | Components | Dropped | Bridged | Hexes kept |
| --- | --- | --- | --- | --- | --- | --- |
| UP | 7 | 46,720 | 6 (46,710 / 5 / 2 / 1 / 1 / 1) | 5 (10 hexes) | 0 | 46,710 |
| BR | 7 | 17,848 | 2 (17,847 / 1) | 1 (1 hex) | 0 | 17,847 |
| UP | 6 | 6,661 | 4 (6,658 / 1 / 1 / 1) | 3 (3 hexes) | 0 | 6,658 |
| BR | 6 | 2,553 | 1 | 0 | 0 | 2,553 |

No fragment in the 2011 outlines reaches 20 hexes, so the bridging path is exercised by the tests (a synthetic
7-hex island is dropped, a 37-hex island is bridged) but not by the real data.

## Tests

`docker compose exec api pytest` covers neighbour symmetry and same-state adjacency, island dropping and bridging,
deterministic order, one connected component per stored grid, H3 round-trips through Postgres, and the API's hex
order, ETag and 304. The database and API tests read the grids that `init` built.

The voter tests (`tests/test_voters.py`, `tests/test_scenarios_api.py`) check byte-identical arrays for the same seed
and params and different ones for a different seed, populations unchanged when a group's P(NDA) or turnout changes,
group totals against shares and hex totals against the density, shares normalised and scale-free, exactly equal shares
with clumping 0, a rising concentration measure with clumping, independent random streams, votes equal to
turnout-weighted population, binomial determinism, every validation path, and the API round trip (idempotent POST,
metadata, arrays decoded and compared with a direct `generate`, ETag, gzip, 404s). The API tests write scenarios with
seeds from 4,000,000,000 up and delete them afterwards.

The baseline tests (`tests/test_baseline.py`, `test_baseline_real.py`, `test_plans_api.py`) cover, on synthetic polygons,
centre containment, uncovered hexes (distance to the polygon, not to a centroid), fragment merging, the rule that a
constituency is never emptied, and the rescue of a constituency with no hex, including a donor that cannot spare its
hex; on the real data, exact counts, every district non-empty and in one piece (recomputed independently with
networkx), names, the Noorpur override, a step 1 and 2 recomputation with geopandas that the logged counts must match,
a byte-identical rebuild and an idempotent second build; and over the API, the plan list and assignment, a baseline run
round trip with the deviation recorded, and the seat-count rejection. Run one pytest process at a time: two at once
interfere through the shared database.

Adding a migration: put it in `backend/migrations/` under the next number and run `docker compose run --rm init`. It
applies the new file once and leaves the grids alone.
