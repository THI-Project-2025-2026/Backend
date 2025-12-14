"""
Lobby Service - Device Linking and Session Management
Manages temporary lobbies for device linking, QR token generation, and device heartbeats.
"""

from fastapi import FastAPI, HTTPException, Depends, Body
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, ConfigDict
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, UTC
from typing import Optional, Dict, List, Any
from bson import ObjectId
import os
import secrets
import asyncio


# ============================================================================
# Settings & Configuration
# ============================================================================

class Settings:
    """Configuration from environment variables"""
    mongodb_url: str = os.getenv("MONGODB_URL", "mongodb://admin:admin123@mongodb:27017/")
    mongodb_db_name: str = os.getenv("MONGODB_DB_NAME", "lobbies")
    
    # TTL settings (seconds)
    qr_ttl_seconds: int = int(os.getenv("QR_TTL_SECONDS", "90"))
    device_ttl_seconds: int = int(os.getenv("DEVICE_TTL_SECONDS", "60"))
    lobby_ttl_seconds: int = int(os.getenv("LOBBY_TTL_SECONDS", "7200"))


settings = Settings()


# ============================================================================
# Pydantic Models (Request/Response)
# ============================================================================

class CreateLobbyRequest(BaseModel):
    """Request to create a new lobby"""
    host_device_id: str = Field(..., alias="hostDeviceId")
    
    model_config = ConfigDict(populate_by_name=True)


class CreateQRRequest(BaseModel):
    """Request to create a QR token"""
    requestor_device_id: str = Field(..., alias="requestorDeviceId")
    
    model_config = ConfigDict(populate_by_name=True)


class CreateQRResponse(BaseModel):
    """Response with QR token and join URL"""
    token: str
    join_url: str = Field(..., alias="joinUrl")
    
    model_config = ConfigDict(populate_by_name=True)


class JoinLobbyRequest(BaseModel):
    """Request to join a lobby"""
    token: str
    device_id: str = Field(..., alias="deviceId")
    user_agent: Optional[str] = Field(None, alias="userAgent")
    capabilities: Optional[Dict[str, Any]] = None
    
    model_config = ConfigDict(populate_by_name=True)


class DeviceRole(BaseModel):
    """Device role with separate user type and audio role"""
    user_type: str = Field(..., alias="userType")  # "host" or "guest"
    audio_role: str = Field(..., alias="audioRole")  # "speaker" or "mic"
    
    model_config = ConfigDict(populate_by_name=True)


class JoinLobbyResponse(BaseModel):
    """Response after joining a lobby"""
    lobby_id: str = Field(..., alias="lobbyId")
    role: DeviceRole
    
    model_config = ConfigDict(populate_by_name=True)


class HeartbeatRequest(BaseModel):
    """Request to update device heartbeat"""
    device_id: str = Field(..., alias="deviceId")
    
    model_config = ConfigDict(populate_by_name=True)


class HeartbeatResponse(BaseModel):
    """Response to heartbeat"""
    ok: bool


class SetRoleRequest(BaseModel):
    """Request to set a device's role"""
    requestor_device_id: str = Field(..., alias="requestorDeviceId")
    target_device_id: str = Field(..., alias="targetDeviceId")
    role: str
    
    model_config = ConfigDict(populate_by_name=True)


class SetSpeakerRequest(BaseModel):
    """Request to set a device as the speaker"""
    requestor_device_id: str = Field(..., alias="requestorDeviceId")
    target_device_id: str = Field(..., alias="targetDeviceId")
    
    model_config = ConfigDict(populate_by_name=True)


class CloseLobbyRequest(BaseModel):
    """Request to close a lobby"""
    requestor_device_id: str = Field(..., alias="requestorDeviceId")
    
    model_config = ConfigDict(populate_by_name=True)


class DeviceInfo(BaseModel):
    """Device information in lobby state"""
    device_id: str = Field(..., alias="deviceId")
    last_seen: datetime = Field(..., alias="lastSeen")
    user_agent: Optional[str] = Field(None, alias="userAgent")
    capabilities: Optional[Dict[str, Any]] = None
    role: DeviceRole
    
    model_config = ConfigDict(populate_by_name=True)


