"""REST controller for listing, creating, and deleting structured workouts."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.models.workout import Workout, WorkoutCreateRequest, WorkoutListResponse
from app.services.database import DatabaseService

router = APIRouter(prefix="/api/workouts", tags=["workouts"])


class DeleteWorkoutResponse(BaseModel):
    """Response confirming custom workout removal."""

    deleted: bool
    workout_id: int


def _db(request: Request) -> DatabaseService:
    """Resolve DatabaseService from FastAPI application state."""
    return request.app.state.db


@router.get("", response_model=WorkoutListResponse)
async def list_workouts(request: Request) -> WorkoutListResponse:
    """Return all built-in starter and user-created structured workouts."""
    return WorkoutListResponse(workouts=_db(request).list_workouts())


@router.get("/{workout_id}", response_model=Workout)
async def get_workout(request: Request, workout_id: int) -> Workout:
    """Fetch a single structured workout by ID."""
    workout = _db(request).get_workout(workout_id)
    if workout is None:
        raise HTTPException(
            status_code=404,
            detail=f"Workout {workout_id} was not found. Refresh the workout list and try again.",
        )
    return workout


@router.post("", response_model=Workout, status_code=201)
async def create_workout(request: Request, payload: WorkoutCreateRequest) -> Workout:
    """Save a new custom structured interval workout."""
    return _db(request).create_workout(payload)


@router.delete("/{workout_id}", response_model=DeleteWorkoutResponse)
async def delete_workout(request: Request, workout_id: int) -> DeleteWorkoutResponse:
    """Delete a custom workout (built-in starter workouts are protected)."""
    try:
        deleted = _db(request).delete_workout(workout_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"Custom workout {workout_id} was not found.",
        )
    return DeleteWorkoutResponse(deleted=True, workout_id=workout_id)
