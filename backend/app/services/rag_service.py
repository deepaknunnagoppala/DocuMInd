import json
import re
import time
from collections.abc import Iterator
from typing import Any
from google import genai
from google.genai import types
from supabase import Client, create_client

from app.config import Settings, get_settings
from app.services.pdf_processor import extract_pdf_chunks

EMBEDDING_DIM = 768
EMBED_BATCH_SIZE = 20
INSERT_BATCH_SIZE = 50
MAX_EMBED_RETRIES = 3

SYSTEM_INSTRUCTION = (
    "You are a thorough, helpful PDF research assistant. Answer the user's question using ONLY "
    "the provided PDF context excerpts. Provide a clear, well-structured, and informative response: "
    "start with a direct summary, then explain the key points, facts, or steps in detail using "
    "bullet points or short sections when helpful. Cite sources inline like [Source 1] or (Page X). "
    "If the context does not contain enough information, clearly state what is missing instead of guessing."
)


class ConfigurationError(RuntimeError):
    """Raised when required Supabase or Gemini credentials are missing."""


class RagService:
    """Coordinates PDF ingestion, user-scoped vector storage in Supabase, and RAG chat via Gemini."""

    def __init__(
        self,
        user_id: str,
        access_token: str,
        settings: Settings | None = None,
    ) -> None:
        self.user_id = user_id
        self.access_token = access_token
        self.settings = settings or get_settings()
        self._supabase: Client | None = None
        self._genai: genai.Client | None = None

    def _get_supabase(self) -> Client:
        if not self.settings.supabase_configured:
            raise ConfigurationError(
                "Supabase is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY in backend/.env."
            )
        if self._supabase is None:
            client = create_client(self.settings.supabase_url, self.settings.supabase_key)
            client.postgrest.auth(self.access_token)
            self._supabase = client
        return self._supabase

    def _get_genai(self) -> genai.Client:
        if not self.settings.gemini_configured:
            raise ConfigurationError(
                "Gemini API is not configured. Set GEMINI_API_KEY in backend/.env."
            )
        if self._genai is None:
            self._genai = genai.Client(api_key=self.settings.gemini_api_key)
        return self._genai

    def embed_texts(self, texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]:
        """Generate 768-dimensional embeddings using Gemini, with automatic 429 rate-limit retry."""
        client = self._get_genai()
        embeddings: list[list[float]] = []

        for i in range(0, len(texts), EMBED_BATCH_SIZE):
            batch = texts[i : i + EMBED_BATCH_SIZE]
            for attempt in range(MAX_EMBED_RETRIES + 1):
                try:
                    response = client.models.embed_content(
                        model=self.settings.gemini_embedding_model,
                        contents=batch,
                        config=types.EmbedContentConfig(
                            task_type=task_type,
                            output_dimensionality=EMBEDDING_DIM,
                        ),
                    )
                    for emb in response.embeddings:
                        embeddings.append(list(emb.values))
                    break
                except Exception as exc:
                    msg = str(exc)
                    is_rate_limit = "429" in msg or "RESOURCE_EXHAUSTED" in msg
                    if not is_rate_limit or attempt >= MAX_EMBED_RETRIES:
                        raise
                    match = re.search(r"retry in (\d+(?:\.\d+)?)s", msg, re.IGNORECASE)
                    wait_seconds = float(match.group(1)) + 2.0 if match else 50.0
                    time.sleep(min(wait_seconds, 65.0))

        return embeddings

    def ingest_pdf(self, filename: str, file_bytes: bytes) -> dict[str, Any]:
        """Extract text from a PDF, embed chunks, and store everything under the current user."""
        page_count, chunks = extract_pdf_chunks(file_bytes, chunk_size=1400, overlap=200)
        if not chunks:
            raise ValueError(
                "No extractable text found in this PDF. Scanned/image-only PDFs require OCR."
            )

        supabase = self._get_supabase()
        embeddings = self.embed_texts([c.content for c in chunks], task_type="RETRIEVAL_DOCUMENT")

        doc_res = (
            supabase.table("pdf_documents")
            .insert(
                {
                    "user_id": self.user_id,
                    "filename": filename,
                    "file_size": len(file_bytes),
                    "page_count": page_count,
                    "chunk_count": len(chunks),
                }
            )
            .execute()
        )
        if not doc_res.data:
            raise RuntimeError("Failed to create document record in Supabase.")

        document = doc_res.data[0]
        document_id = document["id"]

        rows = [
            {
                "user_id": self.user_id,
                "document_id": document_id,
                "chunk_index": chunk.chunk_index,
                "page_number": chunk.page_number,
                "content": chunk.content,
                "embedding": embedding,
            }
            for chunk, embedding in zip(chunks, embeddings)
        ]

        try:
            for i in range(0, len(rows), INSERT_BATCH_SIZE):
                supabase.table("pdf_document_chunks").insert(rows[i : i + INSERT_BATCH_SIZE]).execute()
        except Exception:
            supabase.table("pdf_documents").delete().eq("id", document_id).eq("user_id", self.user_id).execute()
            raise

        return document

    def list_documents(self) -> list[dict[str, Any]]:
        """List all uploaded PDFs owned by the authenticated user."""
        supabase = self._get_supabase()
        res = (
            supabase.table("pdf_documents")
            .select("id, filename, file_size, page_count, chunk_count, created_at")
            .eq("user_id", self.user_id)
            .order("created_at", desc=True)
            .execute()
        )
        return res.data or []

    def delete_document(self, document_id: str) -> None:
        """Delete a user's document and cascade-delete its chunks."""
        supabase = self._get_supabase()
        supabase.table("pdf_documents").delete().eq("id", document_id).eq("user_id", self.user_id).execute()

    def get_chat_history(self, document_id: str | None = None) -> list[dict[str, Any]]:
        """Load persisted chat messages for the current user and selected document scope."""
        supabase = self._get_supabase()
        query = (
            supabase.table("pdf_chat_messages")
            .select("id, role, content, sources, document_id, created_at")
            .eq("user_id", self.user_id)
        )
        if document_id:
            query = query.eq("document_id", document_id)
        else:
            query = query.is_("document_id", "null")

        res = query.order("created_at", desc=False).limit(100).execute()
        return res.data or []

    def save_chat_message(
        self,
        role: str,
        content: str,
        document_id: str | None = None,
        sources: list[dict[str, Any]] | None = None,
    ) -> None:
        """Persist a single chat message to Supabase."""
        supabase = self._get_supabase()
        supabase.table("pdf_chat_messages").insert(
            {
                "user_id": self.user_id,
                "document_id": document_id,
                "role": role,
                "content": content,
                "sources": sources or [],
            }
        ).execute()

    def clear_chat_history(self, document_id: str | None = None) -> None:
        """Delete persisted chat history for the current user and selected document scope."""
        supabase = self._get_supabase()
        query = supabase.table("pdf_chat_messages").delete().eq("user_id", self.user_id)
        if document_id:
            query = query.eq("document_id", document_id)
        else:
            query = query.is_("document_id", "null")
        query.execute()

    def _prepare_rag_context(
        self,
        question: str,
        document_id: str | None = None,
        history: list[dict[str, str]] | None = None,
        match_count: int = 8,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """Embed the query, retrieve matching chunks, and build the grounded prompt."""
        supabase = self._get_supabase()
        query_embedding = self.embed_texts([question], task_type="RETRIEVAL_QUERY")[0]

        rpc_params: dict[str, Any] = {
            "query_embedding": query_embedding,
            "match_count": match_count,
            "similarity_threshold": 0.25,
        }
        if document_id:
            rpc_params["filter_document_id"] = document_id

        matches_res = supabase.rpc("match_document_chunks", rpc_params).execute()
        matches = matches_res.data or []

        if not matches:
            return None, []

        context_blocks = [
            f"[Source {idx} | File: {m['filename']} | Page {m['page_number']}]\n{m['content']}"
            for idx, m in enumerate(matches, start=1)
        ]
        context_text = "\n\n---\n\n".join(context_blocks)

        history_text = ""
        if history:
            recent = history[-6:]
            history_lines = [
                f"{msg.get('role', 'user').capitalize()}: {msg.get('content', '')}"
                for msg in recent
                if msg.get("content")
            ]
            if history_lines:
                history_text = "Recent conversation:\n" + "\n".join(history_lines) + "\n\n"

        prompt = (
            f"{history_text}"
            f"PDF Context Excerpts:\n{context_text}\n\n"
            f"User Question: {question}"
        )

        sources = [
            {
                "id": m["id"],
                "document_id": m["document_id"],
                "filename": m["filename"],
                "page_number": m["page_number"],
                "similarity": round(float(m["similarity"]), 3),
                "excerpt": m["content"],
            }
            for m in matches
        ]

        return prompt, sources

    def answer_question(
        self,
        question: str,
        document_id: str | None = None,
        history: list[dict[str, str]] | None = None,
        match_count: int = 8,
    ) -> dict[str, Any]:
        """Retrieve relevant PDF chunks from Supabase and generate a grounded answer."""
        client = self._get_genai()
        prompt, sources = self._prepare_rag_context(question, document_id, history, match_count)

        if prompt is None:
            return {
                "answer": (
                    "I couldn't find relevant information in your uploaded PDF(s) to answer that question. "
                    "Try rephrasing or uploading a document that covers this topic."
                ),
                "sources": [],
            }

        response = client.models.generate_content(
            model=self.settings.gemini_chat_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                temperature=0.2,
            ),
        )

        return {
            "answer": response.text or "No response generated.",
            "sources": sources,
        }

    def stream_answer(
        self,
        question: str,
        document_id: str | None = None,
        history: list[dict[str, str]] | None = None,
        match_count: int = 8,
    ) -> Iterator[str]:
        """Stream RAG answer tokens as Server-Sent Events and persist the conversation."""
        self.save_chat_message("user", question, document_id=document_id)

        client = self._get_genai()
        prompt, sources = self._prepare_rag_context(question, document_id, history, match_count)

        yield f"data: {json.dumps({'type': 'sources', 'sources': sources})}\n\n"

        if prompt is None:
            fallback = (
                "I couldn't find relevant information in your uploaded PDF(s) to answer that question. "
                "Try rephrasing or uploading a document that covers this topic."
            )
            self.save_chat_message("assistant", fallback, document_id=document_id, sources=[])
            yield f"data: {json.dumps({'type': 'token', 'text': fallback})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"
            return

        full_text: list[str] = []
        stream = client.models.generate_content_stream(
            model=self.settings.gemini_chat_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                temperature=0.2,
            ),
        )

        for chunk in stream:
            text = getattr(chunk, "text", None)
            if text:
                full_text.append(text)
                yield f"data: {json.dumps({'type': 'token', 'text': text})}\n\n"

        answer_text = "".join(full_text) or "No response generated."
        self.save_chat_message("assistant", answer_text, document_id=document_id, sources=sources)
        yield f"data: {json.dumps({'type': 'done'})}\n\n"
