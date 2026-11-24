"""REST controller for rider profile, saved ride history, and Garmin .FIT export."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from app.models.ride import RideDetail, RideListResponse
from app.models.rider import RiderProfile, RiderProfileUpdate
from app.services.database import DatabaseService
from app.services.fit_exporter import export_ride_to_fit

router = APIRouter(tags=["rides"])


class DeleteRideResponse(BaseModel):
    """Response confirming deletion of a saved ride."""

    deleted: bool
    ride_id: int


def _db(request: Request) -> DatabaseService:
    """Resolve DatabaseService from FastAPI application state."""
    return request.app.state.db


@router.get("/api/profile", response_model=RiderProfile)
async def get_profile(request: Request) -> RiderProfile:
    """Return the active rider's FTP, weight, and preferred sensor settings."""
    return _db(request).get_rider_profile()


@router.put("/api/profile", response_model=RiderProfile)
async def update_profile(request: Request, payload: RiderProfileUpdate) -> RiderProfile:
    """Update rider FTP, weight, or preferred BLE addresses."""
    return _db(request).update_rider_profile(payload)


@router.get("/api/rides", response_model=RideListResponse)
async def list_rides(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> RideListResponse:
    """List saved rides newest-first."""
    return RideListResponse(rides=_db(request).list_rides(limit=limit))


@router.get("/api/rides/{ride_id}", response_model=RideDetail)
async def get_ride_detail(request: Request, ride_id: int) -> RideDetail:
    """Retrieve a saved ride summary and its full 1 Hz telemetry samples."""
    detail = _db(request).get_ride_detail(ride_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Ride #{ride_id} was not found in local history.",
        )
    return detail


@router.get("/api/rides/{ride_id}/fit")
async def download_ride_fit(request: Request, ride_id: int) -> Response:
    """Export a saved ride as a Garmin Connect / Strava compatible binary `.fit` file."""
    detail = _db(request).get_ride_detail(ride_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Ride #{ride_id} was not found; cannot export .FIT file.",
        )
    fit_bytes = export_ride_to_fit(detail)
    safe_slug = (
        "".join(c.lower() if c.isalnum() else "-" for c in detail.summary.title).strip("-")
        or f"ride-{ride_id}"
    )
    filename = f"garage-{ride_id}-{safe_slug[:40]}.fit"
    return Response(
        content=fit_bytes,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Fit-Bytes": str(len(fit_bytes)),
        },
    )


@router.delete("/api/rides/{ride_id}", response_model=DeleteRideResponse)
async def delete_ride(request: Request, ride_id: int) -> DeleteRideResponse:
    """Delete a saved ride and its samples from local SQLite storage."""
    deleted = _db(request).delete_ride(ride_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Ride #{ride_id} was not found.")
    return DeleteRideResponse(deleted=True, ride_id=ride_id)
