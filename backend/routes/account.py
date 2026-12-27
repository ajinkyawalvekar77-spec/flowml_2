"""
Account and user data governance routes.
"""

from fastapi import APIRouter, Depends, HTTPException, status

from auth import get_current_user
from services.store import StoreBackend, get_store
from services.audit import log_security_event

router = APIRouter(prefix="/account", tags=["Account"])


@router.delete("")
@router.delete("/data")
async def delete_user_account_and_data(
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    """
    Permanently deletes all datasets, models, runs, preprocessors,
    and storage directories belonging to the authenticated user.
    """
    try:
        store.delete_user_data(uid)
    except OSError as exc:
        log_security_event(
            event_type="ACCOUNT_DATA_DELETION_FAILED",
            actor_uid=uid,
            details={"error_type": type(exc).__name__},
            severity="ERROR",
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete user data.",
        ) from exc

    log_security_event(
        event_type="ACCOUNT_DATA_DELETED",
        actor_uid=uid,
        details={},
        severity="INFO",
    )

    return {
        "status": "success",
        "deleted": True,
        "uid": uid,
        "message": "All user datasets, models, runs, and storage artifacts have been permanently deleted.",
    }