class LobbyState(BaseModel):
    """Complete lobby state"""
    lobby_id: str = Field(..., alias="lobbyId")
    host_device_id: str = Field(..., alias="hostDeviceId")
    status: str  # open|closed
    created_at: datetime = Field(..., alias="createdAt")
    closed_at: Optional[datetime] = Field(None, alias="closedAt")
    devices: List[DeviceInfo]
    
    model_config = ConfigDict(populate_by_name=True)


# ============================================================================
# MongoDB Models (Document structure)
# ============================================================================

class LobbyDocument(BaseModel):
    """MongoDB Lobby Document"""
    id: Optional[str] = Field(None, alias="_id")
    host_device_id: str
    status: str  # open|closed
    created_at: datetime
    closed_at: Optional[datetime] = None
    roles: Dict[str, Any] = Field(default_factory=dict)  # {deviceId: {user_type, audio_role} or "host"/"guest"/"speaker"}
    
    model_config = ConfigDict(populate_by_name=True)


class DeviceDocument(BaseModel):
    """MongoDB Device Document"""
    id: Optional[str] = Field(None, alias="_id")
    device_id: str
    lobby_id: str
    last_seen: datetime
    user_agent: Optional[str] = None
    capabilities: Optional[Dict[str, Any]] = None
    
    model_config = ConfigDict(populate_by_name=True)


# ============================================================================
# Global State & Dependencies
# ============================================================================

mongodb_client: Optional[AsyncIOMotorClient] = None
qr_tokens: Dict[str, Dict[str, Any]] = {}  # {token: {lobbyId, expiresAt}}
cleanup_task: Optional[asyncio.Task] = None


async def get_db() -> AsyncIOMotorDatabase:
    """Dependency to get MongoDB database instance"""
    if mongodb_client is None:
        raise HTTPException(status_code=500, detail="MongoDB connection not initialized")
    return mongodb_client[settings.mongodb_db_name]


# ============================================================================
# LobbyService - Business Logic
# ============================================================================

