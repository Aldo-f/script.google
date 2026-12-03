import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone
from freezegun import freeze_time

from app.scheduler import (
    cleanup_job,
    get_scheduler,
    add_user_job,
    remove_user_job,
    start_scheduler,
    shutdown_scheduler,
)
from app.database import User, JobConfig, JobLog, Token
from app.db_session import async_session_maker
from app.config import settings


@pytest_asyncio.fixture(scope="function")
async def db_session():
    """Create a fresh database for each test."""
    from app.db_session import engine
    from app.database import Base
    
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    
    async with async_session_maker() as session:
        yield session
        await session.rollback()


@pytest.mark.asyncio
async def test_cleanup_job(db_session):
    """Test the cleanup job function."""
    from app.security import encrypt_token
    
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    token = Token(
        user_id=user.id,
        provider="google",
        access_token_encrypted=encrypt_token("ya29.test_access"),
        refresh_token_encrypted=encrypt_token("1//test_refresh"),
    )
    db_session.add(token)
    
    config = JobConfig(
        user_id=user.id,
        job_type="cleanup",
        is_enabled=True,
        schedule_cron="0 * * * *",
        config_json={"min_size_mb": 10, "older_than_days": 30}
    )
    db_session.add(config)
    await db_session.commit()
    
    with patch("app.scheduler.list_messages_with_attachments", new_callable=AsyncMock) as mock_list, \
         patch("app.scheduler.get_message_attachments", new_callable=AsyncMock) as mock_get_atts, \
         patch("app.scheduler.delete_attachment", new_callable=AsyncMock) as mock_delete:
        
        # Mock messages with attachments
        mock_list.return_value = ([{"id": "msg1"}, {"id": "msg2"}], None)
        
        # Mock attachments for each message
        mock_get_atts.side_effect = [
            [{"attachment_id": "att1", "filename": "doc.pdf", "size": 15000000}],
            [{"attachment_id": "att2", "filename": "photo.jpg", "size": 20000000}],
        ]
        
        mock_delete.return_value = True
        
        await cleanup_job(user.id)
        
        # Should have processed 2 messages
        assert mock_get_atts.call_count == 2
        assert mock_delete.call_count == 2
        
        # Check job log was created
        from sqlalchemy import select
        result = await db_session.execute(select(JobLog).where(JobLog.user_id == user.id))
        logs = result.scalars().all()
        assert len(logs) == 1
        assert logs[0].status == "completed"
        assert logs[0].details_json["messages_processed"] == 2
        assert logs[0].details_json["attachments_removed"] == 2


@pytest.mark.asyncio
async def test_cleanup_job_no_messages(db_session):
    """Test cleanup job when no messages found."""
    from app.security import encrypt_token
    
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    token = Token(
        user_id=user.id,
        provider="google",
        access_token_encrypted=encrypt_token("ya29.test_access"),
        refresh_token_encrypted=encrypt_token("1//test_refresh"),
    )
    db_session.add(token)
    
    config = JobConfig(
        user_id=user.id,
        job_type="cleanup",
        is_enabled=True,
        schedule_cron="0 * * * *",
        config_json={"min_size_mb": 10, "older_than_days": 30}
    )
    db_session.add(config)
    await db_session.commit()
    
    with patch("app.scheduler.list_messages_with_attachments", new_callable=AsyncMock) as mock_list:
        
        # No messages found
        mock_list.return_value = ([], None)
        
        await cleanup_job(user.id)
        
        # Check job log was created with zero counts
        from sqlalchemy import select
        result = await db_session.execute(select(JobLog).where(JobLog.user_id == user.id))
        logs = result.scalars().all()
        assert len(logs) == 1
        assert logs[0].status == "completed"
        assert logs[0].details_json["messages_processed"] == 0
        assert logs[0].details_json["attachments_removed"] == 0


@pytest.mark.asyncio
async def test_cleanup_job_error_handling(db_session):
    """Test cleanup job handles errors gracefully."""
    from app.security import encrypt_token
    
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    token = Token(
        user_id=user.id,
        provider="google",
        access_token_encrypted=encrypt_token("ya29.test_access"),
        refresh_token_encrypted=encrypt_token("1//test_refresh"),
    )
    db_session.add(token)
    
    config = JobConfig(
        user_id=user.id,
        job_type="cleanup",
        is_enabled=True,
        schedule_cron="0 * * * *",
        config_json={"min_size_mb": 10, "older_than_days": 30}
    )
    db_session.add(config)
    await db_session.commit()
    
    with patch("app.scheduler.list_messages_with_attachments", new_callable=AsyncMock) as mock_list:
        
        # Simulate error
        mock_list.side_effect = Exception("API Error")
        
        await cleanup_job(user.id)
        
        # Check job log was created with error status
        from sqlalchemy import select
        result = await db_session.execute(select(JobLog).where(JobLog.user_id == user.id))
        logs = result.scalars().all()
        assert len(logs) == 1
        assert logs[0].status == "failed"
        assert "API Error" in logs[0].message


@pytest.mark.asyncio
async def test_add_user_job(db_session):
    """Test adding a scheduled job for a user."""
    from app.security import encrypt_token
    
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    config = JobConfig(
        user_id=user.id,
        job_type="cleanup",
        is_enabled=True,
        schedule_cron="0 * * * *",
        config_json={"min_size_mb": 10, "older_than_days": 30}
    )
    db_session.add(config)
    await db_session.commit()
    
    with patch("app.scheduler.get_scheduler") as mock_get_scheduler:
        mock_scheduler = MagicMock()
        mock_scheduler.get_job.return_value = None
        mock_get_scheduler.return_value = mock_scheduler
        
        await add_user_job(user.id)
        
        mock_scheduler.add_job.assert_called_once()
        # Check job ID format
        call_args = mock_scheduler.add_job.call_args
        assert f"cleanup_{user.id}" in call_args[1]["id"]


@pytest.mark.asyncio
async def test_remove_user_job(db_session):
    """Test removing a scheduled job for a user."""
    with patch("app.scheduler.get_scheduler") as mock_get_scheduler:
        mock_scheduler = MagicMock()
        mock_get_scheduler.return_value = mock_scheduler
        
        await remove_user_job(1)
        
        mock_scheduler.remove_job.assert_called_once_with("cleanup_1")


@pytest.mark.asyncio
async def test_scheduler_lifecycle():
    """Test scheduler start and shutdown."""
    with patch("app.scheduler._scheduler", None), \
         patch("app.scheduler.AsyncIOScheduler") as mock_scheduler_class:
        mock_scheduler = MagicMock()
        mock_scheduler.running = False
        mock_scheduler_class.return_value = mock_scheduler
        
        # Start
        await start_scheduler()
        mock_scheduler.start.assert_called_once()
        
        # Shutdown
        mock_scheduler.running = True
        await shutdown_scheduler()
        mock_scheduler.shutdown.assert_called_once()