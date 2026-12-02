CREATE TABLE scenarios (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state       text     NOT NULL,
    res         smallint NOT NULL,
    seed        bigint   NOT NULL CHECK (seed >= 0),
    params      jsonb    NOT NULL,   -- fully resolved, so a later change to config/groups.yaml cannot alter it
    params_hash text     NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    -- an identical request returns the existing row
    UNIQUE (state, res, seed, params_hash),
    FOREIGN KEY (state, res) REFERENCES grids (state, res)
);

-- One row per scenario. The arrays are read and written whole, never queried per hex, so they are packed
-- as zlib-compressed little-endian float32 rather than one SQL row per hex and group.
CREATE TABLE scenario_hexes (
    scenario_id bigint PRIMARY KEY REFERENCES scenarios (id) ON DELETE CASCADE,
    n_hexes     integer NOT NULL CHECK (n_hexes > 0),
    group_names text[]  NOT NULL,   -- array order of the population matrix
    population  bytea   NOT NULL,   -- (n_groups, n_hexes), group-major
    nda_votes   bytea   NOT NULL,   -- (n_hexes,)
    india_votes bytea   NOT NULL,   -- (n_hexes,)
    summary     jsonb   NOT NULL    -- totals, shares and fit quality computed before the float32 cast
);
