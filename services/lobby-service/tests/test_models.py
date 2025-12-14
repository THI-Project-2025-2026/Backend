"""
Tests for Pydantic models (validation, serialization)
"""

import pytest
from datetime import datetime, timedelta, timezone
from pydantic import ValidationError
from main import (
    CreateLobbyRequest, CreateQRRequest, JoinLobbyRequest,
    HeartbeatRequest, SetRoleRequest, CloseLobbyRequest,
    DeviceInfo, LobbyState, LobbyDocument, DeviceDocument, DeviceRole
)


class TestCreateLobbyRequest:
    """Test CreateLobbyRequest model"""
    
    def test_valid_request(self):
        """Test valid lobby creation request"""
        req = CreateLobbyRequest(hostDeviceId="device-001")
        assert req.host_device_id == "device-001"
    
    def test_missing_required_field(self):
        """Test missing required field raises validation error"""
        with pytest.raises(ValidationError):
            CreateLobbyRequest()
    
    def test_snake_case_alias(self):
        """Test camelCase alias works"""
        req = CreateLobbyRequest(**{"hostDeviceId": "device-001"})
        assert req.host_device_id == "device-001"


class TestJoinLobbyRequest:
    """Test JoinLobbyRequest model"""
    
    def test_valid_minimal_request(self):
        """Test minimal valid join request"""
        req = JoinLobbyRequest(token="abc123", deviceId="device-001")
        assert req.token == "abc123"
        assert req.device_id == "device-001"
        assert req.user_agent is None
        assert req.capabilities is None
    
    def test_valid_full_request(self):
        """Test join request with all fields"""
        req = JoinLobbyRequest(
            token="abc123",
            deviceId="device-001",
            userAgent="Mozilla/5.0",
            capabilities={"touch": True}
        )
        assert req.token == "abc123"
        assert req.device_id == "device-001"
        assert req.user_agent == "Mozilla/5.0"
        assert req.capabilities == {"touch": True}
    
    def test_missing_required_fields(self):
        """Test missing required fields"""
        with pytest.raises(ValidationError):
            JoinLobbyRequest(token="abc123")


class TestHeartbeatRequest:
    """Test HeartbeatRequest model"""
    
    def test_valid_request(self):
        """Test valid heartbeat request"""
        req = HeartbeatRequest(deviceId="device-001")
        assert req.device_id == "device-001"


class TestSetRoleRequest:
    """Test SetRoleRequest model"""
    
    def test_valid_request(self):
        """Test valid role change request"""
        req = SetRoleRequest(
            requestorDeviceId="host-001",
            targetDeviceId="device-002",
            role="observer"
        )
        assert req.requestor_device_id == "host-001"
        assert req.target_device_id == "device-002"
        assert req.role == "observer"


class TestCloseLobbyRequest:
    """Test CloseLobbyRequest model"""
    
    def test_valid_request(self):
        """Test valid close lobby request"""
        req = CloseLobbyRequest(requestorDeviceId="host-001")
        assert req.requestor_device_id == "host-001"


class TestDeviceInfo:
    """Test DeviceInfo model"""
    
    def test_valid_device_info(self):
        """Test valid device info"""
        now = datetime.now(timezone.utc)
        device_role = DeviceRole(userType="guest", audioRole="mic")
        device = DeviceInfo(
            deviceId="device-001",
            lastSeen=now,
            userAgent="Mozilla/5.0",
            capabilities={"touch": True},
            role=device_role
        )
        assert device.device_id == "device-001"
        assert device.last_seen == now
        assert device.user_agent == "Mozilla/5.0"
        assert device.role.user_type == "guest"
        assert device.role.audio_role == "mic"


class TestLobbyState:
    """Test LobbyState model"""
    
    def test_valid_lobby_state(self):
        """Test valid lobby state"""
        now = datetime.now(timezone.utc)
        state = LobbyState(
            lobbyId="lobby-001",
            hostDeviceId="host-001",
            status="open",
            createdAt=now,
            closedAt=None,
            devices=[]
        )
        assert state.lobby_id == "lobby-001"
        assert state.host_device_id == "host-001"
        assert state.status == "open"
        assert state.devices == []
    
    def test_closed_lobby_state(self):
        """Test closed lobby state with closedAt"""
        now = datetime.now(timezone.utc)
        closed_at = now + timedelta(hours=1)
        state = LobbyState(
            lobbyId="lobby-001",
            hostDeviceId="host-001",
            status="closed",
            createdAt=now,
            closedAt=closed_at,
            devices=[]
        )
        assert state.status == "closed"
        assert state.closed_at == closed_at


class TestLobbyDocument:
    """Test LobbyDocument MongoDB model"""
    
    def test_to_dict_for_insertion(self):
        """Test converting to dict for DB insertion"""
        now = datetime.now(timezone.utc)
        doc = LobbyDocument(
            host_device_id="host-001",
            status="open",
            created_at=now,
            roles={"host-001": "host"}
        )
        doc_dict = doc.model_dump(by_alias=True, exclude_none=True)
        assert "_id" not in doc_dict
        assert doc_dict["host_device_id"] == "host-001"
        assert doc_dict["status"] == "open"


class TestDeviceDocument:
    """Test DeviceDocument MongoDB model"""
    
    def test_to_dict_for_insertion(self):
        """Test converting to dict for DB insertion"""
        now = datetime.now(timezone.utc)
        doc = DeviceDocument(
            device_id="device-001",
            lobby_id="lobby-001",
            last_seen=now,
            user_agent="Mozilla/5.0",
            capabilities={"touch": True}
        )
        doc_dict = doc.model_dump(by_alias=True, exclude_none=True)
        assert doc_dict["device_id"] == "device-001"
        assert doc_dict["lobby_id"] == "lobby-001"
