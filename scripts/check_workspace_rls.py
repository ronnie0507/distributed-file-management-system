"""Run through stdin inside the isolated API container. All synthetic rows roll back."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, text, update

from database.models import User, RefreshSession, FileMetadata, FileVersion, Permission
from database.session import bind_actor, get_session_factory
from engines.audit import record_audit_event
from engines.metadata import MetadataEngine


def check():
    factory = get_session_factory()
    with factory() as db:
        assert db.scalar(text("SELECT current_user='dfms_api' AND row_security_active('files')"))
        users = []
        for role in ("viewer", "viewer", "admin"):
            tag = uuid4().hex
            user = User(username=tag, email=tag+"@example.invalid", password_hash="disabled", role=role)
            db.add(user)
            db.flush()
            session = RefreshSession(user_id=user.user_id, family_id=uuid4(),
                refresh_token_hash=uuid4().hex, expires_at=datetime.now(timezone.utc)+timedelta(minutes=5))
            db.add(session)
            db.flush()
            users.append((user.user_id, session.session_id))
        owner, reader, admin = users
        record_audit_event(db, action="test", resource_type="test")
        bind_actor(db, *owner)
        file = MetadataEngine().register_file(db, owner_id=owner[0], filename="test.txt",
                                              checksum="a"*64, file_size=1)
        fid = file.file_id
        visible = select(FileMetadata.file_id).where(FileMetadata.file_id == fid)
        version = select(FileVersion.version_id).where(FileVersion.file_id == fid)
        assert db.scalar(visible) == fid and db.scalar(version)
        assert db.scalar(visible.with_for_update()) == fid
        bind_actor(db, *admin)
        assert db.scalar(visible) == fid
        bind_actor(db, admin[0], reader[1])
        assert db.scalar(visible) is None
        bind_actor(db, *reader)
        assert db.scalar(visible) is None and db.scalar(version) is None
        rename = update(FileMetadata).where(FileMetadata.file_id == fid).values(filename="change")
        assert db.execute(rename.execution_options(synchronize_session=False)).rowcount == 0
        bind_actor(db, *owner)
        share = Permission(file_id=fid, user_id=reader[0], role="viewer")
        db.add(share)
        db.flush()
        bind_actor(db, *reader)
        assert db.scalar(visible) == fid and db.scalar(version)
        assert db.execute(rename.execution_options(synchronize_session=False)).rowcount == 0
        bind_actor(db, *owner)
        share.role = "editor"
        db.flush()
        bind_actor(db, *reader)
        assert db.execute(rename.execution_options(synchronize_session=False)).rowcount == 1
        bind_actor(db, *owner)
        share.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.flush()
        bind_actor(db, *reader)
        assert db.scalar(visible) is None
        bind_actor(db, *owner)
        share.expires_at = None
        db.flush()
        db.delete(share)
        db.flush()
        bind_actor(db, *reader)
        assert db.scalar(visible) is None and db.scalar(version) is None
        bind_actor(db, *owner)
        db.get(RefreshSession, owner[1]).revoked_at = datetime.now(timezone.utc)
        db.flush()
        assert db.scalar(visible) is None
        db.rollback()
    with factory() as db:
        assert db.scalar(text("SELECT public.dfms_actor() IS NULL"))
        assert not db.scalar(text("SELECT public.dfms_file_exists(:id)"), {"id": fid})
    print("PostgreSQL isolation, viewer access, revocation and rollback passed")


if __name__ == "__main__":
    check()
