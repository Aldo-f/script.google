from typing import Optional
from datetime import datetime, timezone
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import structlog

from app.database import User, JobConfig, JobLog
from app.db_session import async_session_maker
from app.gmail_service import (
    list_messages_with_attachments,
    get_message_attachments,
    delete_attachment,
)
from app.config import settings

logger = structlog.get_logger()

_scheduler: Optional[AsyncIOScheduler] = None


def get_scheduler() -> AsyncIOScheduler:
    """Get or create the global scheduler instance."""
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone="UTC")
    return _scheduler


async def start_scheduler() -> None:
    """Start the scheduler."""
    scheduler = get_scheduler()
    if not scheduler.running:
        scheduler.start()
        logger.info("Scheduler started")


async def shutdown_scheduler() -> None:
    """Shutdown the scheduler."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown()
        _scheduler = None
        logger.info("Scheduler shut down")


async def add_user_job(user_id: int) -> None:
    """Add a cleanup job for a user based on their config."""
    scheduler = get_scheduler()
    
    async with async_session_maker() as db:
        result = await db.execute(
            select(JobConfig).where(
                JobConfig.user_id == user_id,
                JobConfig.job_type == "cleanup",
                JobConfig.is_enabled == True
            )
        )
        config = result.scalar_one_or_none()
        
        if not config:
            logger.warning("No cleanup config found for user", user_id=user_id)
            return
        
        job_id = f"cleanup_{user_id}"
        
        # Remove existing job if present
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)
        
        # Add new job
        scheduler.add_job(
            cleanup_job,
            CronTrigger.from_crontab(config.schedule_cron),
            args=[user_id],
            id=job_id,
            replace_existing=True,
            max_instances=1,
        )
        logger.info("Added cleanup job for user", user_id=user_id, schedule=config.schedule_cron)


async def remove_user_job(user_id: int) -> None:
    """Remove a user's cleanup job."""
    scheduler = get_scheduler()
    job_id = f"cleanup_{user_id}"
    
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
        logger.info("Removed cleanup job for user", user_id=user_id)


async def cleanup_job(user_id: int) -> None:
    """Run cleanup job for a user - find and delete large old attachments."""
    async with async_session_maker() as db:
        # Create job log entry
        job_log = JobLog(
            user_id=user_id,
            job_type="cleanup",
            status="running",
        )
        db.add(job_log)
        await db.commit()
        await db.refresh(job_log)
        
        try:
            # Get user config
            result = await db.execute(
                select(JobConfig).where(
                    JobConfig.user_id == user_id,
                    JobConfig.job_type == "cleanup",
                    JobConfig.is_enabled == True
                )
            )
            config = result.scalar_one_or_none()
            
            if not config:
                raise ValueError("No cleanup config found")
            
            cfg = config.config_json or {}
            min_size_mb = cfg.get("min_size_mb", 10)
            older_than_days = cfg.get("older_than_days", 30)
            
            # Find messages with large attachments
            messages, _ = await list_messages_with_attachments(
                db, user_id,
                min_size_mb=min_size_mb,
                older_than_days=older_than_days,
                max_results=100
            )
            
            messages_processed = 0
            attachments_removed = 0
            
            for msg in messages:
                message_id = msg["id"]
                
                # Get attachments for this message
                attachments = await get_message_attachments(db, user_id, message_id)
                
                for att in attachments:
                    # Delete attachment by trashing the message
                    success = await delete_attachment(db, user_id, message_id, att["attachment_id"])
                    if success:
                        attachments_removed += 1
                
                messages_processed += 1
            
            # Update job log
            job_log.status = "completed"
            job_log.message = f"Processed {messages_processed} messages, removed {attachments_removed} attachments"
            job_log.details_json = {
                "messages_processed": messages_processed,
                "attachments_removed": attachments_removed,
                "min_size_mb": min_size_mb,
                "older_than_days": older_than_days,
            }
            
        except Exception as e:
            logger.error("Cleanup job failed", user_id=user_id, error=str(e))
            job_log.status = "failed"
            job_log.message = str(e)
            job_log.details_json = {"error": str(e)}
        
        finally:
            job_log.completed_at = datetime.now(timezone.utc)
            await db.commit()


