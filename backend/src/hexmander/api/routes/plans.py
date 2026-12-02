from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response

from hexmander.api.deps import get_conn
from hexmander.config import get_settings
from hexmander.geo import plans as store

router = APIRouter(prefix="/plans", tags=["plans"])
PlanId = Annotated[int, Path(ge=1, le=2**63 - 1)]

LEVEL_LABELS = {"AC": "Assembly constituencies", "PC": "Lok Sabha constituencies"}


def view(plan: store.Plan) -> dict[str, Any]:
    return {
        "id": plan.id,
        "state": plan.state,
        "res": plan.res,
        "level": plan.level,
        "label": LEVEL_LABELS[plan.level],
        "source": plan.source,
        "n_districts": plan.n_districts,
        "names": plan.names,
        "log": plan.log,
        "created_at": plan.created_at.isoformat(),
    }


@router.get("")
def list_plans(
    state: str | None = Query(default=None),
    res: int | None = Query(default=None),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    """Real-boundary baseline plans of a state at one resolution (the configured one by default)."""
    settings = get_settings()
    if state is not None and state not in settings.states:
        raise HTTPException(status_code=404, detail=f"unknown state {state!r}")
    return [view(p) for p in store.list_for(conn, state, settings.h3_resolution if res is None else res)]


@router.get("/{plan_id}/assignment")
def assignment(
    plan_id: PlanId,
    if_none_match: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(get_conn),
) -> Response:
    """District of every hex, idx order: little-endian uint16, 2 bytes per hex. District d is constituency number d + 1."""
    plan = store.get(conn, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"no plan {plan_id}")
    etag = f'"plan-{plan_id}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if if_none_match and etag in [c.strip().removeprefix("W/") for c in if_none_match.split(",")]:
        return Response(status_code=304, headers=headers)
    data = store.load_assignment(conn, plan_id)
    assert data is not None
    return Response(data.tobytes(), media_type="application/octet-stream", headers=headers)
