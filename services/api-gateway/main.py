from fastapi import FastAPI, Request, Response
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
LOBBY_SERVICE_URL = os.getenv("LOBBY_SERVICE_URL", "http://lobby-service:8001")
ROOM_SERVICE_URL = os.getenv("ROOM_SERVICE_URL", "http://room-service:8002")
MEASUREMENT_SERVICE_URL = os.getenv("MEASUREMENT_SERVICE_URL", "http://measurement-service:8003")
REALTIME_SERVICE_URL = os.getenv("REALTIME_SERVICE_URL", "http://realtime-service:8004")
SIMULATION_SERVICE_URL = os.getenv("SIMULATION_SERVICE_URL", "http://simulation-service:8005")


async def proxy_request(request: Request, service_url: str, path: str = ""):
    """Proxy request to a microservice"""
    async with httpx.AsyncClient() as client:
        url = f"{service_url}/{path}".rstrip("/")
        headers = dict(request.headers)
        headers.pop("host", None)
        
        body = await request.body() if request.method in ["POST", "PUT", "PATCH"] else None
        
        response = await client.request(
            method=request.method,
            url=url,
            headers=headers,
            content=body,
        )
        
        return Response(
            content=response.content,
            status_code=response.status_code,
            headers=dict(response.headers)
        )


@app.get("/")
async def root():
    return {"message": "API Gateway", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


# Proxy routes for each service
@app.api_route("/api/lobby/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_lobby(path: str, request: Request):
    return await proxy_request(request, LOBBY_SERVICE_URL, path)


@app.api_route("/api/rooms/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_rooms(path: str, request: Request):
    return await proxy_request(request, ROOM_SERVICE_URL, path)


@app.api_route("/api/measurements/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_measurements(path: str, request: Request):
    return await proxy_request(request, MEASUREMENT_SERVICE_URL, path)


@app.api_route("/api/simulations/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_simulations(path: str, request: Request):
    return await proxy_request(request, SIMULATION_SERVICE_URL, path)

