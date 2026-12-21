import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime

from app.database import User, Token, JobConfig, JobLog
from app.db_session import init_db, get_db_context, engine, async_session_maker
from app.security import encrypt_token, decrypt_token


@pytest_asyncio.fixture(scope="function")
async def db_session():
    """Create a fresh database for each test."""
    async with engine.begin() as conn:
        await conn.run_sync(User.metadata.drop_all)
        await conn.run_sync(User.metadata.create_all)
    
    async with async_session_maker() as session:
        yield session
        await session.rollback()


@pytest.mark.asyncio
async def test_user_creation(db_session: AsyncSession):
    """Test creating a user."""
    user = User(
        email="test@example.com",
        name="Test User",
        picture="https://example.com/avatar.png"
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    assert user.id is not None
    assert user.email == "test@example.com"
    assert user.name == "Test User"
    assert user.is_active is True
    assert user.created_at is not None


@pytest.mark.asyncio
async def test_user_unique_email(db_session: AsyncSession):
    """Test that email must be unique."""
    user1 = User(email="test@example.com", name="User 1")
    user2 = User(email="test@example.com", name="User 2")
    db_session.add(user1)
    await db_session.commit()
    
    db_session.add(user2)
    with pytest.raises(Exception):  # IntegrityError
        await db_session.commit()


@pytest.mark.asyncio
async def test_token_storage(db_session: AsyncSession):
    """Test storing and retrieving encrypted tokens."""
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    access_token = "ya29.test_access_token"
    refresh_token = "1//test_refresh_token"
    
    token = Token(
        user_id=user.id,
        provider="google",
        access_token_encrypted=encrypt_token(access_token),
        refresh_token_encrypted=encrypt_token(refresh_token),
        expires_at=datetime.utcnow(),
        scope="https://www.googleapis.com/auth/gmail.modify https://www.googleapis.com/auth/photoslibrary",
        token_type="Bearer"
    )
    db_session.add(token)
    await db_session.commit()
    await db_session.refresh(token)
    
    assert token.id is not None
    assert token.user_id == user.id
    
    # Verify encryption/decryption
    assert decrypt_token(token.access_token_encrypted) == access_token
    assert decrypt_token(token.refresh_token_encrypted) == refresh_token


@pytest.mark.asyncio
async def test_token_relationship(db_session: AsyncSession):
    """Test user-token relationship."""
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    token = Token(
        user_id=user.id,
        provider="google",
        access_token_encrypted=encrypt_token("access"),
        refresh_token_encrypted=encrypt_token("refresh"),
    )
    db_session.add(token)
    await db_session.commit()
    
    # Test relationship
    await db_session.refresh(user, attribute_names=["tokens"])
    assert len(user.tokens) == 1
    assert user.tokens[0].provider == "google"


@pytest.mark.asyncio
async def test_job_config(db_session: AsyncSession):
    """Test job configuration per user."""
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
    await db_session.refresh(config)
    
    assert config.id is not None
    assert config.user_id == user.id
    assert config.config_json["min_size_mb"] == 10


@pytest.mark.asyncio
async def test_job_log(db_session: AsyncSession):
    """Test job logging."""
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    log = JobLog(
        user_id=user.id,
        job_type="cleanup",
        status="completed",
        message="Cleaned up 5 messages",
        details_json={"messages_processed": 5, "attachments_removed": 3}
    )
    db_session.add(log)
    await db_session.commit()
    await db_session.refresh(log)
    
    assert log.id is not None
    assert log.status == "completed"
    assert log.details_json["messages_processed"] == 5


@pytest.mark.asyncio
async def test_cascade_delete(db_session: AsyncSession):
    """Test that deleting user cascades to tokens, configs, logs."""
    user = User(email="test@example.com", name="Test User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    
    token = Token(user_id=user.id, provider="google", access_token_encrypted=encrypt_token("a"), refresh_token_encrypted=encrypt_token("r"))
    config = JobConfig(user_id=user.id, job_type="cleanup")
    log = JobLog(user_id=user.id, job_type="cleanup", status="completed")
    
    db_session.add_all([token, config, log])
    await db_session.commit()
    
    await db_session.delete(user)
    await db_session.commit()
    
    # All related records should be deleted
    from sqlalchemy import select
    tokens = (await db_session.execute(select(Token))).scalars().all()
    configs = (await db_session.execute(select(JobConfig))).scalars().all()
    logs = (await db_session.execute(select(JobLog))).scalars().all()
    
    assert len(tokens) == 0
    assert len(configs) == 0
    assert len(logs) == 0