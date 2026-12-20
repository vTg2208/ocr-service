"""Authenticated, read-only assistant with a streamed response."""
import json
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session
from typing_extensions import Annotated

from app.api.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db.session import get_db
from app.services.assistant import OpenAICompatibleProvider, live_answer, retrieve

router = APIRouter(prefix="/api/assistant", tags=["Assistant"])
logger = logging.getLogger(__name__)


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]


class AssistantRequest(BaseModel):
    workspace: Literal["community", "registry", "monitoring", "evidence", "services"] = "community"
    messages: list[Turn] = Field(min_length=1, max_length=9)


def event(kind, **data):
    return json.dumps({"type": kind, **data}) + "\n"


def configured_provider(settings):
    if settings.assistant_mode == "model" and settings.assistant_model.strip():
        return OpenAICompatibleProvider(settings)
    return None


@router.get("/status")
def assistant_status(_user: AuthenticatedUser = Depends(get_current_user)):
    settings = get_settings()
    return {"mode": "model" if configured_provider(settings) else "live"}


@router.post("/chat")
def chat(payload: AssistantRequest, user: AuthenticatedUser = Depends(get_current_user),
         db: Session = Depends(get_db)):
    if payload.messages[-1].role != "user":
        raise HTTPException(422, "End the conversation with a question.")
    question = payload.messages[-1].content
    facts, sources, guide, now = retrieve(db, user, payload.workspace, question)
    db.rollback()  # Release the read transaction before streaming over the network.
    evidence = {"facts": facts, "sources": sources, "retrieved_at": now.isoformat(), "guide": guide}
    settings = get_settings()
    provider = configured_provider(settings)
    messages = [turn.model_dump() for turn in payload.messages]

    def stream():
        yield event("sources", mode="model" if provider else "live", sources=sources, retrieved_at=now.isoformat())
        if provider:
            try:
                remaining = 8000
                for chunk in provider.stream(messages, evidence):
                    yield event("text", text=chunk[:remaining])
                    remaining -= len(chunk)
                    if remaining <= 0:
                        break
                if remaining < 8000:
                    yield event("done")
                    return
            except Exception as error:
                logger.warning("Assistant provider failed (%s)", type(error).__name__)
            yield event("fallback", message="Model reply unavailable. Switching to live-data mode.")
        yield event("text", text=live_answer(facts, guide, question))
        yield event("done")

    return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})
