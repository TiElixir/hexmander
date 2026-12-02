-- Optimisation runs: favour_nda and favour_india start from an existing plan and keep it as results.
ALTER TABLE runs DROP CONSTRAINT runs_objective_check;
ALTER TABLE runs ADD CONSTRAINT runs_objective_check CHECK (objective IN ('initial', 'favour_nda', 'favour_india'));
-- A run can start from the final plan of another run on the same scenario.
ALTER TABLE runs ADD COLUMN start_run_id bigint REFERENCES runs (id) ON DELETE SET NULL;
