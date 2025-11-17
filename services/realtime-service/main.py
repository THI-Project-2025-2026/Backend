from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import socketio
import os

app = FastAPI(title="Realtime Service", version="1.0.0")

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Socket.IO server
sio = socketio.AsyncServer(cors_allowed_origins="*", async_mode="asgi")

# Redis configuration (for horizontal scaling)
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")


@app.get("/")
async def root():
    return {"message": "Realtime Service", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


# Socket.IO event handlers (basic structure)
@sio.event
async def connect(sid, environ):
    print(f"Client connected: {sid}")


@sio.event
async def disconnect(sid):
    print(f"Client disconnected: {sid}")


# Mount Socket.IO app
socketio_app = socketio.ASGIApp(sio, app)

