-- The fair objective: minimise the efficiency gap instead of favouring an alliance. Additive: only widens the check.
ALTER TABLE runs DROP CONSTRAINT runs_objective_check;
ALTER TABLE runs ADD CONSTRAINT runs_objective_check CHECK (objective IN ('initial', 'favour_nda', 'favour_india', 'fair'));
