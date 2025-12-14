"""
End-to-end integration tests
"""

import pytest


class TestFullLobbyFlow:
    """Test complete lobby lifecycle"""
    
    def test_create_join_heartbeat_close(self, client, device_id_1, device_id_2, device_id_3, user_agent, capabilities):
        """Test full flow: create → join → heartbeat → state → close"""
        
        # 1. Create lobby
        response = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        assert response.status_code == 200
        lobby_id = response.json()["lobbyId"]
        
        # 2. Create QR token
        response = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        assert response.status_code == 200
        token = response.json()["token"]
        
        # 3. Join lobby
        response = client.post(
            "/join",
            json={
                "token": token,
                "deviceId": device_id_2,
                "userAgent": user_agent,
                "capabilities": capabilities
            }
        )
        assert response.status_code == 200
        response_json = response.json()
        assert response_json["role"]["userType"] == "guest"
        assert response_json["role"]["audioRole"] == "mic"
        
        # 4. Heartbeat
        response = client.post(
            "/heartbeat",
            json={"deviceId": device_id_2}
        )
        assert response.status_code == 200
        
        # 5. Get state
        response = client.get(f"/{lobby_id}/state")
        assert response.status_code == 200
        state = response.json()
        assert state["status"] == "open"
        assert len(state["devices"]) == 2
        
        # 6. Change role
        response = client.post(
            f"/{lobby_id}/role",
            json={
                "requestorDeviceId": device_id_1,
                "targetDeviceId": device_id_2,
                "role": "observer"
            }
        )
        assert response.status_code == 200
        
        # 7. Verify role changed
        response = client.get(f"/{lobby_id}/state")
        devices = response.json()["devices"]
        device_2 = next(d for d in devices if d["deviceId"] == device_id_2)
        assert device_2["role"]["userType"] == "observer"
        
        # 8. Close lobby
        response = client.post(
            f"/{lobby_id}/close",
            json={"requestorDeviceId": device_id_1}
        )
        assert response.status_code == 200
        
        # 9. Verify closed
        response = client.get(f"/{lobby_id}/state")
        state = response.json()
        assert state["status"] == "closed"
        assert state["closedAt"] is not None


class TestMultiDeviceLobby:
    """Test lobby with multiple devices"""
    
    def test_three_devices_in_lobby(self, client, device_id_1, device_id_2, device_id_3):
        """Test lobby with 3 devices"""
        
        # Create lobby
        response = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response.json()["lobbyId"]
        
        # Device 2 joins
        response = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token2 = response.json()["token"]
        client.post(
            "/join",
            json={"token": token2, "deviceId": device_id_2}
        )
        
        # Device 3 joins
        response = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token3 = response.json()["token"]
        client.post(
            "/join",
            json={"token": token3, "deviceId": device_id_3}
        )
        
        # Verify all 3 in state
        response = client.get(f"/{lobby_id}/state")
        state = response.json()
        device_ids = {d["deviceId"] for d in state["devices"]}
        assert device_ids == {device_id_1, device_id_2, device_id_3}
        
        # Verify roles
        roles = {d["deviceId"]: d["role"] for d in state["devices"]}
        assert roles[device_id_1]["userType"] == "host"
        assert roles[device_id_2]["userType"] == "guest"
        assert roles[device_id_3]["userType"] == "guest"


class TestQRTokenReuse:
    """Test that QR tokens cannot be reused"""
    
    def test_qr_token_reusable(self, client, device_id_1, device_id_2, device_id_3):
        """Test QR token can be used by multiple devices within 90 second window"""
        
        # Create lobby
        response = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response.json()["lobbyId"]
        
        # Create QR token
        response = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response.json()["token"]
        
        # First device joins
        response = client.post(
            "/join",
            json={"token": token, "deviceId": device_id_2}
        )
        assert response.status_code == 200
        assert response.json()["role"]["userType"] == "guest"
        assert response.json()["role"]["audioRole"] == "mic"
        
        # Second device joins with SAME token (should succeed)
        response = client.post(
            "/join",
            json={"token": token, "deviceId": device_id_3}
        )
        assert response.status_code == 200
        assert response.json()["role"]["userType"] == "guest"
        assert response.json()["role"]["audioRole"] == "mic"
        
        # Verify both devices are in lobby
        response = client.get(f"/{lobby_id}/state")
        assert response.status_code == 200
        devices = response.json()["devices"]
        device_ids = {d["deviceId"] for d in devices}
        assert device_id_2 in device_ids
        assert device_id_3 in device_ids


class TestMultipleDevicesSameQR:
    """Test multiple devices joining lobby with same QR code"""
    
    def test_three_devices_join_same_qr(self, client, device_id_1, device_id_2, device_id_3):
        """Test 3+ devices can join with one QR token"""
        import uuid
        device_id_4 = str(uuid.uuid4())
        
        # Create lobby
        response = client.post(
            "/create",
            json={"hostDeviceId": device_id_1}
        )
        lobby_id = response.json()["lobbyId"]
        
        # Generate single QR token
        response = client.post(
            f"/{lobby_id}/qr",
            json={"requestorDeviceId": device_id_1}
        )
        token = response.json()["token"]
        
        # Device 2 joins
        response = client.post(
            "/join",
            json={"token": token, "deviceId": device_id_2}
        )
        assert response.status_code == 200
        
        # Device 3 joins with same token
        response = client.post(
            "/join",
            json={"token": token, "deviceId": device_id_3}
        )
        assert response.status_code == 200
        
        # Device 4 joins with same token
        response = client.post(
            "/join",
            json={"token": token, "deviceId": device_id_4}
        )
        assert response.status_code == 200
        
        # Verify all devices in lobby with correct roles
        response = client.get(f"/{lobby_id}/state")
        assert response.status_code == 200
        state = response.json()
        
        assert state["hostDeviceId"] == device_id_1
        assert len(state["devices"]) == 4  # host + 3 guests
        
        # Check roles
        roles_by_device = {d["deviceId"]: d["role"] for d in state["devices"]}
        assert roles_by_device[device_id_1]["userType"] == "host"
        assert roles_by_device[device_id_2]["userType"] == "guest"
        assert roles_by_device[device_id_3]["userType"] == "guest"
        assert roles_by_device[device_id_4]["userType"] == "guest"
