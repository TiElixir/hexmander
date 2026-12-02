"""Build the real-boundary baseline plans (assembly constituencies, then Lok Sabha seats) for the stored grids."""

import logging
from pathlib import Path
from typing import Any

import h3.api.basic_int as h3
import numpy as np
import psycopg
import shapely
import yaml
from numpy.typing import NDArray
from shapely.geometry import Polygon

from hexmander.config import StateSpec, get_settings
from hexmander.geo import baseline, constituencies, plans
from hexmander.geo import store as geo_store

log = logging.getLogger("hexmander.baseline")
OVERRIDES_FILE = "baseline.yaml"


def source_label(data_dir: Path) -> str:
    spec = yaml.safe_load((data_dir / "sources.yaml").read_text())["sources"]["ac"]
    return f"{spec['label']}@{spec['commit'][:7]}"


def hex_geometry(cells: list[int]) -> tuple[NDArray[np.float64], Any]:
    """Hex centres projected to metres, and a function that returns one hex's projected outline."""
    latlng = [h3.cell_to_latlng(c) for c in cells]
    points = constituencies.project_points([p[0] for p in latlng], [p[1] for p in latlng])
    cache: dict[int, Polygon] = {}

    def shape(idx: int) -> Polygon:
        if idx not in cache:
            ring = [(lng, lat) for lat, lng in h3.cell_to_boundary(cells[idx])]
            cache[idx] = constituencies.project_polygons([Polygon(ring)])[0]
        return cache[idx]

    return points, shape


def build_state(
    state: StateSpec,
    res: int,
    cells: list[int],
    neighbours: list[list[int]],
    shapefile: Path,
    overrides: list[dict[str, Any]],
) -> dict[str, tuple[NDArray[np.int32], list[dict[str, Any]], dict[str, Any]]]:
    """{level: (assignment, names, log)} for one state. Pure given its inputs."""
    data = constituencies.read_state(shapefile, state.ac_state_name, state.acs, state.pcs, overrides)
    points, shape = hex_geometry(cells)
    polygons = constituencies.project_polygons([a.geometry for a in data.acs])

    ac = baseline.project(points, polygons, neighbours, shape)
    ac_names = [
        {"number": a.number, "name": a.name, "reserved": a.reserved, "pc_no": a.pc_no, "pc_name": data.pc_names[a.pc_no - 1]}
        for a in data.acs
    ]
    for item in ac.log["rescued"]:
        item["number"], item["name"] = data.acs[item["district"]].number, data.acs[item["district"]].name
        item["donor_number"], item["donor_name"] = data.acs[item["donor"]].number, data.acs[item["donor"]].name
    ac.log["state"] = state.code

    pc = baseline.merge_to_parents(ac.assignment, data.pc_of_ac, len(data.pc_names), neighbours)
    members = np.bincount(np.asarray(data.pc_of_ac), minlength=len(data.pc_names))
    pc_names = [
        {"number": i + 1, "name": name, "reserved": data.pc_reserved[i], "acs": int(members[i])}
        for i, name in enumerate(data.pc_names)
    ]
    pc.log["state"] = state.code
    pc.log["overrides"] = list(data.overrides)
    return {"AC": (ac.assignment, ac_names, ac.log), "PC": (pc.assignment, pc_names, pc.log)}


def build_missing(conn: psycopg.Connection, only: list[str] | None = None) -> list[int]:
    """Build every baseline plan that is not stored yet for the configured resolution. Returns the new plan ids."""
    settings = get_settings()
    res = settings.h3_resolution
    data_dir = settings.data_dir
    source = source_label(data_dir)
    overrides = constituencies.load_overrides(settings.config_dir / OVERRIDES_FILE)
    shapefile = data_dir / "raw" / constituencies.SHAPEFILE
    made: list[int] = []
    for code, state in settings.states.items():
        if only and code not in only:
            continue
        label = source + ("+pc-overrides" if overrides.get(code) else "")  # the AC names carry the corrected PC too
        sources = {lvl: label for lvl in plans.LEVELS}
        if all(plans.exists(conn, code, res, lvl, sources[lvl]) for lvl in plans.LEVELS):
            log.info("%s: baseline plans for res %d already built", code, res)
            continue
        cells = [h3.str_to_int(i) for i in geo_store.load_hex_ids(conn, code, res)]
        neighbours = geo_store.load_neighbours(conn, code, res)
        built = build_state(state, res, cells, neighbours, shapefile, overrides.get(code, []))
        for level, (assignment, names, info) in built.items():
            pieces = baseline.piece_counts(assignment, len(names), neighbours)
            if any(p != 1 for p in pieces):
                raise baseline.BaselineError(f"{code} {level}: a district is empty or not contiguous")
            if plans.exists(conn, code, res, level, sources[level]):
                continue
            with conn.transaction():
                made.append(plans.save(conn, code, res, level, sources[level], assignment, names, info))
            log.info("%s %s res %d: stored plan %d (%d districts); log=%s", code, level, res, made[-1], len(names), info)
    return made
