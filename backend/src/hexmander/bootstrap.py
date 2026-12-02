"""Build any missing grid for the configured resolution. Safe to run on every start."""

import json
import logging

from shapely.geometry import shape

from hexmander.config import get_settings
from hexmander.db import connect
from hexmander.geo import build_baseline, grid, store

log = logging.getLogger("hexmander.bootstrap")


def build_missing() -> None:
    build_missing_grids()
    with connect() as conn:
        build_baseline.build_missing(conn)
        conn.commit()


def build_missing_grids() -> None:
    settings = get_settings()
    res = settings.h3_resolution
    with connect() as conn:
        missing = [code for code in settings.states if not store.grid_exists(conn, code, res)]
        if not missing:
            log.info("grids for res %d already built (%s): nothing to do", res, ", ".join(settings.states))
            return

        cells = {}
        for code in settings.states:
            outline = json.loads((settings.data_dir / "processed" / f"{code}.geojson").read_text())
            cells[code] = grid.cells_for_geometry(shape(outline["features"][0]["geometry"]), res)
            log.info("%s: %d cells at res %d", code, len(cells[code]), res)
        grid.assert_disjoint(cells)

        for code in missing:
            built = grid.build_grid(cells[code], settings.island_min_hexes)
            store.save_grid(conn, code, res, built)
            conn.commit()
            log.info("%s: stored %d hexes at res %d; log=%s", code, len(built.cells), res, json.dumps(built.log))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    build_missing()
