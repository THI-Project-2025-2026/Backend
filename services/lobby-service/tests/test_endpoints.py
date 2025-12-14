"""
Tests for FastAPI endpoints
"""

import pytest


class TestHealthEndpoints:
    """Test health check endpoints"""
    
    def test_root_endpoint(self, client):
        """Test root endpoint"""
        response = client.get("/")
        assert response.status_code == 200
        assert response.json()["message"] == "Lobby Service"
        assert response.json()["status"] == "running"
    
    def test_health_endpoint(self, client):
        """Test health endpoint"""
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"


class TestCreateLobbyEndpoint:
    """Test POST /create endpoint"""
    
    def test_create_lobby_success(self, client, device_id_1):
        """Test creating a lobby via endpoint"""
        response = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        
        assert response.status_code == 200
        data = response.json()
        assert "lobbyId" in data
        assert len(data["lobbyId"]) > 0
    
    def test_create_lobby_missing_field(self, client):
        """Test creating lobby with missing field"""
        response = client.post("/create", json={})
        assert response.status_code == 422


class TestCreateQREndpoint:
    """Test POST /{id}/qr endpoint"""
    
    def test_create_qr_success(self, client, device_id_1):
        """Test creating QR token as host"""
        # Create lobby
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        # Create QR
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        
        assert response2.status_code == 200
        data = response2.json()
        assert "token" in data
        assert "joinUrl" in data
    
    def test_create_qr_not_host(self, client, device_id_1, device_id_2):
        """Test non-host cannot create QR"""
        # Create lobby
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        # Try to create QR as non-host
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_2}
        )
        
        assert response2.status_code == 403
    
    def test_create_qr_nonexistent_lobby(self, client, device_id_1):
        """Test creating QR for nonexistent lobby"""
        response = client.post(
            "/000000000000000000000000/qr",
            json={"requestorDeviceId": device_id_1}
        )
        
        assert response.status_code == 404


class TestJoinLobbyEndpoint:
    """Test POST /join endpoint"""
    
    def test_join_lobby_success(self, client, device_id_1, device_id_2, user_agent):
        """Test joining a lobby"""
        # Create lobby and get QR
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response2.json()["token"]
        
        # Join
        response3 = client.post(
            "/join",
            json={
                "token": token,
                "deviceId": device_id_2,
                "userAgent": user_agent
            }
        )
        
        assert response3.status_code == 200
        data = response3.json()
        assert data["lobbyId"] == lobby_id
        assert data["role"]["userType"] == "guest"
        assert data["role"]["audioRole"] == "mic"
    
    def test_join_invalid_token(self, client, device_id_2):
        """Test joining with invalid token"""
        response = client.post(
            "/join",
            json={"token": "invalid-token", "deviceId": device_id_2}
        )
        
        assert response.status_code == 400
    
    def test_join_closed_lobby(self, client, device_id_1, device_id_2):
        """Test joining closed lobby"""
        # Create and close lobby
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        client.post(
            f"/{lobby_id}/close",
            json={"requestorDeviceId": device_id_1}
        )
        
        # Try to join
        token = "any-token"
        response2 = client.post(
            "/join",
            json={"token": token, "deviceId": device_id_2}
        )
        
        assert response2.status_code == 400


class TestHeartbeatEndpoint:
    """Test POST /heartbeat endpoint"""
    
    def test_heartbeat_success(self, client, device_id_1, device_id_2):
        """Test device heartbeat"""
        # Setup
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response2.json()["token"]
        
        client.post(
            "/join",
            json={"token": token, "deviceId": device_id_2}
        )
        
        # Heartbeat
        response3 = client.post(
            "/heartbeat",
            json={"deviceId": device_id_2}
        )
        
        assert response3.status_code == 200
        assert response3.json()["ok"] is True
    
    def test_heartbeat_nonexistent_device(self, client):
        """Test heartbeat for nonexistent device"""
        response = client.post(
            "/heartbeat",
            json={"deviceId": "nonexistent-device"}
        )
        
        assert response.status_code == 404


class TestSetRoleEndpoint:
    """Test POST /{id}/role endpoint"""
    
    def test_set_role_success(self, client, device_id_1, device_id_2):
        """Test setting device role"""
        # Setup
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response2.json()["token"]
        
        client.post(
            "/join",
            json={"token": token, "deviceId": device_id_2}
        )
        
        # Set role
        response3 = client.post(
            f"/{lobby_id}/role",
            json={
                "requestorDeviceId": device_id_1,
                "targetDeviceId": device_id_2,
                "role": "observer"
            }
        )
        
        assert response3.status_code == 200
        assert response3.json()["ok"] is True
    
    def test_set_role_not_host(self, client, device_id_1, device_id_2):
        """Test non-host cannot set role"""
        # Setup
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response2.json()["token"]
        
        client.post(
            "/join",
            json={"token": token, "deviceId": device_id_2}
        )
        
        # Try to set role as non-host
        response3 = client.post(
            f"/{lobby_id}/role",
            json={
                "requestorDeviceId": device_id_2,
                "targetDeviceId": device_id_1,
                "role": "guest"
            }
        )
        
        assert response3.status_code == 403


class TestCloseLobbyEndpoint:
    """Test POST /{id}/close endpoint"""
    
    def test_close_lobby_success(self, client, device_id_1):
        """Test closing a lobby"""
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        response2 = client.post(
            f"/{lobby_id}/close",
            json={"requestorDeviceId": device_id_1}
        )
        
        assert response2.status_code == 200
        assert response2.json()["ok"] is True
    
    def test_close_lobby_not_host(self, client, device_id_1, device_id_2):
        """Test non-host cannot close lobby"""
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response2.json()["token"]
        
        client.post(
            "/join",
            json={"token": token, "deviceId": device_id_2}
        )
        
        response3 = client.post(
            f"/{lobby_id}/close",
            json={"requestorDeviceId": device_id_2}
        )
        
        assert response3.status_code == 403


class TestGetStateEndpoint:
    """Test GET /{id}/state endpoint"""
    
    def test_get_state_success(self, client, device_id_1, device_id_2, user_agent):
        """Test getting lobby state"""
        # Setup
        response1 = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response1.json()["lobbyId"]
        
        response2 = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response2.json()["token"]
        
        client.post(
            "/join",
            json={
                "token": token,
                "deviceId": device_id_2,
                "userAgent": user_agent
            }
        )
        
        # Get state
        response3 = client.get(f"/{lobby_id}/state")
        
        assert response3.status_code == 200
        data = response3.json()
        assert data["lobbyId"] == lobby_id
        assert data["hostDeviceId"] == device_id_1
        assert data["status"] == "open"
        assert len(data["devices"]) == 2
    
    def test_get_state_nonexistent_lobby(self, client):
        """Test getting state of nonexistent lobby"""
        response = client.get("/000000000000000000000000/state")
        assert response.status_code == 404
