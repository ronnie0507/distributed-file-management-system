from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ...api.dependencies import get_current_user
    from ...database.models import FileMetadata, Folder, User
    from ...database.session import get_db
    from ...engines.audit import record_audit_event
else:
    from api.dependencies import get_current_user
    from database.models import FileMetadata, Folder, User
    from database.session import get_db
    from engines.audit import record_audit_event


router = APIRouter(prefix="/api/folders", tags=["folders"])


class FolderSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    folder_id: UUID
    owner_id: UUID
    parent_id: UUID | None
    name: str
    created_at: datetime
    updated_at: datetime


class CreateFolderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parent_id: UUID | None = None


class UpdateFolderRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    parent_id: UUID | None = None
    move_to_root: bool = False


def _normalize_folder_name(raw_name: str) -> str:
    cleaned = raw_name.strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or cleaned in {".", ".."}:
        raise ValueError("Folder name must not be empty or contain path separators.")
    return cleaned


def _build_breadcrumbs(
    db: Session, *, owner_id: UUID, folder_id: UUID | None
) -> list[dict]:
    crumbs: list[dict] = []
    seen: set[UUID] = set()
    current_id = folder_id
    while current_id is not None:
        if current_id in seen:
            break
        seen.add(current_id)
        folder = db.scalar(
            select(Folder).where(
                Folder.folder_id == current_id,
                Folder.owner_id == owner_id,
                Folder.deleted_at.is_(None),
            )
        )
        if folder is None:
            break
        crumbs.append({"folder_id": str(folder.folder_id), "name": folder.name})
        current_id = folder.parent_id
    crumbs.reverse()
    return crumbs


def _would_create_cycle(
    db: Session, *, folder_id: UUID, new_parent_id: UUID | None
) -> bool:
    current_id = new_parent_id
    seen: set[UUID] = set()
    while current_id is not None:
        if current_id == folder_id:
            return True
        if current_id in seen:
            return True
        seen.add(current_id)
        parent = db.get(Folder, current_id)
        if parent is None:
            break
        current_id = parent.parent_id
    return False


@router.get("")
def list_folders(
    parent_id: UUID | None = Query(default=None),
    include_all: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    stmt = select(Folder).where(
        Folder.owner_id == current_user.user_id,
        Folder.deleted_at.is_(None),
    )
    if not include_all:
        if parent_id is None:
            stmt = stmt.where(Folder.parent_id.is_(None))
        else:
            stmt = stmt.where(Folder.parent_id == parent_id)

    folders = list(db.scalars(stmt.order_by(Folder.name.asc())))
    breadcrumbs = (
        _build_breadcrumbs(db, owner_id=current_user.user_id, folder_id=parent_id)
        if parent_id is not None
        else []
    )
    return {
        "items": [FolderSummary.model_validate(folder) for folder in folders],
        "breadcrumbs": breadcrumbs,
    }


@router.post("", status_code=status.HTTP_201_CREATED, response_model=FolderSummary)
def create_folder(
    http_request: Request,
    payload: CreateFolderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FolderSummary:
    try:
        name = _normalize_folder_name(payload.name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_FOLDER_NAME", "message": str(exc)},
        ) from exc

    if payload.parent_id is not None:
        parent = db.scalar(
            select(Folder).where(
                Folder.folder_id == payload.parent_id,
                Folder.owner_id == current_user.user_id,
                Folder.deleted_at.is_(None),
            )
        )
        if parent is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "FOLDER_NOT_FOUND", "message": "Parent folder not found."},
            )

    duplicate = db.scalar(
        select(Folder).where(
            Folder.owner_id == current_user.user_id,
            Folder.parent_id == payload.parent_id
            if payload.parent_id is not None
            else Folder.parent_id.is_(None),
            Folder.name == name,
            Folder.deleted_at.is_(None),
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "FOLDER_ALREADY_EXISTS",
                "message": "A folder with that name already exists in this location.",
            },
        )

    folder = Folder(
        owner_id=current_user.user_id,
        parent_id=payload.parent_id,
        name=name,
    )
    db.add(folder)
    db.flush()
    record_audit_event(
        db,
        action="folder_created",
        resource_type="folder",
        actor_user_id=current_user.user_id,
        resource_id=folder.folder_id,
        ip_address=getattr(http_request.state, "client_ip", None),
        request_id=getattr(http_request.state, "request_id", None),
        details={"name": name},
    )
    db.commit()
    db.refresh(folder)
    return FolderSummary.model_validate(folder)


