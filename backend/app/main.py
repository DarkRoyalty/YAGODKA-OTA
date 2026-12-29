from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import Depends, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.database import get_db, initialize_database
from app.models import Build, ChannelRecord


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_database()
    yield


app = FastAPI(
    title="YAGODKA OTA API",
    version="0.3.0",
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


class BuildSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    version_name: str
    version_code: int
    variant: str
    package_id: str
    file_name: str
    size_bytes: int
    sha256: str
    signing_certificate_sha256: str | None
    created_at: datetime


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


@app.get("/api/v1/builds", response_model=list[BuildSummary])
def list_builds(
    variant: Variant | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[Build]:
    query = db.query(Build)
    if variant is not None:
        query = query.filter(Build.variant == variant)
    return query.order_by(Build.created_at.desc()).offset(offset).limit(limit).all()


@app.get("/api/v1/builds/{build_id}", response_model=BuildSummary)
def get_build(build_id: str, db: Session = Depends(get_db)) -> Build:
    from fastapi import HTTPException

    build = db.get(Build, build_id)
    if build is None:
        raise HTTPException(status_code=404, detail="Build not found")
    return build


@app.get("/api/v1/meta")
def metadata() -> dict[str, str]:
    return {
        "service": "YAGODKA OTA",
        "api_version": "v1",
        "server_time": datetime.now(timezone.utc).isoformat(),
        "environment": "development",
    }
