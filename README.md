# Hexmander

A gerrymandering simulator for the Indian states of Uttar Pradesh (UP) and Bihar (BR). The map is real; the voters
added in later milestones are synthetic.

> **Synthetic data — not real demographics or results.**

Milestone 1 covers the hex grid: both states tiled with H3 cells, their adjacency graph, an API that serves them and a
map that draws them. Milestone 2 adds synthetic voters: a population density, seven social groups, expected NDA and
INDIA votes per hex, saved as scenarios and drawn on the map. Milestone 3 draws an initial district plan for a chosen
number of seats, picks winners and shows the result. Milestone 3b lets that plan start from the real constituencies
(assembly and Lok Sabha seats) instead of a random one. Milestone 4 searches for a plan that gives NDA or INDIA more seats, with a live view of the
search.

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
    districting/seed.py     seat cap, initial plan from gerrychain's recursive_tree_part, plan checks
    districting/metrics.py  FPTP winners, margins, efficiency gap, population deviation (pure numpy)
    districting/store.py    SQL for runs and results
    worker/runs.py          runs a queued plan in a child process, marks it done or failed
    api/               FastAPI app (routes: states, scenarios, plans, runs)
    worker/            arq worker: `ping` and `execute_run`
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

- **Plan.** gerrychain 1.0's `recursive_tree_part` (`gerrychain.partition`), with a seeded `random.Random` passed as
  `rng`, so the same graph, seats, tolerance and seed give the same assignment. Districts are numbered by their lowest
  hex `idx`, which only makes the numbering stable; the UI shows the number plus one.
- **Population tolerance** is a hard constraint: every district is within `tolerance` of `total / seats`. The default is
  10%, the API accepts 1% to 30%.
- **Contiguity** is a hard constraint, over the stored `neighbours` (bridge edges included). Every plan is re-checked
  after gerrychain returns it (every hex assigned, exactly `seats` non-empty districts, within tolerance, one connected
  piece each); a plan that fails the check counts as a failed attempt.
- **Attempts are bounded.** One district gets 200 spanning trees, one plan gets 3 attempts with fresh seeds, and the
  whole run gets 900 s (`worker/runs.py`). A run that cannot find a plan ends as `failed` with a message, never hangs.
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
process (a pool of two), so the event loop and arq's heartbeat stay alive, a plan that overruns is stopped by an alarm
inside the child, and a hard timeout kills the child. The graph is cached per `(state, res)` in the child; its
population is replaced for every run. When the worker starts, any run still `running` was lost with the previous
worker and is marked `failed`. A restart picks up the new code only after `docker compose restart worker`.

### Time

Initial plan, 10% tolerance, res 7, seed 1, one plan on an otherwise idle machine, wall time of `initial_plan`:

| State | Seats | Time | Population deviation |
| --- | --- | --- | --- |
| UP | 80 | 77.7 s | -9.39% to +9.96% |
| UP | 403 | 450.9 s | -9.97% to +9.99% |
| BR | 40 | 12.4 s | -8.97% to +9.76% |
| BR | 243 | 88.9 s | -9.79% to +9.59% |

The cost grows with seats times hexes, because `recursive_tree_part` draws a spanning tree over all remaining hexes to
cut off each district. UP at 403 seats is over the three minutes that count as usable. A fix would be to split
hierarchically (cut the state into a few regions that hold a whole number of districts each, then split each region),
which turns the cost into roughly hexes times the log of the seat count. The tolerance would have to be shared out
between the levels. That is not done here.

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
- **Move** (`proposals.py`, pluggable by name). `pair_recom` (default) picks two adjacent districts, merges them and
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

`runs.objective` allows `initial`, `favour_nda` and `favour_india` (migration `006_optimize.sql`), and `runs.start_run_id`
points at the run an optimisation started from. Everything else about a run is in `runs.params`.

| Route | Notes |
| --- | --- |
| `POST /runs` | `objective: "favour_nda" or "favour_india"` with `initial_plan` `{"kind":"run","run_id":N}` (the plan of a finished run on the same scenario), `{"kind":"baseline","plan_id":N}` or `{"kind":"random"}` with `seats`, and optionally `steps`, `temp_start`, `temp_end`, `schedule`, `k`, `compactness_weight`, `compactness`, `proposal`, `snapshot_seconds` (default 0.5), `snapshot_steps`, `keyframe_every` (default 10), `ramp_fraction`, `relaxed_tolerance`, `repair`, `tolerance`, `seed`, `new_seats` (below) and `time_limit_seconds` (default 1800, 5 to 21600). 202 with the queued run; 422 for a bad value |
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

`backend/bench/anneal_bench.py` times the search and splits the time up. Idle machine, pair_recom, 600 steps, default
settings:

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
gerrychain's retries), not a cheaper bookkeeping.

### What it does, measured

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
