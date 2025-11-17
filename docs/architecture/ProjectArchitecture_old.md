# System Architecture Overview

This document provides a high-level and detailed description of the architecture behind the **Sonalyze** application—a cross-platform system for room acoustics simulation, measurement, and analysis. The architecture combines a React Native frontend, a FastAPI backend, real-time communication via Socket.IO, and a MongoDB database. Additional modules handle audio processing, deployment, and CI/CD.

---

## 1. High-Level Architecture

### **Architecture Visualization (Simplified)**
```
┌─────────────────────────────────────────┐
│               Frontend                  │
│  React Native / Expo (TS)               │
│  │ - UI / Screens                       │
│  │ - NativeAudio Module                 │
│  │ - TanStack Query                     │
│  │ - Socket.IO Client                   │
└───────────────▲─────────────────────────┘
                │ REST / WebSocket
                │
┌───────────────┴─────────────────────────┐
│               Backend                   │
│        FastAPI + Socket.IO              │
│  │ - REST Endpoints                     │
│  │ - Real-Time Measurement Control      │
│  │ - Simulation Engine (PyRoomAcoustics)│
│  │ - Business Logic Services            │
└───────────────▲─────────────────────────┘
                │ MongoDB Driver
                │
┌───────────────┴─────────────────────────┐
│                 Database                 │
│                 MongoDB                  │
│   - Users / Rooms / Measurements         │
└──────────────────────────────────────────┘
```


The system consists of four major components:

### **1.1 Frontend (React Native + Expo)**
- Cross-platform mobile and web UI built with React Native and Expo.
- TypeScript for type safety and maintainability.
- TanStack Query for data fetching and caching.
- NativeWind/Tailwind for styling.
- Socket.IO client for real-time communication.
- Native Audio module for high-quality microphone and speaker access.

### **1.2 Backend (FastAPI + WebSockets)**
- FastAPI REST API for CRUD operations and analysis endpoints.
- Python Socket.IO for real-time measurement coordination.
- PyRoomAcoustics for room acoustics simulation.
- Pydantic models ensure consistent data validation.
- Uv for dependency management.

### **1.3 Database (MongoDB)**
- JSON-like document structure maps well to rooms, measurements, and simulation outputs.
- Collections include:
  - **Users**
  - **Rooms**
  - **Measurements**

### **1.4 DevOps Infrastructure**
- Dockerized backend and frontend for consistent deployments.
- CI/CD pipelines via GitHub Actions.
- Root server running Portainer for container management.
- Dev and Prod environments available.

---

## 2. Frontend Architecture

### **2.1 Technology Choices**
- **React Native + Expo** for rapid development.
- **TypeScript** for safer code.
- **NativeWind** for consistent styling.
- **TanStack Query** for API integration.
- **Socket.IO** for real-time measurement sessions.

### **2.2 Core Features Implemented**
- Room creation, editing, simulation, and visualization.
- Cooperative multi-device measurement (host + speakers + microphones).
- Local storage for tokens and server addresses.
- QR code generation and scanning for session transfers.
- Audio playback and microphone recordings via **NativeAudio** module (custom Android/iOS implementation).

### **2.3 Structure Overview**
```
src/
  components/
  screens/
  hooks/
  context/
  modules/native-audio/
  utils/
  assets/
```

---

## 3. Backend Architecture

### **3.1 Technology Stack**
- **FastAPI** for REST endpoints.
- **Pydantic** for request/response schemas.
- **python-socketio (ASGI)** for real-time messaging.
- **MongoDB** with pydantic-mongo ODM.
- **PyRoomAcoustics** for simulation.

### **3.2 Directory Structure**
```
src/
  api/
    endpoints/
    models/
    router.py
  database/
    engine.py
    models/
  services/
  sio/
  main.py
```

### **3.3 Backend Responsibilities**
- Manage rooms, measurements, scenes, and simulations.
- Handle user tokens (lightweight auth model).
- Coordinate multi-device measurements through Socket.IO.
- Provide CRUD API for all entities.
- Process audio or metadata for later simulation.

---

## 4. Real-Time Communication (Socket.IO)

### **4.1 Use Cases**
- Cooperative measurements: multiple devices acting as microphones and speakers.
- Real-time state synchronization during measurement sessions.
- Error propagation (device conflicts, connection issues).

### **4.2 Message Types**
- Session creation, joining, number selection.
- Host commands (start/stop measurement).
- Streaming of recorded audio events (optional).

---

## 5. Database Architecture (MongoDB)

### **5.1 Collections**
- **Users**: stores minimal data—mostly measurement/room references.
- **Rooms**: dimensions, materials, furniture, microphones, speakers.
- **Measurements**: metadata and owner token.

### **5.2 Data Modeling Technique**
- Pydantic models ensure tight schemas.
- pydantic-mongo handles queries and type-safe inserts.

---

## 6. Audio Architecture

### **6.1 NativeAudio Module (Android/iOS)**
- Custom Kotlin/Swift modules for high-quality audio.
- Raw PCM float recording at **48 kHz**.
- Unprocessed input via **MediaRecorder.AudioSource.UNPROCESSED** (where supported).
- Real-time streaming to JS.
- WAV file generation.

### **6.2 Audio Use Cases**
- Real-time measurement.
- Streaming audio to the backend or local analysis.
- Speaker playback during simulations.

---

## 7. CI/CD & Deployment

### **7.1 GitHub Actions Pipelines**
Two pipelines for frontend and backend:
- **development** → builds and pushes dev images.
- **main** → builds and pushes production images.

### **7.2 Docker-Based Deployment**
- Both frontend (static web) and backend (uv/ASGI + FastAPI) are containerized.
- Portainer manages containers on a root server.
- Environments:
  - **DEV**: rapid iteration.
  - **PROD**: stable release builds.

---

## 8. End-to-End Flow

### **Example: Cooperative Measurement**
1. Host device creates session → backend stores session.
2. Other devices join via QR → Socket.IO handshake.
3. Devices select microphone/speaker roles.
4. Host starts measurement → sync command to all devices.
5. Audio is recorded and streamed or saved.
6. Backend stores measurement results.

### **Example: Room Simulation**
1. User creates a room with dimensions + materials.
2. Frontend sends room data to backend.
3. Backend uses PyRoomAcoustics to simulate reverberation/energy distribution.
4. Results returned and visualized in the app.

---

## 9. Summary

The Sonalyze system is a modular, type-safe, cross-platform application that combines:
- Modern mobile/web UI (React Native + Expo)
- Fast and typed Python backend (FastAPI, Pydantic)
- Real-time measurement coordination (Socket.IO)
- High-quality audio processing via native modules
- Flexible NoSQL storage via MongoDB
- Full CI/CD and DevOps automation

This architecture enables accurate room acoustic analysis, seamless multi-device collaboration, and scalable deployment.