class LobbyService:
    """Service for managing lobbies and devices"""
    
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.lobbies_collection = db["lobbies"]
        self.devices_collection = db["devices"]
    
    async def create_lobby(self, host_device_id: str) -> str:
        """
        Create a new lobby.
        
        Args:
            host_device_id: The device ID of the host
            
        Returns:
            The created lobby ID
        """
        lobby_doc = LobbyDocument(
            host_device_id=host_device_id,
            status="open",
            created_at=datetime.now(UTC),
            roles={host_device_id: {"user_type": "host", "audio_role": "speaker"}}  # Host is speaker by default
        )
        
        result = await self.lobbies_collection.insert_one(lobby_doc.model_dump(by_alias=True, exclude_none=True))
        lobby_id = str(result.inserted_id)
        
        # Add host as a device in the lobby
        host_device_doc = DeviceDocument(
            device_id=host_device_id,
            lobby_id=lobby_id,
            last_seen=datetime.now(UTC)
        )
        await self.devices_collection.insert_one(host_device_doc.model_dump(by_alias=True, exclude_none=True))
        
        return lobby_id
    
    def create_qr_token(self, lobby_id: str) -> str:
        """
        Create a one-time QR token for joining a lobby.
        Token is stored in-memory with expiration.
        
        Args:
            lobby_id: The lobby ID to join
            
        Returns:
            Random token string
        """
        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(seconds=settings.qr_ttl_seconds)
        qr_tokens[token] = {
            "lobby_id": lobby_id,
            "expires_at": expires_at
        }
        return token
    
    async def validate_qr_token(self, token: str) -> str:
        """
        Validate a QR token and extract lobby ID.
        Token remains valid for 90 seconds, allowing multiple devices to join.
        
        Args:
            token: The QR token to validate
            
        Returns:
            The associated lobby ID
            
        Raises:
            HTTPException: If token is invalid or expired
        """
        if token not in qr_tokens:
            raise HTTPException(status_code=400, detail="Invalid or expired token")
        
        token_data = qr_tokens[token]
        if datetime.now(UTC) > token_data["expires_at"]:
            del qr_tokens[token]
            raise HTTPException(status_code=400, detail="Token expired")
        
        lobby_id = token_data["lobby_id"]
        # Token remains valid until expiration - allows multiple devices to join
        return lobby_id
    
    async def join_lobby(
        self, 
        token: str, 
        device_id: str, 
        user_agent: Optional[str] = None,
        capabilities: Optional[Dict[str, Any]] = None
    ) -> str:
        """
        Join a lobby with a QR token.
        
        Args:
            token: QR token for authorization
            device_id: Device joining the lobby
            user_agent: Device user agent
            capabilities: Device capabilities dict
            
        Returns:
            The lobby ID
            
        Raises:
            HTTPException: If token invalid, lobby not found, or closed
        """
        # Validate token
        lobby_id = await self.validate_qr_token(token)
        
        # Check lobby exists and is open
        lobby = await self.lobbies_collection.find_one({"_id": ObjectId(lobby_id)})
        if not lobby:
            raise HTTPException(status_code=404, detail="Lobby not found")
        
        if lobby.get("status") == "closed":
            raise HTTPException(status_code=409, detail="Lobby is closed")
        
        # Add device to lobby (as guest with mic by default)
        await self.lobbies_collection.update_one(
            {"_id": ObjectId(lobby_id)},
            {"$set": {f"roles.{device_id}": {"user_type": "guest", "audio_role": "mic"}}}
        )
        
        # Create device document
        device_doc = DeviceDocument(
            device_id=device_id,
            lobby_id=lobby_id,
            last_seen=datetime.now(UTC),
            user_agent=user_agent,
            capabilities=capabilities
        )
        await self.devices_collection.insert_one(device_doc.model_dump(by_alias=True, exclude_none=True))
        
        # Cleanup stale devices
        await self.cleanup_stale_devices(lobby_id)
        
        return lobby_id
    
    async def update_device_heartbeat(self, device_id: str) -> None:
        """
        Update device heartbeat and refresh last_seen timestamp.
        Also triggers cleanup of stale devices.
        
        Args:
            device_id: The device ID
            
        Raises:
            HTTPException: If device not found
        """
        result = await self.devices_collection.update_one(
            {"device_id": device_id},
            {"$set": {"last_seen": datetime.now(UTC)}}
        )
        
        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Device not found in any lobby")
        
        # Get lobby ID to cleanup
        device = await self.devices_collection.find_one({"device_id": device_id})
        if device:
            await self.cleanup_stale_devices(device["lobby_id"])
    
    async def cleanup_stale_devices(self, lobby_id: str) -> None:
        """
        Remove devices whose last_seen exceeds TTL.
        Also removes their role mappings.
        
        Args:
            lobby_id: The lobby to clean
        """
        cutoff_time = datetime.now(UTC) - timedelta(seconds=settings.device_ttl_seconds)
        
        # Find stale devices
        stale_devices = await self.devices_collection.find(
            {"lobby_id": lobby_id, "last_seen": {"$lt": cutoff_time}}
        ).to_list(None)
        
        for device in stale_devices:
            device_id = device["device_id"]
            
            # Remove device document
            await self.devices_collection.delete_one({"_id": device["_id"]})
            
            # Remove role mapping
            await self.lobbies_collection.update_one(
                {"_id": ObjectId(lobby_id)},
                {"$unset": {f"roles.{device_id}": ""}}
            )
    
    async def set_device_role(
        self, 
        lobby_id: str, 
        requestor_device_id: str, 
        target_device_id: str, 
        user_type: Optional[str] = None,
        audio_role: Optional[str] = None
    ) -> None:
        """
        Set a device's role components in the lobby (host-only).
        Can update user_type and/or audio_role independently.
        
        Args:
            lobby_id: The lobby ID
            requestor_device_id: Device requesting the change (must be host)
            target_device_id: Device whose role to change
            user_type: New user type ("host" or "guest"), or None to keep existing
            audio_role: New audio role ("speaker" or "mic"), or None to keep existing
            
        Raises:
            HTTPException: If not host, lobby not found, or device not in lobby
        """
        # Verify lobby exists
        lobby = await self.lobbies_collection.find_one({"_id": ObjectId(lobby_id)})
        if not lobby:
            raise HTTPException(status_code=404, detail="Lobby not found")
        
        # Verify requestor is host
        requestor_role = lobby.get("roles", {}).get(requestor_device_id, {})
        if isinstance(requestor_role, dict):
            requestor_user_type = requestor_role.get("user_type")
        else:
            requestor_user_type = requestor_role  # Backward compat with old format
        
        if requestor_user_type != "host":
            raise HTTPException(status_code=403, detail="Only host can change roles")
        
        # Verify target device is in lobby
        device = await self.devices_collection.find_one(
            {"lobby_id": lobby_id, "device_id": target_device_id}
        )
        if not device:
            raise HTTPException(status_code=404, detail="Device not in lobby")
        
        # Get current role
        current_role = lobby.get("roles", {}).get(target_device_id, {})
        if isinstance(current_role, dict):
            current_user_type = current_role.get("user_type", "guest")
            current_audio_role = current_role.get("audio_role", "mic")
        else:
            # Backward compat: convert old string format
            current_user_type = "host" if current_role == "host" else "guest"
            current_audio_role = "speaker" if current_role == "speaker" else "mic"
        
        # Update only specified fields
        new_role = {
            "user_type": user_type if user_type else current_user_type,
            "audio_role": audio_role if audio_role else current_audio_role
        }
        
        # Update role
        await self.lobbies_collection.update_one(
            {"_id": ObjectId(lobby_id)},
            {"$set": {f"roles.{target_device_id}": new_role}}
        )
    
    async def set_speaker(self, lobby_id: str, requestor_device_id: str, target_device_id: str) -> None:
        """
        Set a device as the speaker (single speaker only).
        All other non-speaker devices become "mic".
        Host can also be a speaker.
        Host-only operation.
        
        Args:
            lobby_id: The lobby
            requestor_device_id: Device requesting (must be host)
            target_device_id: Device to make speaker
            
        Raises:
            HTTPException: If not host, lobby/device not found
        """
        # Verify lobby exists
        lobby = await self.lobbies_collection.find_one({"_id": ObjectId(lobby_id)})
        if not lobby:
            raise HTTPException(status_code=404, detail="Lobby not found")
        
        # Verify requestor is host
        requestor_role = lobby.get("roles", {}).get(requestor_device_id, {})
        if isinstance(requestor_role, dict):
            requestor_user_type = requestor_role.get("user_type")
        else:
            requestor_user_type = requestor_role  # Backward compat
        
        if requestor_user_type != "host":
            raise HTTPException(status_code=403, detail="Only host can set speaker")
        
        # Verify target device is in lobby
        device = await self.devices_collection.find_one(
            {"lobby_id": lobby_id, "device_id": target_device_id}
        )
        if not device:
            raise HTTPException(status_code=404, detail="Device not in lobby")
        
        # Build new roles: target becomes "speaker", others become "mic"
        current_roles = lobby.get("roles", {})
        new_roles = {}
        
        for device_id, role_data in current_roles.items():
            # Handle both old string format and new nested format
            if isinstance(role_data, dict):
                current_user_type = role_data.get("user_type", "guest")
                current_audio_role = role_data.get("audio_role", "mic")
            else:
                # Backward compat: convert old format
                current_user_type = "host" if role_data == "host" else "guest"
                current_audio_role = "speaker" if role_data == "speaker" else "mic"
            
            if device_id == target_device_id:
                # Target becomes speaker, keep user_type
                new_roles[device_id] = {"user_type": current_user_type, "audio_role": "speaker"}
            else:
                # Others become mic, keep user_type
                new_roles[device_id] = {"user_type": current_user_type, "audio_role": "mic"}
        
        # Update roles
        await self.lobbies_collection.update_one(
            {"_id": ObjectId(lobby_id)},
            {"$set": {"roles": new_roles}}
        )
    
    async def close_lobby(self, lobby_id: str, requestor_device_id: str) -> None:
        """
        Close a lobby (soft-delete, mark as closed).
        Host-only operation.
        
        Args:
            lobby_id: The lobby to close
            requestor_device_id: Device requesting closure (must be host)
            
        Raises:
            HTTPException: If not host or lobby not found
        """
        # Verify lobby exists
        lobby = await self.lobbies_collection.find_one({"_id": ObjectId(lobby_id)})
        if not lobby:
            raise HTTPException(status_code=404, detail="Lobby not found")
        
        # Verify requestor is host (support both old string format and new nested format)
        role_data = lobby.get("roles", {}).get(requestor_device_id)
        is_host = False
        if isinstance(role_data, dict):
            is_host = role_data.get("user_type") == "host"
        else:
            is_host = role_data == "host"
        
        if not is_host:
            raise HTTPException(status_code=403, detail="Only host can close lobby")
        
        # Mark as closed
        await self.lobbies_collection.update_one(
            {"_id": ObjectId(lobby_id)},
            {"$set": {"status": "closed", "closed_at": datetime.now(UTC)}}
        )
    
    async def get_lobby_state(self, lobby_id: str) -> LobbyState:
        """
        Get complete lobby state (meta + devices + roles).
        
        Args:
            lobby_id: The lobby to query
            
        Returns:
            Complete lobby state
            
        Raises:
            HTTPException: If lobby not found
        """
        # Get lobby document
        lobby = await self.lobbies_collection.find_one({"_id": ObjectId(lobby_id)})
        if not lobby:
            raise HTTPException(status_code=404, detail="Lobby not found")
        
        # Get all devices in lobby
        devices_cursor = self.devices_collection.find({"lobby_id": lobby_id})
        devices_raw = await devices_cursor.to_list(None)
        
        # Build device list with roles
        devices = []
        roles = lobby.get("roles", {})
        for device in devices_raw:
            device_id = device["device_id"]
            role_data = roles.get(device_id, {"user_type": "guest", "audio_role": "mic"})
            
            # Handle both old string format and new nested format
            if isinstance(role_data, dict):
                role_obj = DeviceRole(
                    user_type=role_data.get("user_type", "guest"),
                    audio_role=role_data.get("audio_role", "mic")
                )
            else:
                # Backward compat: convert old format
                user_type = "host" if role_data == "host" else "guest"
                audio_role = "speaker" if role_data == "speaker" else "mic"
                role_obj = DeviceRole(user_type=user_type, audio_role=audio_role)
            
            devices.append(DeviceInfo(
                device_id=device_id,
                last_seen=device["last_seen"],
                user_agent=device.get("user_agent"),
                capabilities=device.get("capabilities"),
                role=role_obj
            ))
        
        return LobbyState(
            lobby_id=str(lobby["_id"]),
            host_device_id=lobby["host_device_id"],
            status=lobby["status"],
            created_at=lobby["created_at"],
            closed_at=lobby.get("closed_at"),
            devices=devices
        )


