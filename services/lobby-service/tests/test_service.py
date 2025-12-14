"""
Tests for LobbyService business logic
"""

import pytest
from datetime import datetime, timedelta, timezone
from bson import ObjectId
from fastapi import HTTPException
from main import LobbyService, DeviceDocument


class TestCreateLobby:
    """Test lobby creation"""
    
    @pytest.mark.asyncio
    async def test_create_lobby_success(self, lobby_service, device_id_1):
        """Test creating a lobby successfully"""
        lobby_id = await lobby_service.create_lobby(device_id_1)
        
        assert lobby_id is not None
        assert isinstance(lobby_id, str)
        
        # Verify lobby was created in DB
        lobby = await lobby_service.lobbies_collection.find_one(
            {"_id": ObjectId(lobby_id)}
        )
        assert lobby is not None
        assert lobby["host_device_id"] == device_id_1
        assert lobby["status"] == "open"
        assert isinstance(lobby["roles"][device_id_1], dict)
        assert lobby["roles"][device_id_1]["user_type"] == "host"
        assert lobby["roles"][device_id_1]["audio_role"] == "speaker"


class TestQRTokenManagement:
    """Test QR token creation and validation"""
    
    def test_create_qr_token(self, lobby_service):
        """Test creating a QR token"""
        lobby_id = "lobby-001"
        token = lobby_service.create_qr_token(lobby_id)
        
        assert token is not None
        assert isinstance(token, str)
        assert len(token) > 20
    
    def test_qr_token_stored_in_memory(self, lobby_service):
        """Test QR token is stored in in-memory dict"""
        from main import qr_tokens
        
        lobby_id = "lobby-001"
        token = lobby_service.create_qr_token(lobby_id)
        
        assert token in qr_tokens
        assert qr_tokens[token]["lobby_id"] == lobby_id
        assert "expires_at" in qr_tokens[token]
    
    @pytest.mark.asyncio
    async def test_validate_qr_token_success(self, lobby_service):
        """Test validating a valid QR token"""
        lobby_id = "lobby-001"
        token = lobby_service.create_qr_token(lobby_id)
        
        validated_lobby_id = await lobby_service.validate_qr_token(token)
        assert validated_lobby_id == lobby_id
    
    @pytest.mark.asyncio
    async def test_validate_qr_token_remains_valid(self, lobby_service):
        """Test QR token remains valid for multiple uses within TTL window"""
        from main import qr_tokens
        
        lobby_id = "lobby-001"
        token = lobby_service.create_qr_token(lobby_id)
        
        # First validation succeeds
        result1 = await lobby_service.validate_qr_token(token)
        assert result1 == lobby_id
        
        # Token still exists after validation (reusable)
        assert token in qr_tokens
        
        # Second validation with same token succeeds
        result2 = await lobby_service.validate_qr_token(token)
        assert result2 == lobby_id
        
        # Token still exists
        assert token in qr_tokens
    
    @pytest.mark.asyncio
    async def test_validate_invalid_qr_token(self, lobby_service):
        """Test validating invalid token raises error"""
        with pytest.raises(HTTPException) as exc_info:
            await lobby_service.validate_qr_token("invalid-token")
        
        assert exc_info.value.status_code == 400
    
    @pytest.mark.asyncio
    async def test_validate_expired_qr_token(self, lobby_service):
        """Test validating expired token raises error"""
        from main import qr_tokens
        
        lobby_id = "lobby-001"
        token = lobby_service.create_qr_token(lobby_id)
        
        # Manually expire the token
        from datetime import timezone
        qr_tokens[token]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        
        with pytest.raises(HTTPException) as exc_info:
            await lobby_service.validate_qr_token(token)
        
        assert exc_info.value.status_code == 400


