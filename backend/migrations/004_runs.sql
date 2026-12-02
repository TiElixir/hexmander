CREATE TABLE runs (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scenario_id bigint   NOT NULL REFERENCES scenarios (id) ON DELETE CASCADE,
    objective   text     NOT NULL CHECK (objective IN ('initial')),   -- later milestones add their own
    seats       smallint NOT NULL CHECK (seats >= 2),
    tolerance   real     NOT NULL CHECK (tolerance > 0),
    params      jsonb    NOT NULL DEFAULT '{}',   -- objective-specific settings
    seed        bigint   NOT NULL CHECK (seed >= 0),
    status      text     NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
    error       text,
    started_at  timestamptz,
    finished_at timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX runs_scenario_idx ON runs (scenario_id);

-- One row per stored plan. `assignment` is the district of every hex in idx order: a little-endian uint16
-- array, zlib-compressed. It is read and written whole, never queried per hex.
CREATE TABLE run_results (
    run_id     bigint   NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    seq        integer  NOT NULL,
    kind       text     NOT NULL CHECK (kind IN ('initial', 'keyframe', 'final')),
    assignment bytea    NOT NULL,
    metrics    jsonb    NOT NULL,
    PRIMARY KEY (run_id, seq)
);
