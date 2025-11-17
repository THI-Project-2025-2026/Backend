from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import httpx
import os

app = FastAPI(title="API Gateway", version="1.0.0")

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Service URLs from environment variables
USER_SERVICE_URL = os.getenv("USER_SERVICE_URL", "http://user-service:8001")
ROOM_SERVICE_URL = os.getenv("ROOM_SERVICE_URL", "http://room-service:8002")
MEASUREMENT_SERVICE_URL = os.getenv("MEASUREMENT_SERVICE_URL", "http://measurement-service:8003")
REALTIME_SERVICE_URL = os.getenv("REALTIME_SERVICE_URL", "http://realtime-service:8004")
SIMULATION_SERVICE_URL = os.getenv("SIMULATION_SERVICE_URL", "http://simulation-service:8005")


@app.get("/")
async def root():
    return {"message": "API Gateway", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}