class TestJoinLobby:
    """Test joining a lobby"""
    
    @pytest.mark.asyncio
    async def test_join_lobby_success(
        self, lobby_service, device_id_1, device_id_2, user_agent, capabilities
    ):
        """Test joining a lobby successfully"""
        # Create lobby
        lobby_id = await lobby_service.create_lobby(device_id_1)
        
        # Create QR token
        token = lobby_service.create_qr_token(lobby_id)
        
        # Join lobby
        joined_lobby_id = await lobby_service.join_lobby(
            token, device_id_2, user_agent, capabilities
        )
        
        assert joined_lobby_id == lobby_id
        
        # Verify device was added to lobby
        lobby = await lobby_service.lobbies_collection.find_one(
            {"_id": ObjectId(lobby_id)}
        )
        assert device_id_2 in lobby["roles"]
        assert isinstance(lobby["roles"][device_id_2], dict)
        assert lobby["roles"][device_id_2]["user_type"] == "guest"
        assert lobby["roles"][device_id_2]["audio_role"] == "mic"
        
        # Verify device document was created
        device = await lobby_service.devices_collection.find_one(
            {"device_id": device_id_2}
        )
        assert device is not None
        assert device["lobby_id"] == lobby_id
        assert device["user_agent"] == user_agent
        assert device["capabilities"] == capabilities
    
    @pytest.mark.asyncio
    async def test_join_closed_lobby_fails(
        self, lobby_service, device_id_1, device_id_2
    ):
        """Test joining a closed lobby raises error"""
        # Create lobby and manually mark as closed
        lobby_id = await lobby_service.create_lobby(device_id_1)
        await lobby_service.lobbies_collection.update_one(
            {"_id": ObjectId(lobby_id)},
            {"$set": {"status": "closed"}}
        )
        
        # Try to join
        token = lobby_service.create_qr_token(lobby_id)
        
        with pytest.raises(HTTPException) as exc_info:
            await lobby_service.join_lobby(token, device_id_2)
        
        assert exc_info.value.status_code == 409


class TestDeviceHeartbeat:
    """Test device heartbeat updates"""
    
    @pytest.mark.asyncio
    async def test_update_device_heartbeat_success(
        self, lobby_service, device_id_1, device_id_2
    ):
        """Test updating device heartbeat"""
        # Create lobby and add device
        lobby_id = await lobby_service.create_lobby(device_id_1)
        token = lobby_service.create_qr_token(lobby_id)
        await lobby_service.join_lobby(token, device_id_2)
        
        # Update heartbeat
        old_device = await lobby_service.devices_collection.find_one(
            {"device_id": device_id_2}
        )
        old_time = old_device["last_seen"]
        
        # Wait a bit and update
        import asyncio
        await asyncio.sleep(0.1)
        await lobby_service.update_device_heartbeat(device_id_2)
        
        # Verify last_seen was updated
        new_device = await lobby_service.devices_collection.find_one(
            {"device_id": device_id_2}
        )
        assert new_device["last_seen"] > old_time
    
    @pytest.mark.asyncio
    async def test_update_nonexistent_device_fails(self, lobby_service):
        """Test updating nonexistent device raises error"""
        with pytest.raises(HTTPException) as exc_info:
            await lobby_service.update_device_heartbeat("nonexistent-device")
        
        assert exc_info.value.status_code == 404


class TestCleanupStaleDevices:
    """Test cleanup of stale devices"""
    
    @pytest.mark.asyncio
    async def test_cleanup_removes_stale_devices(
        self, lobby_service, mock_db, device_id_1, device_id_2, device_id_3
    ):
        """Test that stale devices are removed"""
        # Create lobby
        lobby_id = await lobby_service.create_lobby(device_id_1)
        
        # Manually add devices with stale timestamps
        cutoff_time = datetime.now(timezone.utc) - timedelta(seconds=120)
        
        device2_doc = DeviceDocument(
            device_id=device_id_2,
            lobby_id=lobby_id,
            last_seen=cutoff_time
        )
        device3_doc = DeviceDocument(
            device_id=device_id_3,
            lobby_id=lobby_id,
            last_seen=datetime.now(timezone.utc)
        )
        
        await mock_db.devices.insert_many([
            device2_doc.model_dump(by_alias=True, exclude_none=True),
            device3_doc.model_dump(by_alias=True, exclude_none=True)
        ])
        
        # Add roles
        await mock_db.lobbies.update_one(
            {"_id": ObjectId(lobby_id)},
            {"$set": {f"roles.{device_id_2}": "guest", f"roles.{device_id_3}": "guest"}}
        )
        
        # Cleanup
        await lobby_service.cleanup_stale_devices(lobby_id)
        
        # Verify stale device removed, recent device remains
        devices = await mock_db.devices.find({"lobby_id": lobby_id}).to_list(None)
        device_ids = [d["device_id"] for d in devices]
        
        assert device_id_2 not in device_ids
        assert device_id_3 in device_ids
        
        # Verify role was removed
        lobby = await mock_db.lobbies.find_one({"_id": ObjectId(lobby_id)})
        assert device_id_2 not in lobby["roles"]
        assert device_id_3 in lobby["roles"]


