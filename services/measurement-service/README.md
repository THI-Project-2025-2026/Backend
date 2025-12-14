# Measurement Service

A FastAPI microservice for coordinating synchronized audio measurements across multiple devices in a lobby. Orchestrates speaker playback and microphone recording using Socket.IO, with local file storage for captured audio.

## Overview

The Measurement Service:
- Fetches lobby state from the Lobby Service
- Identifies speaker and microphone devices
- Synchronizes audio playback/recording across all devices via Socket.IO
- Stores recorded audio files locally
- Provides measurement session tracking

## Quick Start

### Prerequisites
- Docker & Docker Compose
- All services running (lobby-service, realtime-service, measurement-service)

### Setup

```bash
cd services/measurement-service
pip install -r requirements.txt
```

### Run

```bash
uvicorn main.py:app --host 0.0.0.0 --port 8000
```

Or via Docker Compose:

```bash
docker compose up -d measurement-service
```

## API Reference

### Health & Status

**GET** `/health`
- Returns service health status

**GET** `/`
- Returns service info

### Measurements

**POST** `/{lobbyId}/measurements/start`
- Start a new measurement session
- **Body:**
  ```json
  {
    "sampleRate": 48000,
    "toneFrequencyHz": 1000,
    "durationSeconds": 5.0,
    "startDelayMs": 1500
  }
  ```
- **Response:**
  ```json
  {
    "sessionId": "abc123...",
    "lobbyId": "693f1a1a...",
    "t0Iso": "2025-12-14T20:15:30.000000+00:00",
    "devices": {
      "device-1": {"role": "speaker", "status": "pending"},
      "device-2": {"role": "mic", "status": "pending"}
    }
  }
  ```

**GET** `/{lobbyId}/measurements/{sessionId}`
- Get measurement session status and device upload state
- **Response:** Session info with device statuses and file paths

**POST** `/{lobbyId}/measurements/stop`
- Stop all devices in an active measurement
- **Response:** `{"status": "stopping"}`

**POST** `/{lobbyId}/measurements/{sessionId}/upload`
- Upload recorded audio from a device
- **Body:** `multipart/form-data`
  - `deviceId` (string): Device identifier
  - `file` (binary): WAV audio file
- **Response:**
  ```json
  {
    "ok": true,
    "path": "/app/storage/{lobbyId}/{sessionId}/{deviceId}.wav"
  }
  ```

## How It Works

### Flow

1. **Create Lobby** (via Lobby Service)
   - Create a new lobby with host device

2. **Join Devices** (via Lobby Service)
   - Devices join using QR tokens
   - Roles default to: host=speaker, guests=mics

3. **Start Measurement**
   - POST `/{lobbyId}/measurements/start`
   - Service fetches lobby state
   - Validates: 1 speaker required, ≥1 mic required
   - Computes synchronized start time `t0 = now + startDelayMs`
   - Creates session
   - Emits Socket.IO events via realtime-service

4. **Device Preparation** (Socket.IO)
   - Devices receive `prepare_playback` (speaker) or `prepare_recording` (mics)
   - Devices join Socket.IO room keyed by `lobbyId`
   - Devices prepare audio buffers

5. **Synchronized Start** (Socket.IO)
   - Server emits `sync_start` with `t0` timestamp
   - All devices start playback/recording at exact same time
   - Speaker plays tone at `toneFrequencyHz`
   - Mics record audio

6. **Stop & Upload**
   - POST `/{lobbyId}/measurements/stop` to end recording
   - Devices POST recorded audio to `/upload` endpoint
   - Files stored at: `/storage/{lobbyId}/{sessionId}/{deviceId}.wav`

### Storage Structure

```
/app/storage/
  {lobbyId}/
    {sessionId}/
      device-1.wav
      device-2.wav
      ...
```

## Socket.IO Events

### Events Emitted by Measurement Service

**join_lobby**
```json
{
  "lobbyId": "693f1a1a..."
}
```

**prepare_playback** (to speaker)
```json
{
  "lobbyId": "693f1a1a...",
  "deviceId": "device-1",
  "toneFrequencyHz": 1000,
  "durationSeconds": 5.0,
  "sampleRate": 48000
}
```

