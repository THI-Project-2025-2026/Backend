from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import os

app = FastAPI(title="User Service", version="1.0.0")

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
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "users")


@app.get("/")
async def root():
    return {"message": "User Service", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}

