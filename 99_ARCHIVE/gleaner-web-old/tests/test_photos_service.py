import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from app.photos_service import get_photos_service, upload_photos, list_albums


@pytest.mark.asyncio
async def test_get_photos_service():
    """Test getting a Photos API service for a user with tokens."""
    with patch("app.photos_service.get_user_tokens") as mock_get_tokens:
        mock_get_tokens.return_value = {
            "access_token": "ya29.test_access",
            "refresh_token": "1//test_refresh",
            "client_id": "test_client_id",
            "client_secret": "test_client_secret",
        }

        service = await get_photos_service(1)
        assert service["base_url"] == "https://photoslibrary.googleapis.com/v1"
        assert "credentials" in service
        assert service["credentials"]["access_token"] == "ya29.test_access"


@pytest.mark.asyncio
async def test_get_photos_service_no_tokens():
    """Test get_photos_service raises when user has no tokens."""
    with patch("app.photos_service.get_user_tokens") as mock_get_tokens:
        mock_get_tokens.return_value = None

        with pytest.raises(ValueError, match="No Google Photos tokens found for user"):
            await get_photos_service(1)


@pytest.mark.asyncio
async def test_upload_photos():
    """Test uploading photos to Google Photos."""
    with patch("app.photos_service.get_photos_service") as mock_get_service:
        mock_get_service.return_value = {
            "base_url": "https://photoslibrary.googleapis.com/v1",
            "credentials": {"access_token": "ya29.test_access"},
        }

        result = await upload_photos(1, [b"fake_image_data1", b"fake_image_data2"])
        assert len(result) == 2
        assert result[0]["uploadToken"] == "mock_token_0"
        assert result[0]["mediaItem"]["id"] == "mock_item_0"
        assert result[1]["uploadToken"] == "mock_token_1"
        assert result[1]["mediaItem"]["id"] == "mock_item_1"


@pytest.mark.asyncio
async def test_upload_photos_empty_list():
    """Test uploading empty list returns empty result."""
    with patch("app.photos_service.get_photos_service"):
        result = await upload_photos(1, [])
        assert result == []


@pytest.mark.asyncio
async def test_upload_photos_error():
    """Test upload_photos handles API errors."""
    with patch("app.photos_service.get_photos_service") as mock_get_service:
        mock_get_service.side_effect = ValueError("API error")

        with pytest.raises(ValueError, match="API error"):
            await upload_photos(1, [b"fake_image_data"])


@pytest.mark.asyncio
async def test_list_albums():
    """Test listing Google Photos albums."""
    with patch("app.photos_service.get_photos_service") as mock_get_service:
        mock_get_service.return_value = {
            "base_url": "https://photoslibrary.googleapis.com/v1",
            "credentials": {"access_token": "ya29.test_access"},
        }

        albums = await list_albums(1)
        assert len(albums) == 1
        assert albums[0]["id"] == "album1"
        assert albums[0]["title"] == "Default Album"
