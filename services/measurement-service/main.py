from fastapi import FastAPI, HTTPException, Path, Body, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Dict, Optional, Any
import httpx
import socketio
import uuid
import datetime
import os
import aiofiles

app = FastAPI(title="Measurement Service", version="1.0.0")

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# MongoDB configuration
MONGODB_URL = os.getenv("MONGODB_URL", "mongodb://admin:admin123@mongodb:27017/")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "measurements")
# Realtime merged: Socket.IO server hosted in this service
REALTIME_SERVICE_URL = os.getenv("REALTIME_SERVICE_URL", "http://measurement-service:8000")
REALTIME_HEALTH_URL = os.getenv("REALTIME_HEALTH_URL", "http://measurement-service:8000/health")
MEASUREMENT_STORAGE_DIR = os.getenv("MEASUREMENT_STORAGE_DIR", "/app/storage")

# Ensure storage dir exists
os.makedirs(MEASUREMENT_STORAGE_DIR, exist_ok=True)


class DeviceRole(BaseModel):
    userType: str
    audioRole: str


class LobbyDevice(BaseModel):
    deviceId: str
    lastSeen: Optional[str] = None
    userAgent: Optional[str] = None
    capabilities: Optional[Dict[str, Any]] = None
    role: DeviceRole


class LobbyState(BaseModel):
    lobbyId: str
    hostDeviceId: str
    status: str
    createdAt: Optional[str] = None
    closedAt: Optional[str] = None
    devices: List[LobbyDevice]


class StartRequest(BaseModel):
    sampleRate: Optional[int] = 48000
    toneFrequencyHz: Optional[int] = 1000
    durationSeconds: Optional[float] = 5.0
    startDelayMs: Optional[int] = 1500


class SessionInfo(BaseModel):
    sessionId: str
    lobbyId: str
    t0Iso: str
    devices: Dict[str, Dict[str, str]]  # deviceId -> {role, status}


sessions: Dict[str, SessionInfo] = {}
# Socket.IO server (merged realtime)
sio = socketio.AsyncServer(cors_allowed_origins="*", async_mode="asgi", logger=True, engineio_logger=True)


@app.get("/")
async def root():
    return {"message": "Measurement Service", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


async def _fetch_lobby_state(lobby_id: str) -> LobbyState:
    # measurement-service talks directly to lobby-service internally
    lobby_url = f"http://lobby-service:8000/{lobby_id}/state"
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(lobby_url)
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail="Failed to fetch lobby state")
        data = resp.json()
        # Normalize role: tests suggest nested role {userType, audioRole}
        for d in data.get("devices", []):
            role = d.get("role")
            if isinstance(role, str) and role.startswith("@{"):
                # Fallback if role is serialized oddly; try to parse best-effort
                # Example: "@{userType=guest; audioRole=mic}"
                parts = role.strip("@{} ").split(";")
                kv = {}
                for p in parts:
                    if "=" in p:
                        k, v = p.split("=", 1)
                        kv[k.strip()] = v.strip()
                d["role"] = {"userType": kv.get("userType", "guest"), "audioRole": kv.get("audioRole", "mic")}
        return LobbyState(**data)


# Socket.IO event handlers (rooms by lobbyId)
@sio.event
async def connect(sid, environ):
    return

@sio.event
async def disconnect(sid):
    return

@sio.event
async def join_lobby(sid, data):
    lobby_id = data.get("lobbyId") if isinstance(data, dict) else None
    if lobby_id:
        await sio.enter_room(sid, lobby_id)
        print(f"[Measurement] Client {sid} joined room {lobby_id}")

@sio.event
async def prepare_playback(sid, data):
    lobby_id = data.get("lobbyId") if isinstance(data, dict) else None
    if lobby_id:
        await sio.emit("prepare_playback", data, room=lobby_id)

@sio.event
async def prepare_recording(sid, data):
    lobby_id = data.get("lobbyId") if isinstance(data, dict) else None
    if lobby_id:
        await sio.emit("prepare_recording", data, room=lobby_id)

@sio.event
async def sync_start(sid, data):
    lobby_id = data.get("lobbyId") if isinstance(data, dict) else None
    if lobby_id:
        await sio.emit("sync_start", data, room=lobby_id)

@sio.event
async def stop_recording(sid, data):
    lobby_id = data.get("lobbyId") if isinstance(data, dict) else None
    if lobby_id:
        await sio.emit("stop_recording", data, room=lobby_id)


