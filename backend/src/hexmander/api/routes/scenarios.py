from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from hexmander.api.deps import get_conn
from hexmander.config import get_settings
from hexmander.geo import store as geo_store
from hexmander.voters import scenario
from hexmander.voters import store as voters_store

router = APIRouter(prefix="/scenarios", tags=["scenarios"])
ScenarioId = Annotated[int, Path(ge=1, le=2**63 - 1)]


class ScenarioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    state: str
    res: int | None = None
    seed: int = Field(ge=0, le=scenario.SEED_MAX)
    params: dict[str, Any] = Field(default_factory=dict, description="partial; anything omitted comes from config/groups.yaml")


def _metadata(row: voters_store.Stored) -> dict[str, Any]:
    return {
        "id": row.id,
        "state": row.state,
        "res": row.res,
        "seed": row.seed,
        "params": row.params,
        "params_hash": row.params_hash,
        "created_at": row.created_at.isoformat(),
        "notice": scenario.NOTICE,
        **row.summary,
    }


def _check_state(state: str, res: int | None, conn: psycopg.Connection) -> int:
    settings = get_settings()
    if state not in settings.states:
        raise HTTPException(status_code=404, detail=f"unknown state {state!r}")
    res = settings.h3_resolution if res is None else res
    if geo_store.get_grid_info(conn, state, res) is None:
        raise HTTPException(status_code=404, detail=f"no grid built for {state} at res {res}")
    return res


@router.get("/defaults")
def defaults(state: str = Query()) -> dict[str, Any]:
    """The config/groups.yaml defaults for a state, with the limits the validation enforces."""
    if state not in get_settings().states:
        raise HTTPException(status_code=404, detail=f"unknown state {state!r}")
    params = scenario.resolve_params(state, {})
    return {
        "state": state,
        "params": params.model_dump(mode="json"),
        "group_names": list(params.groups),
        "limits": scenario.limits_payload(),
        "notice": scenario.NOTICE,
    }


@router.post("")
def create(body: ScenarioRequest, response: Response, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Generate a scenario, or return the stored one when the same request was made before."""
    res = _check_state(body.state, body.res, conn)
    try:
        params = scenario.resolve_params(body.state, body.params)
    except scenario.ParamsError as exc:
        raise HTTPException(status_code=422, detail=exc.errors) from exc

    digest = scenario.params_hash(params)
    row = voters_store.find(conn, body.state, res, body.seed, digest)
    created = False
    if row is None:
        lat, lng, area = voters_store.load_geometry(conn, body.state, res)
        try:
            result = scenario.generate(params, body.seed, lat, lng, area)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=[{"loc": ["body", "params"], "msg": str(exc), "type": "infeasible"}]
            ) from exc
        row, created = voters_store.save(conn, body.state, res, body.seed, params, digest, result)
    response.status_code = 201 if created else 200
    response.headers["Location"] = f"/scenarios/{row.id}"
    return _metadata(row)


def _get_row(conn: psycopg.Connection, scenario_id: int) -> voters_store.Stored:
    row = voters_store.get(conn, scenario_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no scenario {scenario_id}")
    return row


@router.get("/{scenario_id}")
def read(scenario_id: ScenarioId, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    return _metadata(_get_row(conn, scenario_id))


@router.get("/{scenario_id}/arrays")
def arrays(
    scenario_id: ScenarioId,
    if_none_match: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(get_conn),
) -> Response:
    """Binary arrays in idx order; see hexmander.voters.wire for the layout."""
    row = _get_row(conn, scenario_id)
    etag = f'"{row.id}-{row.params_hash[:16]}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if if_none_match and etag in [c.strip().removeprefix("W/") for c in if_none_match.split(",")]:
        return Response(status_code=304, headers=headers)
    blob = voters_store.load_wire(conn, scenario_id)
    assert blob is not None
    return Response(blob, media_type="application/octet-stream", headers=headers)