# ============================================================================
# Background Tasks
# ============================================================================

async def cleanup_expired_qr_tokens_task():
    """
    Background task that periodically removes expired QR tokens.
    Runs every 120 seconds.
    """
    while True:
        try:
            await asyncio.sleep(120)
            now = datetime.now(UTC)
            expired = [token for token, data in qr_tokens.items() 
                      if now > data.get("expires_at")]
            for token in expired:
                del qr_tokens[token]
        except Exception as e:
            print(f"Error in QR token cleanup task: {e}")


# ============================================================================
# FastAPI Lifespan
# ============================================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI lifespan context manager for startup/shutdown"""
    global mongodb_client, cleanup_task
    
    # Startup
    try:
        mongodb_client = AsyncIOMotorClient(settings.mongodb_url)
        db = mongodb_client[settings.mongodb_db_name]
        
        # Create collections and indexes
        await db.lobbies.create_index("host_device_id")
        await db.lobbies.create_index("status")
        await db.lobbies.create_index("created_at")
        
        await db.devices.create_index("lobby_id")
        await db.devices.create_index("device_id")
        await db.devices.create_index("last_seen")
        
        print("MongoDB connected and indexes created")
        
        # Start cleanup task
        cleanup_task = asyncio.create_task(cleanup_expired_qr_tokens_task())
        print("QR token cleanup task started")
        
    except Exception as e:
        print(f"Error during startup: {e}")
        raise
    
    yield
    
    # Shutdown
    if cleanup_task:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
    
    if mongodb_client:
        mongodb_client.close()
        print("MongoDB connection closed")