@app.post("/{lobby_id}/measurements/start", response_model=SessionInfo)
async def start_measurement(
    lobby_id: str = Path(...),
    req: StartRequest = Body(default=StartRequest()),
):
    state = await _fetch_lobby_state(lobby_id)
    devices = state.devices

    speaker = None
    mics: List[LobbyDevice] = []
    for d in devices:
        if d.role.audioRole == "speaker":
            speaker = d
        elif d.role.audioRole == "mic":
            mics.append(d)

    if speaker is None:
        raise HTTPException(status_code=400, detail="No speaker configured in lobby")
    if len(mics) == 0:
        raise HTTPException(status_code=400, detail="No mic devices in lobby")

    # Compute synchronized start time t0
    now = datetime.datetime.utcnow()
    t0 = now + datetime.timedelta(milliseconds=req.startDelayMs or 1500)
    t0_iso = t0.replace(tzinfo=datetime.timezone.utc).isoformat()

    session_id = uuid.uuid4().hex
    sessions[session_id] = SessionInfo(
        sessionId=session_id,
        lobbyId=state.lobbyId,
        t0Iso=t0_iso,
        devices={
            speaker.deviceId: {"role": "speaker", "status": "pending"},
            **{mic.deviceId: {"role": "mic", "status": "pending"} for mic in mics},
        },
    )

    # Prepare storage paths
    base_dir = os.path.join(MEASUREMENT_STORAGE_DIR, state.lobbyId, session_id)
    os.makedirs(base_dir, exist_ok=True)

    # Orchestrate via Socket.IO in-process
    room = state.lobbyId
    
    # Emit orchestration events
    try:
        # Server-side broadcast to room; clients must join via their own join_lobby
        await sio.emit("prepare_playback", {
            "lobbyId": room,
            "deviceId": speaker.deviceId,
            "toneFrequencyHz": req.toneFrequencyHz,
            "durationSeconds": req.durationSeconds,
            "sampleRate": req.sampleRate,
        }, room=room)
        await sio.emit("prepare_recording", {
            "lobbyId": room,
            "deviceIds": [m.deviceId for m in mics],
            "durationSeconds": req.durationSeconds,
            "sampleRate": req.sampleRate,
        }, room=room)
        await sio.emit("sync_start", {
            "lobbyId": room,
            "t0": t0_iso,
            "sessionId": session_id,
        }, room=room)
        print(f"[Measurement] Started measurement {session_id} for lobby {lobby_id}")
    except Exception as e:
        print(f"[Measurement] Error emitting events: {e}")
        raise HTTPException(status_code=503, detail=f"Failed to orchestrate devices: {e}")

    return sessions[session_id]


@app.get("/{lobby_id}/measurements/{session_id}")
async def get_session(
    lobby_id: str = Path(...),
    session_id: str = Path(...),
):
    if session_id not in sessions or sessions[session_id].lobbyId != lobby_id:
        raise HTTPException(status_code=404, detail="Session not found")
    session = sessions[session_id]
    return {
        "sessionId": session.sessionId,
        "lobbyId": session.lobbyId,
        "t0Iso": session.t0Iso,
        "devices": session.devices,
    }


@app.post("/{lobby_id}/measurements/stop")
async def stop_measurement(lobby_id: str = Path(...)):
    try:
        await sio.emit("stop_recording", {"lobbyId": lobby_id}, room=lobby_id)
    except Exception as e:
        print(f"[Measurement] Error stopping: {e}")
    return {"status": "stopping"}


@app.post("/{lobby_id}/measurements/{session_id}/upload")
async def upload_audio(
    lobby_id: str = Path(...),
    session_id: str = Path(...),
    deviceId: str = Body(..., embed=True),
    file: UploadFile = File(...),
):
    # Validate session
    if session_id not in sessions or sessions[session_id].lobbyId != lobby_id:
        raise HTTPException(status_code=404, detail="Session not found")

    # Write file to local storage
    base_dir = os.path.join(MEASUREMENT_STORAGE_DIR, lobby_id, session_id)
    os.makedirs(base_dir, exist_ok=True)
    ext = os.path.splitext(file.filename or "recording.wav")[1] or ".wav"
    target_path = os.path.join(base_dir, f"{deviceId}{ext}")

    async with aiofiles.open(target_path, "wb") as f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            await f.write(chunk)

    # Update session status
    if deviceId in sessions[session_id].devices:
        sessions[session_id].devices[deviceId]["status"] = "uploaded"
        sessions[session_id].devices[deviceId]["path"] = target_path

    return {"ok": True, "path": target_path}

# Expose combined ASGI app (FastAPI + Socket.IO)
socketio_app = socketio.ASGIApp(sio, app, socketio_path="socket.io")

