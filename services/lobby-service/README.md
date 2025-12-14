# Lobby Service - Device Linking & Session Management

A lightweight FastAPI microservice for managing temporary device linking sessions via QR codes. Enables secure device pairing, presence tracking, and role-based access control in multi-device scenarios.

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Quick Start](#quick-start)
- [API Reference](#api-reference)
- [Database Schema](#database-schema)
- [Configuration](#configuration)
- [Testing](#testing)
- [Development](#development)
- [Troubleshooting](#troubleshooting)

---

## Overview

### What is the Lobby Service?

The Lobby Service manages **temporary device linking sessions** (called "lobbies"). It provides:

- **QR Token Generation**: Time-limited tokens (reusable until expiry) for secure device joining
- **Presence Tracking**: Device heartbeats with automatic cleanup of stale devices
- **Role-Based Access**: Host/guest/observer roles with permission enforcement
- **Multi-Device State**: Real-time device list with roles and capabilities

### Key Features

| Feature | Description |
|---------|-------------|
| **QR Linking** | 90-second tokens; reusable until expiry |
| **Device Heartbeats** | 60-second TTL with automatic cleanup of inactive devices |
| **Role Management** | Host-only operations (QR generation, role assignment, speaker, lobby closure) |
| **Nested Roles** | role objects include `userType` and `audioRole` |
| **Comprehensive Tests** | 54 tests covering models, endpoints, business logic, integration |

---

## Architecture

### System Design

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│   Device A  │────→│ Lobby Service │←────│   MongoDB       │
│  (Host)     │     │   (FastAPI)  │     │  (Lobbies DB)   │
└─────────────┘     └──────────────┘     └─────────────────┘
                           ↑
                           │ QR Token
                           ↓
                    ┌──────────────┐
                    │   Device B   │
                    │   (Guest)    │
                    └──────────────┘
```

### Lobby Lifecycle State Machine

```
┌──────────┐
│ CREATED  │  Host auto-added with "host" role
└────┬─────┘
     │ Device joins with QR token
     ↓
┌──────────┐
│  ACTIVE  │  One or more guests in lobby
└────┬─────┘
     │ Host sends heartbeat
     ├─ Guest sends heartbeat
     │ Devices beyond 60s TTL removed
     │ Stale role mappings cleaned
     ↓
┌──────────┐
│ CLOSED   │  Soft-delete (status="closed")
└──────────┘  Devices still queryable but no new joins
```

### Component Interaction: Create Lobby with QR

```
1. Device A: POST /lobby/create → {hostDeviceId: "A"}
   ↓ Service creates lobby, adds host device
   lobbies: {_id, host_device_id: "A", status: "open", roles: {A: "host"}}
   devices: {_id, device_id: "A", lobby_id, last_seen: now}

2. Device A: POST /lobby/{id}/qr → {requestorDeviceId: "A"}
   ↓ Service verifies host role, generates token
   qr_tokens: {token: {lobby_id, expires_at: now+90s}}
   Returns: {token, joinUrl: "/lobby/join?token=..."}

3. Device B: POST /lobby/join → {token, deviceId: "B"}
   ↓ Service validates token, adds device
   lobbies: Update roles {A: "host", B: "guest"}
   devices: Insert {device_id: "B", lobby_id, last_seen: now}
   Returns: {lobbyId, role: "guest"}
```

### QR Token Lifecycle (90 second TTL)

```
Generate Token        Valid Token          Expired & Cleanup
(now+0s)             (now+45s)            (now+100s)

┌──────────────────────────────────────────────┐
│ In-memory dict: {token: {lobby_id, expires}}│
└──────────────────────────────────────────────┘
    ✓ Valid (unused)  ✓ Valid (use now)  ✗ Removed

Notes:
- One-time use: Deleted immediately after validation
- Background cleanup: Every 120 seconds removes expired tokens
- No database persistence (speed + simplicity)
```

### Device Heartbeat & Cleanup

```
Device Timeline:
───────────────
0s:   Join   → last_seen = now
30s:  ♥ Beat  → last_seen = now
60s:  ♥ Beat  → last_seen = now  [still within TTL]
90s:  ♥ Beat  → last_seen = now
150s: ✗ Silent → Cleanup: now - last_seen = 60s (stale!)
               → Device removed, role mapping deleted

Cleanup triggered on: device join, heartbeat update
```

---

## Quick Start

### Prerequisites

- Python 3.10+
- MongoDB 5.0+ or Docker
- pip

### Installation

```bash
# Navigate to service
cd services/lobby-service

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### Running Locally

```bash
# Set environment variables
export MONGODB_URL="mongodb://admin:admin123@localhost:27017/"
export MONGODB_DB_NAME="lobbies"
export QR_TTL_SECONDS=90
export DEVICE_TTL_SECONDS=60

# Start service
uvicorn main:app --reload --host 0.0.0.0 --port 8000

# Access direct at http://localhost:8000
```

### Docker

```bash
# Build and run
docker build -t lobby-service .
docker run -p 8001:8000 \
  -e MONGODB_URL="mongodb://admin:admin123@mongodb:27017/" \
  -e MONGODB_DB_NAME="lobbies" \
  lobby-service
```

### Health Check

```bash
curl http://localhost:8001/health
# Response: {"status":"ok"}
```

---

## API Reference

### Base URL
Direct: http://localhost:8001 (docker host mapping to container port 8000)

### Endpoints Summary

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/` | Root endpoint |
| GET | `/health` | Health check |
| POST | `/create` | Create new lobby |
| POST | `/{lobby_id}/qr` | Generate QR token (host only) |
| POST | `/join` | Join lobby with token |
| POST | `/heartbeat` | Update device presence |
| POST | `/{lobby_id}/role` | Change device role (host only) |
| POST | `/{lobby_id}/close` | Close lobby (host only) |
| GET | `/{lobby_id}/state` | Get lobby state |
| POST | `/{lobby_id}/speaker` | Set single speaker (host only) |

---

### 1. Create Lobby

**Request**
```http
POST /create
Content-Type: application/json

{
  "hostDeviceId": "device-uuid-001"
}
```

**Response** (200 OK)
```json
{
  "lobbyId": "507f1f77bcf86cd799439011"
}
```

---

### 2. Generate QR Token

**Request**
```http
POST /507f1f77bcf86cd799439011/qr
Content-Type: application/json

{
  "requestorDeviceId": "device-uuid-001"
}
```

**Response** (200 OK)
```json
{
  "token": "9-GRUqPj8UYP...",
  "joinUrl": "/lobby/join?token=9-GRUqPj8UYP..."
}
```

**Errors:**
- `403`: Not the lobby host
- `404`: Lobby not found

---

### 3. Join Lobby

**Request**
```http
POST /join
Content-Type: application/json

{
  "token": "9-GRUqPj8UYP...",
  "deviceId": "device-uuid-002",
  "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
  "capabilities": {
    "touch": true,
    "accelerometer": true,
    "screen_width": 1920,
    "screen_height": 1080
  }
}
```

**Response** (200 OK)
```json
{
  "lobbyId": "507f1f77bcf86cd799439011",
  "role": {"userType": "guest", "audioRole": "mic"}
}
```

**Errors:**
- `400`: Token invalid/expired/already used
- `409`: Lobby is closed

---

### 4. Device Heartbeat

**Request**
```http
POST /heartbeat
Content-Type: application/json

{
  "deviceId": "device-uuid-002"
}
```

**Response** (200 OK)
```json
{
  "ok": true
}
```

**Errors:**
- `404`: Device not found

---

### 5. Set Device Role

**Request**
```http
POST /507f1f77bcf86cd799439011/role
Content-Type: application/json

{
  "requestorDeviceId": "device-uuid-001",
  "targetDeviceId": "device-uuid-002",
  "role": "observer"
}
```

**Response** (200 OK)
```json
{
  "ok": true
}
```

**Errors:**
- `403`: Only host can change roles
- `404`: Lobby or target device not found

---

### 6. Set Speaker

**Request**
```http
POST /507f1f77bcf86cd799439011/speaker
Content-Type: application/json

{
  "requestorDeviceId": "device-uuid-001",
  "targetDeviceId": "device-uuid-002"
}
```

**Response** (200 OK)
```json
{ "ok": true }
```

---

### 7. Close Lobby

**Request**
```http
POST /lobby/507f1f77bcf86cd799439011/close
Content-Type: application/json

{
  "requestorDeviceId": "device-uuid-001"
}
```

**Response** (200 OK)
```json
{
  "ok": true
}
```

---

### 8. Get Lobby State

**Request**
```http
GET /lobby/507f1f77bcf86cd799439011/state
```

**Response** (200 OK)
```json
{
  "lobbyId": "507f1f77bcf86cd799439011",
  "hostDeviceId": "device-uuid-001",
  "status": "open",
  "createdAt": "2025-12-14T10:30:00",
  "closedAt": null,
  "devices": [
    {
      "deviceId": "device-uuid-001",
      "role": {"userType": "host", "audioRole": "speaker"},
      "lastSeen": "2025-12-14T10:35:45",
      "userAgent": null,
      "capabilities": null
    },
    {
      "deviceId": "device-uuid-002",
      "role": {"userType": "guest", "audioRole": "mic"},
      "lastSeen": "2025-12-14T10:35:30",
      "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "capabilities": {
        "touch": true,
        "accelerometer": true
      }
    }
  ]
}
```

---

## Database Schema

### MongoDB Collections

#### `lobbies` Collection

```json
{
  "_id": ObjectId("507f1f77bcf86cd799439011"),
  "host_device_id": "device-uuid-001",
  "status": "open",
  "created_at": "2025-12-14T10:30:00Z",
  "closed_at": null,
  "roles": {
    "device-uuid-001": {"user_type": "host", "audio_role": "speaker"},
    "device-uuid-002": {"user_type": "guest", "audio_role": "mic"}
  }
}
```

**Indexes:**
```javascript
db.lobbies.createIndex({host_device_id: 1})
db.lobbies.createIndex({status: 1})
db.lobbies.createIndex({created_at: 1})
```

---

#### `devices` Collection

```json
{
  "_id": ObjectId("507f1f77bcf86cd799439012"),
  "device_id": "device-uuid-002",
  "lobby_id": "507f1f77bcf86cd799439011",
  "last_seen": "2025-12-14T10:35:30Z",
  "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
  "capabilities": {
    "touch": true,
    "accelerometer": true,
    "screen_width": 1920,
    "screen_height": 1080
  }
}
```

**Indexes:**
```javascript
db.devices.createIndex({lobby_id: 1})
db.devices.createIndex({device_id: 1})
db.devices.createIndex({last_seen: 1})
```

---

## Configuration

### Environment Variables

```bash
# MongoDB
MONGODB_URL=mongodb://admin:admin123@mongodb:27017/
MONGODB_DB_NAME=lobbies

# TTL Settings (seconds)
QR_TTL_SECONDS=90              # QR token validity (reusable until expiry)
DEVICE_TTL_SECONDS=60          # Heartbeat timeout before stale
LOBBY_TTL_SECONDS=7200         # Lobby lifetime (future use)
```

---

## Testing

### Test Structure

**54 comprehensive tests organized in 4 modules:**

| Module | Tests | Focus |
|--------|-------|-------|
| test_models.py | 13 | Pydantic validation, aliases, field requirements |
| test_endpoints.py | 18 | HTTP endpoints, status codes, response format |
| test_service.py | 19 | Business logic, role enforcement, device cleanup |
| test_integration.py | 4 | Multi-step workflows, end-to-end scenarios |

### Running Tests

```bash
# All tests
pytest tests/ -v

# Specific module
pytest tests/test_models.py -v

# With coverage
pytest tests/ --cov=main --cov-report=term-missing

# Single test
pytest tests/test_service.py::TestCreateLobby::test_create_lobby_success -v
```

### Key Test Examples

**Endpoint test:**
```python
def test_create_lobby_success(client):
    response = client.post("/create", json={"hostDeviceId": "host-1"})
    assert response.status_code == 200
    assert "lobbyId" in response.json()
```

**Service logic test:**
```python
async def test_join_cleanup(lobby_service):
    lobby_id = await lobby_service.create_lobby("host-1")
    # Join with fresh device triggers cleanup
    await lobby_service.join_lobby(token, "guest-1", None, None)
    # Verify stale devices removed
```

---

## Development

### Project Structure

```
services/lobby-service/
├── main.py              # FastAPI app, models, service
├── requirements.txt     # Dependencies
├── Dockerfile          # Container config
├── tests/
│   ├── conftest.py     # Pytest fixtures
│   ├── test_models.py  # Model validation
│   ├── test_endpoints.py
│   ├── test_service.py
│   ├── test_integration.py
│   └── pytest.ini
└── README.md
```

### LobbyService Class Methods

```python
class LobbyService:
    async def create_lobby(host_device_id: str) -> str
    async def create_qr_token(lobby_id: str) -> str
    async def validate_qr_token(token: str) -> str
    async def join_lobby(token, device_id, user_agent, capabilities) -> str
    async def update_device_heartbeat(device_id: str) -> None
    async def cleanup_stale_devices(lobby_id: str) -> None
    async def set_device_role(lobby_id, requestor, target, role) -> None
    async def close_lobby(lobby_id: str, requestor: str) -> None
    async def get_lobby_state(lobby_id: str) -> LobbyState
```

### Async Patterns

```python
# Insert
result = await collection.insert_one(doc)

# Find
devices = await collection.find({"lobby_id": id}).to_list(None)

# Update
await collection.update_one({"_id": ObjectId(id)}, {"$set": {field: val}})
```

### Error Handling

```python
if not is_host:
    raise HTTPException(status_code=403, detail="Only host can close lobby")
    
if not lobby:
    raise HTTPException(status_code=404, detail="Lobby not found")
```

---

## Troubleshooting

### MongoDB Connection Failed

```
Error: Failed to connect to MongoDB
```

**Solution:**
- Verify `MONGODB_URL` environment variable
- Check MongoDB running: `docker ps | grep mongo`
- Test: `mongosh "mongodb://..."`

### QR Token Invalid

```
Error: Token invalid, expired, or already used
```

**Solution:**
- Token is one-time use; generate new with `/lobby/{id}/qr`
- Token expires after 90 seconds
- Check `QR_TTL_SECONDS` environment variable

### Device Not Found

```
Error: Device not found in any lobby
```

**Solution:**
- Device must join lobby first (via `/lobby/join`)
- Verify `device_id` matches what was sent
- Check devices collection: `db.devices.findOne({device_id: "..."})`

### Permission Denied (403)

```
Error: Only host can perform this action
```

**Solution:**
- Only `host_device_id` can generate QR, set roles, close
- Verify `requestorDeviceId` matches host in request
- Check `roles` mapping in lobby document

### Tests Failing

```bash
# Reinstall dependencies
pip install -r requirements.txt --force-reinstall

# Run with verbose output
pytest tests/ -vv --tb=short
```

---

**Version:** 1.0  
**Last Updated:** December 14, 2025  
**Status:** Production Ready (54/54 tests passing)
