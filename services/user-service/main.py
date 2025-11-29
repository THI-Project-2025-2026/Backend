from fastapi import FastAPI, HTTPException, Path, Query, Body
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional
import os

app = FastAPI(title="User Service", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MONGODB_URL = os.getenv("MONGODB_URL", "mongodb://admin:admin123@mongodb:27017/")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "users")


class UserCreate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None


class UserUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None


class User(BaseModel):
    token: str
    name: Optional[str] = None
    email: Optional[str] = None


@app.get("/")
async def root():
    return {"message": "User Service", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.post("/users", response_model=User, status_code=201)
async def create_user(payload: UserCreate = Body(...)):
    return User(token="placeholder-token", name=payload.name, email=payload.email)


@app.get("/users/{token}", response_model=User)
async def get_user(token: str = Path(...)):
    raise HTTPException(status_code=404, detail="Not implemented")


@app.put("/users/{token}", response_model=User)
@app.patch("/users/{token}", response_model=User)
async def update_user(token: str = Path(...), payload: UserUpdate = Body(...)):
    raise HTTPException(status_code=501, detail="Not implemented")


@app.delete("/users/{token}", status_code=204)
async def delete_user(token: str = Path(...)):
    raise HTTPException(status_code=501, detail="Not implemented")


@app.get("/users/{token}/rooms", response_model=List[str])
async def list_user_rooms(token: str = Path(...)):
    return []


@app.get("/users/{token}/measurements", response_model=List[str])
async def list_user_measurements(token: str = Path(...)):
    return []