**prepare_recording** (to mics)
```json
{
  "lobbyId": "693f1a1a...",
  "deviceIds": ["device-2", "device-3"],
  "durationSeconds": 5.0,
  "sampleRate": 48000
}
```

**sync_start**
```json
{
  "lobbyId": "693f1a1a...",
  "t0": "2025-12-14T20:15:30.000000+00:00",
  "sessionId": "abc123..."
}
```

**stop_recording**
```json
{
  "lobbyId": "693f1a1a..."
}
```

### Events Expected from Clients

Devices should listen for these events and implement:
- `prepare_playback` → Initialize tone generation
- `prepare_recording` → Initialize audio capture
- `sync_start` → Start playback/recording at `t0`
- `stop_recording` → Stop and upload

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `MONGODB_URL` | `mongodb://admin:admin123@mongodb:27017/` | MongoDB connection |
| `MONGODB_DB_NAME` | `measurements` | Database name |
| `REALTIME_SERVICE_URL` | `http://realtime-service:8004` | Realtime service address |
| `MEASUREMENT_STORAGE_DIR` | `/app/storage` | Local storage path for audio files |

## Testing

### Prerequisites
- Docker & Docker Compose running
- Services started: `docker compose up -d mongodb redis lobby-service measurement-service`

### Complete End-to-End Test

#### Step 1: Create a Lobby
```powershell
$headers = @{ "Content-Type" = "application/json" }
$createBody = '{"hostDeviceId":"host-001"}'

$lobbyResponse = Invoke-WebRequest -Uri "http://localhost:8001/create" `
  -Method POST `
  -Headers $headers `
  -Body $createBody | Select-Object -ExpandProperty Content | ConvertFrom-Json

$lobbyId = $lobbyResponse.lobbyId
Write-Host "Lobby created: $lobbyId"
```

#### Step 2: Generate QR Token
```powershell
$qrBody = '{"requestorDeviceId":"host-001"}'
$qrResponse = Invoke-WebRequest -Uri "http://localhost:8001/$lobbyId/qr" `
  -Method POST `
  -Headers $headers `
  -Body $qrBody | Select-Object -ExpandProperty Content | ConvertFrom-Json

$token = $qrResponse.token
Write-Host "QR Token: $token"
```

#### Step 3: Open Test Client on Each Device
- Open [docs/test-client.html](../../docs/test-client.html) in a browser on each device
- Enter the QR token from Step 2
- Enter a unique device ID (e.g., `RENE`, `device-1`, `device-2`)
- Click **"1. Join Lobby (REST)"** to register the device
- The lobby ID will auto-fill

#### Step 4: Set Speaker Device
```powershell
# Set which device should play the tone (replace with your speaker device ID)
$speakerBody = @{
    requestorDeviceId = "host-001"
    targetDeviceId = "RENE"
} | ConvertTo-Json

Invoke-WebRequest -Uri "http://localhost:8001/$lobbyId/speaker" `
  -Method POST `
  -Headers $headers `
  -Body $speakerBody | Out-Null

Write-Host "Speaker set to RENE"
```

#### Step 5: Verify Lobby State
```powershell
$stateResponse = Invoke-WebRequest -Uri "http://localhost:8001/$lobbyId/state" `
  -Method GET | Select-Object -ExpandProperty Content | ConvertFrom-Json

Write-Host "Lobby State:"
$stateResponse | ConvertTo-Json -Depth 10
```

Verify:
- One device has `"audioRole": "speaker"`
- Other devices have `"audioRole": "mic"`

#### Step 6: Connect Devices via Socket.IO
On each test client browser:
- Click **"2. Connect Socket.IO"**
- You should see: `Socket connected` and `Socket.IO joined lobby`
- On mic devices, click **"3. Enable Mic Monitor"** to hear your microphone

#### Step 7: Start Measurement
```powershell
$measurementBody = @{
    sampleRate = 48000
    toneFrequencyHz = 1000
    durationSeconds = 5
    startDelayMs = 1500
} | ConvertTo-Json

$measurementResponse = Invoke-WebRequest -Uri "http://localhost:8003/$lobbyId/measurements/start" `
  -Method POST `
  -Headers $headers `
  -Body $measurementBody | Select-Object -ExpandProperty Content | ConvertFrom-Json

