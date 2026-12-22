import json
from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.services.rag_service import ConfigurationError, RagService

settings = get_settings()
app = FastAPI(title="Chat with PDF RAG API", version="1.2.0")

configured_origins = [
    origin.strip()
    for origin in settings.frontend_origin.split(",")
    if origin.strip()
]
allowed_origins = list(
    dict.fromkeys([*configured_origins, "http://localhost:5173", "http://127.0.0.1:5173"])
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    document_id: str | None = None
    history: list[ChatMessage] = Field(default_factory=list)


@app.get("/")
def root():
    return {
        "service": "DocuMind Chat with PDF API",
        "status": "running",
        "health": "/api/health",
        "docs": "/docs",
    }


@app.get("/api/health")
def health_check():
    current = get_settings()
    return {
        "status": "ok",
        "supabase_configured": current.supabase_configured,
        "gemini_configured": current.gemini_configured,
        "ready": current.is_ready,
    }


@app.get("/api/me")
def get_me(user: AuthenticatedUser = Depends(get_current_user)):
    return {"id": user.id, "email": user.email}


@app.get("/api/documents")
def list_documents(user: AuthenticatedUser = Depends(get_current_user)):
    try:
        service = RagService(user_id=user.id, access_token=user.access_token)
        return {"documents": service.list_documents()}
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to list documents: {exc}") from exc


@app.post("/api/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(get_current_user),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files (.pdf) are supported.")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="PDF exceeds the 25 MB size limit.")

    try:
        service = RagService(user_id=user.id, access_token=user.access_token)
        document = service.ingest_pdf(file.filename, file_bytes)
        return {"document": document}
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to process PDF: {exc}") from exc


@app.delete("/api/documents/{document_id}")
def delete_document(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        service = RagService(user_id=user.id, access_token=user.access_token)
        service.delete_document(document_id)
        return {"deleted": True, "document_id": document_id}
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to delete document: {exc}") from exc


@app.get("/api/chat/history")
def get_chat_history(
    document_id: str | None = Query(default=None),
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        service = RagService(user_id=user.id, access_token=user.access_token)
        return {"messages": service.get_chat_history(document_id=document_id)}
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load history: {exc}") from exc


@app.delete("/api/chat/history")
def clear_chat_history(
    document_id: str | None = Query(default=None),
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        service = RagService(user_id=user.id, access_token=user.access_token)
        service.clear_chat_history(document_id=document_id)
        return {"cleared": True}
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to clear history: {exc}") from exc


@app.post("/api/chat")
def chat_with_pdf(
    payload: ChatRequest,
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        service = RagService(user_id=user.id, access_token=user.access_token)
        result = service.answer_question(
            question=payload.question,
            document_id=payload.document_id,
            history=[m.model_dump() for m in payload.history],
        )
        return result
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Chat failed: {exc}") from exc


@app.post("/api/chat/stream")
def stream_chat_with_pdf(
    payload: ChatRequest,
    user: AuthenticatedUser = Depends(get_current_user),
):
    service = RagService(user_id=user.id, access_token=user.access_token)

    def event_generator():
        try:
            yield from service.stream_answer(
                question=payload.question,
                document_id=payload.document_id,
                history=[m.model_dump() for m in payload.history],
            )
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
