from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db, initialize_database
from app.models import ChannelRecord


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_database()
    yield


app = FastAPI(
    title="YAGODKA OTA API",
    version="0.2.0",
    description="Release control API for YAGODKA NEXT Android applications.",
    lifespan=lifespan,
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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "yagodka-ota-api"}


@app.get("/api/v1/channels", response_model=list[Channel])
def list_channels(db: Session = Depends(get_db)) -> list[Channel]:
    records = db.query(ChannelRecord).order_by(ChannelRecord.track, ChannelRecord.variant).all()
    return [
        Channel(
            id=record.id,
            track=record.track,
            variant=record.variant,
            current_build=None,
            status="published" if record.current_build_id else "empty",
        )
        for record in records
    ]


@app.get("/api/v1/meta")
def metadata() -> dict[str, str]:
    return {
        "service": "YAGODKA OTA",
        "api_version": "v1",
        "server_time": datetime.now(timezone.utc).isoformat(),
        "environment": "development",
    }
