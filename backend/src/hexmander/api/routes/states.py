import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from hexmander.api.deps import get_conn
from hexmander.config import get_settings
from hexmander.geo import store

router = APIRouter(prefix="/states", tags=["states"])


@router.get("")
def list_states(conn: psycopg.Connection = Depends(get_conn)) -> list[dict]:
    settings = get_settings()
    grids = store.list_grids(conn)
    return [
        {
            "code": spec.code,
            "name": spec.name,
            "default_res": settings.h3_resolution,
            "grids": [{"res": g.res, "n_hexes": g.n_hexes} for g in grids if g.state == spec.code],
        }
        for spec in settings.states.values()
    ]


def _etag(info: store.GridInfo) -> str:
    return f'W/"{info.state}-{info.res}-{info.n_hexes}-{int(info.built_at.timestamp() * 1_000_000)}"'


def _matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    wanted = etag.removeprefix("W/")
    candidates = [c.strip().removeprefix("W/") for c in if_none_match.split(",")]
    return "*" in candidates or wanted in candidates


@router.get("/{state}/hexes")
def hexes(
    state: str,
    res: int | None = Query(default=None),
    if_none_match: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(get_conn),
) -> Response:
    """H3 cell ids of the state's grid, ordered by idx."""
    settings = get_settings()
    code = state
    if code not in settings.states:
        raise HTTPException(status_code=404, detail=f"unknown state {state!r}")
    res = settings.h3_resolution if res is None else res
    info = store.get_grid_info(conn, code, res)
    if info is None:
        raise HTTPException(status_code=404, detail=f"no grid built for {code} at res {res}")

    headers = {"ETag": _etag(info), "Cache-Control": "no-cache"}
    if _matches(if_none_match, headers["ETag"]):
        return Response(status_code=304, headers=headers)
    return JSONResponse(store.load_hex_ids(conn, code, res), headers=headers)
