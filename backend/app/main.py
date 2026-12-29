from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(
    title="YAGODKA OTA API",
    version="0.1.0",
    description="Release control API for YAGODKA NEXT Android applications.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["Content-Type"],
)

Variant = Literal["akane", "vk-stock"]
Track = Literal["stable", "beta"]


class Channel(BaseModel):
    id: str
    track: Track
    variant: Variant
    current_build: None = None
    status: Literal["empty", "published"] = "empty"


CHANNELS = [
    Channel(id="stable-akane", track="stable", variant="akane"),
    Channel(id="stable-vk-stock", track="stable", variant="vk-stock"),
    Channel(id="beta-akane", track="beta", variant="akane"),
    Channel(id="beta-vk-stock", track="beta", variant="vk-stock"),
]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "yagodka-ota-api"}


@app.get("/api/v1/channels", response_model=list[Channel])
def list_channels() -> list[Channel]:
    return CHANNELS


@app.get("/api/v1/meta")
def metadata() -> dict[str, str]:
    return {
        "service": "YAGODKA OTA",
        "api_version": "v1",
        "server_time": datetime.now(timezone.utc).isoformat(),
        "environment": "development",
    }
