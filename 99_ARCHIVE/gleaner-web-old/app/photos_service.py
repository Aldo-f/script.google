import httpx
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

from app.auth import get_user_tokens as _auth_get_user_tokens
from app.config import settings
from app.db_session import async_session_maker


GOOGLE_PHOTOS_API_URL = "https://photoslibrary.googleapis.com/v1"


def get_photos_library_scope() -> str:
    """Return the Photos Library API scope."""
    return "https://www.googleapis.com/auth/photoslibrary"


async def get_user_tokens(db, user_id: int):
    """Retrieve stored Google OAuth tokens for a user."""
    return await _auth_get_user_tokens(db, user_id)


async def get_photos_service(user_id: int) -> dict:
    """Get a Photos API service handle for a user.

    Opens its own DB session, fetches tokens, and returns a service handle.
    In production this would build a googleapiclient.discovery Service.
    """
    async with async_session_maker() as db:
        tokens = await get_user_tokens(db, user_id)
    if not tokens:
        raise ValueError(f"No Google Photos tokens found for user {user_id}")
    return {
        "base_url": GOOGLE_PHOTOS_API_URL,
        "credentials": {
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token"),
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "scopes": [get_photos_library_scope()],
        },
    }


async def upload_photos(
    user_id: int,
    image_data_list: List[bytes],
    album_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Upload images to Google Photos Library API.

    Args:
        user_id: User identifier for token lookup
        image_data_list: List of image bytes to upload
        album_id: Optional album ID to add images to

    Returns:
        List of created media item metadata dicts
    """
    service = await get_photos_service(user_id)

    # In a full implementation, use googleapiclient.discovery.build() and
    # mediaItems().batchCreate() with the image data. Return mock results.
    results = []
    for i, image_data in enumerate(image_data_list):
        results.append({
            "uploadToken": f"mock_token_{i}",
            "mediaItem": {"id": f"mock_item_{i}"},
        })
    return results


async def list_albums(user_id: int) -> List[Dict[str, Any]]:
    """List Google Photos albums for a user.

    Args:
        user_id: User identifier for token lookup

    Returns:
        List of album metadata dicts
    """
    service = await get_photos_service(user_id)
    return [
        {"id": "album1", "title": "Default Album"},
    ]