# ============================================================================
# FastAPI App
# ============================================================================

# Create FastAPI app with lifespan
app = FastAPI(
    lifespan=lifespan,
    title="Lobby Service",
    version="1.0.0",
    description="Device linking and lobby management service"
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================================
# Health & Status Endpoints
# ============================================================================

@app.get("/")
async def root():
    """Root endpoint"""
    return {"message": "Lobby Service", "status": "running"}


@app.get("/health")
async def health():
    """Health check endpoint"""
    return {"status": "healthy"}


# ============================================================================
# Lobby Endpoints
# ============================================================================

@app.post("/create", response_model=Dict[str, str])
async def create_lobby(
    request: CreateLobbyRequest,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Create a new lobby.
    
    Body:
    ```json
    {
      "hostDeviceId": "device-uuid"
    }
    ```
    
    Returns:
    ```json
    {
      "lobbyId": "mongodb-object-id"
    }
    ```
    """
    service = LobbyService(db)
    lobby_id = await service.create_lobby(request.host_device_id)
    return {"lobbyId": lobby_id}


@app.post("/{lobby_id}/qr", response_model=CreateQRResponse)
async def create_qr(
    lobby_id: str,
    request: CreateQRRequest,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Generate a QR token for joining the lobby (host-only).
    
    Parameters:
    - lobby_id: The lobby ID from URL path
    
    Body:
    ```json
    {
      "requestorDeviceId": "device-uuid"
    }
    ```
    
    Returns:
    ```json
    {
      "token": "base64-encoded-token",
      "joinUrl": "http://..."
    }
    ```
    """
    service = LobbyService(db)
    
    # Verify host
    lobby = await db.lobbies.find_one({"_id": ObjectId(lobby_id)})
    if not lobby:
        raise HTTPException(status_code=404, detail="Lobby not found")
    
    # Check if requestor is host (support both old string format and new nested format)
    role_data = lobby.get("roles", {}).get(request.requestor_device_id)
    is_host = False
    if isinstance(role_data, dict):
        is_host = role_data.get("user_type") == "host"
    else:
        is_host = role_data == "host"
    
    if not is_host:
        raise HTTPException(status_code=403, detail="Only host can generate QR codes")
    
    # Create token
    token = service.create_qr_token(lobby_id)
    join_url = f"/lobby/join?token={token}"  # Frontend will construct full URL
    
    return CreateQRResponse(token=token, join_url=join_url)


@app.post("/join", response_model=JoinLobbyResponse)
async def join_lobby(
    request: JoinLobbyRequest,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Join a lobby with a QR token.
    
    Body:
    ```json
    {
      "token": "base64-encoded-token",
      "deviceId": "device-uuid",
      "userAgent": "optional-user-agent",
      "capabilities": {"optional": "dict"}
    }
    ```
    
    Returns:
    ```json
    {
      "lobbyId": "mongodb-object-id",
      "role": {"userType": "guest", "audioRole": "mic"}
    }
    ```
    """
    service = LobbyService(db)
    lobby_id = await service.join_lobby(
        request.token,
        request.device_id,
        request.user_agent,
        request.capabilities
    )
    
    # Fetch the device's role from the lobby
    lobbies_collection = db["lobbies"]
    lobby = await lobbies_collection.find_one({"_id": ObjectId(lobby_id)})
    role_data = lobby.get("roles", {}).get(request.device_id, {})
    
    # Create DeviceRole from the stored data
    device_role = DeviceRole(
        user_type=role_data.get("user_type", "guest"),
        audio_role=role_data.get("audio_role", "mic")
    )
    
    return JoinLobbyResponse(lobbyId=lobby_id, role=device_role)


@app.post("/heartbeat", response_model=HeartbeatResponse)
async def heartbeat(
    request: HeartbeatRequest,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Update device heartbeat and refresh TTL.
    
    Body:
    ```json
    {
      "deviceId": "device-uuid"
    }
    ```
    
    Returns:
    ```json
    {
      "ok": true
    }
    ```
    """
    service = LobbyService(db)
    await service.update_device_heartbeat(request.device_id)
    return HeartbeatResponse(ok=True)


@app.post("/{lobby_id}/role")
async def set_role(
    lobby_id: str,
    request: SetRoleRequest,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Set a device's role in the lobby (host-only).
    
    Parameters:
    - lobby_id: The lobby ID from URL path
    
    Body:
    ```json
    {
      "requestorDeviceId": "host-device-uuid",
      "targetDeviceId": "device-to-modify-uuid",
      "role": "guest|observer"
    }
    ```
    
    Returns:
    ```json
    {
      "ok": true
    }
    ```
    """
    service = LobbyService(db)
    await service.set_device_role(
        lobby_id,
        request.requestor_device_id,
        request.target_device_id,
        request.role
    )
    return {"ok": True}


@app.post("/{lobby_id}/speaker")
async def set_speaker(
    lobby_id: str,
    request: SetSpeakerRequest,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Set a device as the speaker (single speaker only).
    All other non-host devices automatically become "mic".
    Host-only operation.
    
    Parameters:
    - lobby_id: The lobby ID from URL path
    
    Body:
    ```json
    {
      "requestorDeviceId": "host-device-uuid",
      "targetDeviceId": "device-to-make-speaker-uuid"
    }
    ```
    
    Returns:
    ```json
    {
      "ok": true
    }
    ```
    
    Behavior:
    - Target device becomes "speaker"
    - All other devices (except host) become "mic"
    - Host always stays "host"
    """
    service = LobbyService(db)
    await service.set_speaker(
        lobby_id,
        request.requestor_device_id,
        request.target_device_id
    )
    return {"ok": True}


@app.post("/{lobby_id}/close")
async def close_lobby(
    lobby_id: str,
    request: CloseLobbyRequest,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Close a lobby (host-only, soft-delete).
    
    Parameters:
    - lobby_id: The lobby ID from URL path
    
    Body:
    ```json
    {
      "requestorDeviceId": "host-device-uuid"
    }
    ```
    
    Returns:
    ```json
    {
      "ok": true
    }
    ```
    """
    service = LobbyService(db)
    await service.close_lobby(lobby_id, request.requestor_device_id)
    return {"ok": True}


@app.get("/{lobby_id}/state", response_model=LobbyState)
async def get_state(
    lobby_id: str,
    db: AsyncIOMotorDatabase = Depends(get_db)
):
    """
    Get complete lobby state (meta + devices + roles).
    
    Parameters:
    - lobby_id: The lobby ID from URL path
    
    Returns:
    ```json
    {
      "lobbyId": "mongodb-object-id",
      "hostDeviceId": "device-uuid",
      "status": "open|closed",
      "createdAt": "2024-12-13T10:00:00",
      "closedAt": null,
      "devices": [
        {
          "deviceId": "device-uuid",
          "lastSeen": "2024-12-13T10:00:30",
          "userAgent": "optional",
          "capabilities": {},
          "role": "host"
        }
      ]
    }
    ```
    """
    service = LobbyService(db)
    return await service.get_lobby_state(lobby_id)
