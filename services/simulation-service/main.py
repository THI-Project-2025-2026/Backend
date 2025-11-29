from fastapi import FastAPI, HTTPException, Path, Query, Body
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional, Dict
import os

app = FastAPI(title="Simulation Service", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MONGODB_URL = os.getenv("MONGODB_URL", "mongodb://admin:admin123@mongodb:27017/")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "simulation_jobs")


class SimulationCreate(BaseModel):
    room_id: str
    parameters: Dict[str, float] = Field(default_factory=dict)


class SimulationJob(BaseModel):
    id: str
    room_id: str
    status: str
    parameters: Dict[str, float]


class SimulationResult(BaseModel):
    job_id: str
    metrics: Dict[str, float] = Field(default_factory=dict)


@app.get("/")
async def root():
    return {"message": "Simulation Service", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.post("/simulations", response_model=SimulationJob, status_code=201)
async def create_simulation(payload: SimulationCreate = Body(...)):
    return SimulationJob(id="placeholder-job-id", room_id=payload.room_id, status="queued", parameters=payload.parameters)


@app.get("/simulations/{job_id}", response_model=SimulationJob)
async def get_simulation(job_id: str = Path(...)):
    raise HTTPException(status_code=404, detail="Not implemented")


@app.get("/simulations/{job_id}/status")
async def get_simulation_status(job_id: str = Path(...)):
    return {"job_id": job_id, "status": "unknown"}


@app.get("/simulations/{job_id}/results", response_model=SimulationResult)
async def get_simulation_results(job_id: str = Path(...)):
    raise HTTPException(status_code=404, detail="Not implemented")


@app.delete("/simulations/{job_id}", status_code=202)
async def cancel_simulation(job_id: str = Path(...)):
    return {"status": "cancel-requested", "job_id": job_id}

