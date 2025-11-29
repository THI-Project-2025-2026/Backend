from fastapi import FastAPI, HTTPException, Path, Body
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import socketio
import os

app = FastAPI(title="Realtime Service", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Keep Socket.IO initialized (no real-time features implemented yet)
sio = socketio.AsyncServer(cors_allowed_origins="*", async_mode="asgi")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")


class SessionCreate(BaseModel):
    title: str


@app.get("/")
async def root():
    return {"message": "Realtime Service", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.post("/sessions", status_code=201)
async def create_session(payload: SessionCreate = Body(...)):
    return {"id": "placeholder-session-id", "title": payload.title}


@app.get("/sessions/{session_id}")
async def get_session(session_id: str = Path(...)):
    raise HTTPException(status_code=404, detail="Not implemented")


@sio.event
async def connect(sid, environ):
    pass


@sio.event
async def disconnect(sid):
    pass


socketio_app = socketio.ASGIApp(sio, app)

