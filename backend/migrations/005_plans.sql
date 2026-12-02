-- Real boundaries projected onto the hex grid, kept as named baseline plans. `assignment` is the district of every
-- hex in idx order, stored like run_results.assignment (little-endian uint16, zlib). District d is the constituency
-- numbered d + 1 in the source, so the order never changes. `names` has one object per district, in that order.
CREATE TABLE plans (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state       text     NOT NULL,
    res         smallint NOT NULL,
    level       text     NOT NULL CHECK (level IN ('AC', 'PC')),
    source      text     NOT NULL,
    n_districts smallint NOT NULL CHECK (n_districts >= 2),
    assignment  bytea    NOT NULL,
    names       jsonb    NOT NULL,
    log         jsonb    NOT NULL,   -- what the projection had to repair; counts of hexes reassigned
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (state, res, level, source),
    FOREIGN KEY (state, res) REFERENCES grids (state, res)
);

-- A run can start from a stored plan. Such a run does not enforce a population tolerance, so it has none.
ALTER TABLE runs ADD COLUMN plan_id bigint REFERENCES plans (id);
ALTER TABLE runs ALTER COLUMN tolerance DROP NOT NULL;
