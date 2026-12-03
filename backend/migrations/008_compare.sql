-- Compare: three optimisation runs (favour NDA, fair, favour INDIA) started together from the same plan.
-- Additive: one new table. Deleting a run or its scenario removes the compare that points at it.
CREATE TABLE compares (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scenario_id  bigint NOT NULL REFERENCES scenarios (id) ON DELETE CASCADE,
    nda_run_id   bigint NOT NULL UNIQUE REFERENCES runs (id) ON DELETE CASCADE,
    fair_run_id  bigint NOT NULL UNIQUE REFERENCES runs (id) ON DELETE CASCADE,
    india_run_id bigint NOT NULL UNIQUE REFERENCES runs (id) ON DELETE CASCADE,
    params       jsonb NOT NULL DEFAULT '{}',   -- the request, as given
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX compares_scenario_idx ON compares (scenario_id);