@router.patch("/{folder_id}", response_model=FolderSummary)
def update_folder(
    folder_id: UUID,
    http_request: Request,
    payload: UpdateFolderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FolderSummary:
    folder = db.scalar(
        select(Folder).where(
            Folder.folder_id == folder_id,
            Folder.owner_id == current_user.user_id,
            Folder.deleted_at.is_(None),
        )
    )
    if folder is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "FOLDER_NOT_FOUND", "message": "Folder not found."},
        )

    target_parent_id = folder.parent_id
    if payload.move_to_root:
        target_parent_id = None
    elif payload.parent_id is not None:
        target_parent = db.scalar(
            select(Folder).where(
                Folder.folder_id == payload.parent_id,
                Folder.owner_id == current_user.user_id,
                Folder.deleted_at.is_(None),
            )
        )
        if target_parent is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "FOLDER_NOT_FOUND", "message": "Destination folder not found."},
            )
        if _would_create_cycle(db, folder_id=folder_id, new_parent_id=payload.parent_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "CIRCULAR_FOLDER_MOVE",
                    "message": "Cannot move a folder into itself or its descendant.",
                },
            )
        target_parent_id = payload.parent_id

    target_name = folder.name
    if payload.name is not None:
        try:
            target_name = _normalize_folder_name(payload.name)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "INVALID_FOLDER_NAME", "message": str(exc)},
            ) from exc

    duplicate = db.scalar(
        select(Folder).where(
            Folder.owner_id == current_user.user_id,
            Folder.folder_id != folder_id,
            Folder.parent_id == target_parent_id
            if target_parent_id is not None
            else Folder.parent_id.is_(None),
            Folder.name == target_name,
            Folder.deleted_at.is_(None),
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "FOLDER_ALREADY_EXISTS",
                "message": "A folder with that name already exists in the destination.",
            },
        )

    folder.name = target_name
    folder.parent_id = target_parent_id
    folder.updated_at = datetime.now(timezone.utc)
    record_audit_event(
        db,
        action="folder_updated",
        resource_type="folder",
        actor_user_id=current_user.user_id,
        resource_id=folder.folder_id,
        ip_address=getattr(http_request.state, "client_ip", None),
        request_id=getattr(http_request.state, "request_id", None),
        details={"name": target_name},
    )
    db.commit()
    db.refresh(folder)
    return FolderSummary.model_validate(folder)


@router.delete("/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(
    folder_id: UUID,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    folder = db.scalar(
        select(Folder).where(
            Folder.folder_id == folder_id,
            Folder.owner_id == current_user.user_id,
            Folder.deleted_at.is_(None),
        )
    )
    if folder is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "FOLDER_NOT_FOUND", "message": "Folder not found."},
        )

    now = datetime.now(timezone.utc)
    # Move child files and subfolders to parent folder so no data is silently lost.
    for child_file in db.scalars(
        select(FileMetadata).where(
            FileMetadata.folder_id == folder_id,
            FileMetadata.owner_id == current_user.user_id,
        )
    ):
        child_file.folder_id = folder.parent_id
        child_file.updated_at = now

    for child_folder in db.scalars(
        select(Folder).where(
            Folder.parent_id == folder_id,
            Folder.owner_id == current_user.user_id,
            Folder.deleted_at.is_(None),
        )
    ):
        child_folder.parent_id = folder.parent_id
        child_folder.updated_at = now

    folder.deleted_at = now
    folder.updated_at = now
    record_audit_event(
        db,
        action="folder_deleted",
        resource_type="folder",
        actor_user_id=current_user.user_id,
        resource_id=folder.folder_id,
        ip_address=getattr(http_request.state, "client_ip", None),
        request_id=getattr(http_request.state, "request_id", None),
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