class TestSetDeviceRole:
    """Test setting device roles"""
    
    @pytest.mark.asyncio
    async def test_set_role_as_host_success(
        self, lobby_service, device_id_1, device_id_2
    ):
        """Test host can change device role"""
        # Setup
        lobby_id = await lobby_service.create_lobby(device_id_1)
        token = lobby_service.create_qr_token(lobby_id)
        await lobby_service.join_lobby(token, device_id_2)
        
        # Change role
        await lobby_service.set_device_role(lobby_id, device_id_1, device_id_2, user_type="observer")
        
        # Verify role changed
        lobby = await lobby_service.lobbies_collection.find_one(
            {"_id": ObjectId(lobby_id)}
        )
        assert isinstance(lobby["roles"][device_id_2], dict)
        assert lobby["roles"][device_id_2]["user_type"] == "observer"
        assert lobby["roles"][device_id_2]["audio_role"] == "mic"
    
    @pytest.mark.asyncio
    async def test_set_role_as_non_host_fails(
        self, lobby_service, device_id_1, device_id_2, device_id_3
    ):
        """Test non-host cannot change roles"""
        # Setup
        lobby_id = await lobby_service.create_lobby(device_id_1)
        token = lobby_service.create_qr_token(lobby_id)
        await lobby_service.join_lobby(token, device_id_2)
        
        # Try to change role as non-host
        with pytest.raises(HTTPException) as exc_info:
            await lobby_service.set_device_role(lobby_id, device_id_2, device_id_3, "observer")
        
        assert exc_info.value.status_code == 403


class TestCloseLobby:
    """Test closing a lobby"""
    
    @pytest.mark.asyncio
    async def test_close_lobby_as_host_success(self, lobby_service, device_id_1):
        """Test host can close lobby"""
        lobby_id = await lobby_service.create_lobby(device_id_1)
        
        # Verify role is in nested format
        lobby = await lobby_service.lobbies_collection.find_one(
            {"_id": ObjectId(lobby_id)}
        )
        assert isinstance(lobby["roles"][device_id_1], dict)
        assert lobby["roles"][device_id_1]["user_type"] == "host"
        
        await lobby_service.close_lobby(lobby_id, device_id_1)
        
        # Verify status changed
        lobby = await lobby_service.lobbies_collection.find_one(
            {"_id": ObjectId(lobby_id)}
        )
        assert lobby["status"] == "closed"
        assert lobby.get("closed_at") is not None
    
    @pytest.mark.asyncio
    async def test_close_lobby_as_non_host_fails(
        self, lobby_service, device_id_1, device_id_2
    ):
        """Test non-host cannot close lobby"""
        lobby_id = await lobby_service.create_lobby(device_id_1)
        token = lobby_service.create_qr_token(lobby_id)
        await lobby_service.join_lobby(token, device_id_2)
        
        with pytest.raises(HTTPException) as exc_info:
            await lobby_service.close_lobby(lobby_id, device_id_2)
        
        assert exc_info.value.status_code == 403


class TestGetLobbyState:
    """Test getting lobby state"""
    
    @pytest.mark.asyncio
    async def test_get_state_success(
        self, lobby_service, device_id_1, device_id_2, user_agent, capabilities
    ):
        """Test getting complete lobby state"""
        # Setup
        lobby_id = await lobby_service.create_lobby(device_id_1)
        token = lobby_service.create_qr_token(lobby_id)
        await lobby_service.join_lobby(token, device_id_2, user_agent, capabilities)
        
        # Get state
        state = await lobby_service.get_lobby_state(lobby_id)
        
        assert state.lobby_id == lobby_id
        assert state.host_device_id == device_id_1
        assert state.status == "open"
        assert state.closed_at is None
        
        # Check devices
        assert len(state.devices) == 2
        device_ids = {d.device_id for d in state.devices}
        assert device_id_1 in device_ids
        assert device_id_2 in device_ids
        
        # Check roles
        roles_by_id = {d.device_id: d.role for d in state.devices}
        assert roles_by_id[device_id_1].user_type == "host"
        assert roles_by_id[device_id_1].audio_role == "speaker"
        assert roles_by_id[device_id_2].user_type == "guest"
        assert roles_by_id[device_id_2].audio_role == "mic"
    
    @pytest.mark.asyncio
    async def test_get_state_nonexistent_lobby_fails(self, lobby_service):
        """Test getting state of nonexistent lobby raises error"""
        with pytest.raises(HTTPException) as exc_info:
            await lobby_service.get_lobby_state("000000000000000000000000")
        
        assert exc_info.value.status_code == 404