$sessionId = $measurementResponse.sessionId
Write-Host "Measurement started with sessionId: $sessionId"
$measurementResponse | ConvertTo-Json -Depth 10
```

**Expected behavior:**
- Browser logs show: `prepare_playback`, `prepare_recording`, `sync_start` events
- Speaker device plays a 1000Hz tone for 5 seconds (starts after ~1.5s delay)
- Mic devices monitor their microphone input

#### Step 8: Check Session Status
```powershell
$sessionStatus = Invoke-WebRequest -Uri "http://localhost:8003/$lobbyId/measurements/$sessionId" `
  -Method GET | Select-Object -ExpandProperty Content | ConvertFrom-Json

Write-Host "Session Status:"
$sessionStatus | ConvertTo-Json -Depth 10
```

#### Step 9: Stop Measurement
```powershell
$stopResponse = Invoke-WebRequest -Uri "http://localhost:8003/$lobbyId/measurements/stop" `
  -Method POST `
  -Headers $headers `
  -Body '{}' | Select-Object -ExpandProperty Content | ConvertFrom-Json

Write-Host "Measurement stopped"
$stopResponse | ConvertTo-Json -Depth 10
```

Browser logs should show: `stop_recording` event

#### Step 10: Upload Audio (Optional)
If devices record to files, upload using curl:
```powershell
curl.exe -F "deviceId=device-1" -F "file=@C:\path\to\recording.wav" "http://localhost:8003/$lobbyId/measurements/$sessionId/upload"
```

### Troubleshooting

**No sound plays:**
- Ensure device is connected via Socket.IO (Step 6)
- Check browser console (F12) for errors
- Verify system volume is up
- Click somewhere on the page first (autoplay policy)
- Check measurement-service logs: `docker compose logs measurement-service --tail 50`

**"RuntimeWarning: coroutine was never awaited":**
- Restart measurement-service: `docker compose restart measurement-service`

**Events not received:**
- Verify Socket.IO path is `socket.io` (no leading slash)
- Check lobby ID matches between REST join and Socket.IO connect
- Ensure measurement-service is running: `docker compose ps`

**Device not in lobby state:**
- Verify QR token is valid and not expired (90s default TTL)
- Check device joined successfully via REST before connecting Socket.IO

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        Frontend/Devices                      │
│   (Socket.IO clients listening for orchestration events)     │
└──────────────────────┬──────────────────────────────────────┘
                       │
          ┌────────────┼────────────┐
          │            │            │
          ▼            ▼            ▼
    Socket.IO    REST Upload   Device Heartbeat
          │            │            │
          └────────────┼────────────┘
                       │
          ┌────────────▼────────────┐
          │   Measurement Service   │
          │  (Orchestration Logic)  │
          └────────┬────────────────┘
                   │
        ┌──────────┼──────────┐
        │          │          │
        ▼          ▼          ▼
   Lobby-Service  Realtime   Local Storage
      (State)   (Socket.IO)  (/app/storage)
```

## Development

### Dependencies
- FastAPI 0.104.1
- python-socketio 5.10.0
- aiofiles 23.2.1
- httpx 0.25.2
- pydantic 2.5.0

### Debugging

Enable logs:
```bash
docker compose logs -f measurement-service
```

Check stored files:
```bash
docker exec measurement-service ls -la /app/storage/
```

## Troubleshooting

**Socket.IO connection fails**
- Ensure realtime-service is running: `docker compose logs realtime-service`
- Check firewall/port 8004 is accessible

**"No speaker configured"**
- Verify device roles via Lobby Service `/state` endpoint
- Ensure at least one device has `audioRole: "speaker"`

**Upload fails (404)**
- Verify `sessionId` is correct
- Check session exists: GET `/{lobbyId}/measurements/{sessionId}`

**Files not appearing in storage**
- Check path permissions in container
- Verify `MEASUREMENT_STORAGE_DIR` is writable
