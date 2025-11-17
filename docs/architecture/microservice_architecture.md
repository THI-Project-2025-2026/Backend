# Microservice Architecture Overview

This document describes a revised architecture for the Sonalyze system based on a **microservice-oriented approach**. The goal is to increase scalability, maintainability, deployment flexibility, and modularity as the system grows.

---

## 1. High-Level Concept

Instead of one monolithic backend handling everything (REST, real-time, simulations, DB access), the system is decomposed into independently deployable services.

Each service owns a specific domain of responsibility and exposes well-defined APIs.

---

## 2. Microservice Overview

### **2.1 Gateway / API Aggregator**
- Serves as the main entry point for clients.
- Handles routing to the underlying microservices.
- Performs lightweight request validation.
- Auth & rate limiting (optional future extension).
- Technologies: FastAPI or Node.js (Express / API Gateway), NGINX as reverse proxy.

### **2.2 User Service**
- Manages user tokens and identities.
- Stores references to rooms and measurements.
- Owns `users` MongoDB collection.
- Tech stack: FastAPI + Pydantic + pydantic-mongo.

### **2.3 Room Service**
- Handles room creation, editing, material selection, 3D configuration, furniture placement.
- Owns `rooms` collection.
- Provides REST endpoints for CRUD.
- Responsible for triggering simulations.
- Tech stack: FastAPI.

### **2.4 Measurement Service**
- Coordinates cooperative measurements.
- Handles measurement metadata and storage.
- Owns `measurements` collection.
- Provides REST endpoints for CRUD.
- Communicates with the real-time service for session orchestration.
- Tech stack: FastAPI.

### **2.5 Realtime Service (Socket.IO)**
- Dedicated WebSocket/Socket.IO server.
- Handles multi-device measurement sessions.
- Broadcasting of events: join, leave, start/stop measurement, conflicts, errors.
- Possible horizontal scaling via Redis Pub/Sub.
- Tech stack: Python Socket.IO or Node.js Socket.IO.

### **2.6 Simulation Service**
- CPU-intensive room acoustics simulation using PyRoomAcoustics.
- Processes acoustic models for rooms.
- Can be container-scaled independently (e.g., Kubernetes HPA).
- Accepts asynchronous jobs (simulation queue).
- Tech stack: FastAPI + PyRoomAcoustics.

### **2.7 Audio Processing Service (Optional Future Split)**
- Handles WAV processing, filtering, pre-analysis.
- Potentially GPU-accelerated.
- Offloads audio workloads from other services.

---

## 3. Infrastructure Components

### **3.1 Database Layer**
Multiple logical databases or collections, one per service domain:
- `users` DB (User Service)
- `rooms` DB (Room Service)
- `measurements` DB (Measurement Service)
- Optional: `simulation_jobs` DB

MongoDB clusters or separate databases can be used depending on scaling and failure isolation needs.

---

### **3.2 Message Broker (Optional but recommended)**
For asynchronous communication:
- RabbitMQ
- Redis Streams
- Kafka (for very large systems)

Use cases:
- Simulation Service receives simulation job queue.
- Measurement Service publishes events.
- Realtime Service broadcasts updates.

---

### **3.3 API Gateway / Reverse Proxy**
Acts as a single entry point:
```
/client → API Gateway → [User, Room, Measurement, Simulation, Realtime Services]
```
Suggested stack:
- NGINX or Traefik
- Kong or Ambassador for enterprise scale

---

## 4. Microservice Architecture Visualization
```
                   ┌───────────────────────────┐
                   │         Frontend          │
                   │ React Native / Web        │
                   └───────────────▲──────────┘
                                   │ HTTPS / WSS
                                   │
                          ┌────────┴──────────┐
                          │     API Gateway    │
                          └────────▲──────────┘
                                   │ Routes
───────────────────────────────────┼─────────────────────────────────────────
                                   │
      ┌────────────────────────────┼────────────────────────────┐
      │                            │                            │
┌─────┴─────┐              ┌───────┴────────┐          ┌────────┴────────┐
│ User Svc  │              │ Room Service    │          │ Measurement Svc │
│ (Users)   │              │ (Rooms)         │          │ (Measurements)  │
└─────▲─────┘              └────────▲────────┘          └────────▲────────┘
      │                             │                            │
      │                             │                            │ Publishes events
      │                             │                            │
      │                   ┌─────────┴──────────────┐
      │                   │   Realtime (Socket.IO)  │
      │                   │   Measurement Sessions  │
      │                   └─────────▲──────────────┘
      │                             │
      │                    Sends jobs / receives status
      │                             │
                 ┌──────────────────┴──────────────────┐
                 │        Simulation Service           │
                 │ (Acoustic Simulation Engine)        │
                 └──────────────────▲──────────────────┘
                                    │
                             Uses MongoDB

```

---

## 5. Advantages of the Microservice Approach

### **5.1 Scalability**
- Simulation service can scale based on CPU load.
- Realtime service can scale independently via Redis.
- Backend traffic can be split by domain.

### **5.2 Development Flexibility**
- Each service can have its own tech stack.
- Teams can work independently.
- Smaller deployment units, faster CI/CD.

### **5.3 Fault Isolation**
- Simulation failures won't break user management.
- Realtime service can restart independently.

### **5.4 Security**
- Separate boundaries for user, simulation, and room data.

---

## 6. Directory Structure Suggestion

For a multi-service repository using a monorepo structure:
```
/services
  /api-gateway
  /user-service
  /room-service
  /measurement-service
  /realtime-service
  /simulation-service
  /audio-processing-service
/docs
  architecture.md
  microservice-architecture.md
```

If each service gets its own repo, use a GitHub organization.

---

## 7. Summary

The microservice-based redesign offers:
- Better scalability
- Simpler maintenance
- Cleaner domain separation
- Independent deployment cycles
- Future-proofing for heavy simulation workloads

This architecture sets the foundation for a robust, production-ready, distributed system suitable for long-term expansion.