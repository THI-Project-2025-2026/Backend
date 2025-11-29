from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional
import os

app = FastAPI(title="Room Service", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MONGODB_URL = os.getenv("MONGODB_URL", "mongodb://admin:admin123@mongodb:27017/")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "rooms")
SIMULATION_SERVICE_URL = os.getenv("SIMULATION_SERVICE_URL", "http://simulation-service:8005")


class RoomCreate(BaseModel):
    name: str
    dimensions: List[float] = Field(..., min_items=3, max_items=3)
    description: Optional[str] = None


class Room(BaseModel):
    id: str
    name: str
    dimensions: List[float]
    description: Optional[str] = None


@app.get("/")
async def root():
    return {"message": "Room Service", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.get("/rooms", response_model=List[Room])
async def list_rooms(skip: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    return []

