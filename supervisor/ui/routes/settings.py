from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request

from ... import settings as settings_mod
from ...paths import Layout
from ..auth import require_auth, require_csrf
from ..deps import act, decode_flash, render

router = APIRouter()


@router.get("/settings")
def settings_page(request: Request, layout: Layout = Depends(require_auth)):
    raw = (layout.config / "routing.yaml").read_text(encoding="utf-8") if (layout.config / "routing.yaml").exists() else ""
    doc = settings_mod.load(layout) if raw else {}
    roles = (doc or {}).get("roles") or {}
    lanes = sorted({r.get("adapter") for r in roles.values() if r.get("adapter")})
    return render(request, "settings.html", {
        "editable": settings_mod.view(layout) if raw else {}, "labels": settings_mod.LABELS,
        "roles": roles, "lanes": lanes,
        "routing_raw": raw, "flash": decode_flash(request),
    })


@router.post("/settings/routing")
def update_routing(request: Request, field: str = Form(...), value: str = Form(...), csrf_token: str = Form(...),
                   layout: Layout = Depends(require_auth)):
    require_csrf(request, csrf_token)
    return act(request, layout, "settings.update_routing", {"field": field, "value": value}, "/settings")


@router.post("/settings/lane-reset")
def lane_reset(request: Request, lane: str = Form(...), csrf_token: str = Form(...),
               layout: Layout = Depends(require_auth)):
    """`lane.reset`'s own Control Center route, beside its CLI verb: forget a lane-level unavailability (a spent
    credit balance, say)."""
    require_csrf(request, csrf_token)
    return act(request, layout, "lane.reset", {"lane": lane}, "/settings")
