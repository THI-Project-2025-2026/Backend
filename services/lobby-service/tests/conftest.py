"""
Pytest configuration and shared fixtures for lobby-service tests
"""

import pytest
import pytest_asyncio
import os
from datetime import datetime, timedelta
from typing import AsyncGenerator
from mongomock import MongoClient
from unittest.mock import AsyncMock, MagicMock


# ============================================================================
# Environment Setup
# ============================================================================

@pytest.fixture(scope="session", autouse=True)
def setup_test_env():
    """Set up test environment variables"""
    os.environ["MONGODB_URL"] = "mongodb://test:test@localhost:27017/"
    os.environ["MONGODB_DB_NAME"] = "test_lobbies"
    os.environ["QR_TTL_SECONDS"] = "90"
    os.environ["DEVICE_TTL_SECONDS"] = "60"
    os.environ["LOBBY_TTL_SECONDS"] = "7200"


# ============================================================================
# Mock Database Fixtures
# ============================================================================

@pytest_asyncio.fixture
async def mock_db() -> AsyncGenerator:
    """
    Create a mock MongoDB database for testing.
    Uses mongomock for synchronous mock MongoDB with async wrapper.
    """
    # Create a synchronous mongomock client
    sync_client = MongoClient()
    sync_db = sync_client["test_lobbies"]
    
    # Create indexes
    sync_db.lobbies.create_index("host_device_id")
    sync_db.lobbies.create_index("status")
    sync_db.lobbies.create_index("created_at")
    
    sync_db.devices.create_index("lobby_id")
    sync_db.devices.create_index("device_id")
    sync_db.devices.create_index("last_seen")
    
    # Wrap with async methods using AsyncMock where needed
    class AsyncMockDB:
        def __init__(self, db):
            self._db = db
            self.lobbies = AsyncMockCollection(db.lobbies)
            self.devices = AsyncMockCollection(db.devices)
        
        def __getitem__(self, name):
            """Allow db["collection_name"] access"""
            if name == "lobbies":
                return self.lobbies
            elif name == "devices":
                return self.devices
            return AsyncMockCollection(self._db[name])
        
        async def drop_collection(self, name):
            self._db.drop_collection(name)
    
    class AsyncMockCollection:
        def __init__(self, collection):
            self._collection = collection
        
        async def insert_one(self, doc):
            result = self._collection.insert_one(doc)
            return result
        
        async def insert_many(self, docs):
            result = self._collection.insert_many(docs)
            return result
        
        async def find_one(self, query):
            return self._collection.find_one(query)
        
        async def update_one(self, query, update):
            return self._collection.update_one(query, update)
        
        async def delete_one(self, query):
            return self._collection.delete_one(query)
        
        def find(self, query):
            cursor = self._collection.find(query)
            return AsyncMockCursor(cursor)
        
        async def create_index(self, index):
            return self._collection.create_index(index)
        
        async def drop(self):
            return self._collection.drop()
        
        async def count_documents(self, query):
            return self._collection.count_documents(query)
    
    class AsyncMockCursor:
        def __init__(self, cursor):
            self._cursor = cursor
        
        async def to_list(self, length):
            return list(self._cursor)
    
    db = AsyncMockDB(sync_db)
    yield db
    
    # Cleanup
    await db.drop_collection("lobbies")
    await db.drop_collection("devices")


# ============================================================================
# Test Data Fixtures
# ============================================================================

@pytest.fixture
def device_id_1() -> str:
    """First test device ID"""
    return "device-uuid-001"


@pytest.fixture
def device_id_2() -> str:
    """Second test device ID"""
    return "device-uuid-002"


@pytest.fixture
def device_id_3() -> str:
    """Third test device ID"""
    return "device-uuid-003"


@pytest.fixture
def user_agent() -> str:
    """Test user agent"""
    return "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


@pytest.fixture
def capabilities() -> dict:
    """Test device capabilities"""
    return {
        "touch": True,
        "accelerometer": True,
        "screen_width": 1920,
        "screen_height": 1080
    }


@pytest.fixture
def now() -> datetime:
    """Current datetime"""
    return datetime.utcnow()


@pytest.fixture
def past_time(now) -> datetime:
    """Datetime in the past (beyond TTL)"""
    return now - timedelta(seconds=120)


# ============================================================================
# Service Fixtures
# ============================================================================

@pytest_asyncio.fixture
async def lobby_service(mock_db):
    """Create LobbyService instance with mock DB"""
    from main import LobbyService
    return LobbyService(mock_db)


# ============================================================================
# FastAPI Test Client
# ============================================================================

@pytest_asyncio.fixture
async def client(mock_db):
    """
    Create FastAPI test client with mock database.
    Replaces the real MongoDB with mock DB via dependency override.
    """
    from fastapi.testclient import TestClient
    from main import app, get_db
    
    # Override the get_db dependency
    app.dependency_overrides[get_db] = lambda: mock_db
    
    client = TestClient(app)
    yield client
    
    # Cleanup
    app.dependency_overrides.clear()
