CREATE TABLE grids (
    state    text     NOT NULL,
    res      smallint NOT NULL CHECK (res BETWEEN 0 AND 15),
    n_hexes  integer  NOT NULL CHECK (n_hexes > 0),
    bbox     geometry(Polygon, 4326) NOT NULL,  -- envelope of the hex centroids
    log      jsonb    NOT NULL,                 -- components, dropped islands, bridges
    built_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (state, res)
);

CREATE TABLE hexes (
    state    text     NOT NULL,
    res      smallint NOT NULL,
    idx      integer  NOT NULL CHECK (idx >= 0),  -- position in the integer-sorted cell list
    h3       h3index  PRIMARY KEY,
    centroid geography(Point, 4326) NOT NULL,
    -- idx of every adjacent hex: same-state grid neighbours plus bridge partners
    neighbours        integer[] NOT NULL,
    -- the subset of neighbours that are bridge edges between islands, not real adjacency
    bridge_neighbours integer[] NOT NULL DEFAULT '{}',
    UNIQUE (state, res, idx),
    CHECK (h3_get_resolution(h3) = res),
    CHECK (bridge_neighbours <@ neighbours),
    FOREIGN KEY (state, res) REFERENCES grids (state, res) DEFERRABLE INITIALLY DEFERRED
);
