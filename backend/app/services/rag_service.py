import json
import re
import time
import uuid
from collections.abc import Iterator
from typing import Any
from google import genai
from google.genai import types
from supabase import Client, create_client

from app.config import Settings, get_settings
from app.services.pdf_processor import TextChunk, _split_text, extract_pdf_chunks

EMBEDDING_DIM = 768
EMBED_BATCH_SIZE = 20
INSERT_BATCH_SIZE = 50
MAX_EMBED_RETRIES = 3
PDF_BUCKET = "pdfs"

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
    """Coordinates PDF ingestion (with OCR fallback), storage, threads, and RAG chat."""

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
            # Also attach user JWT to Storage client so storage RLS policies pass
            try:
                client.storage.session.headers.update({"Authorization": f"Bearer {self.access_token}"})
            except Exception:
                pass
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

    def _ocr_pdf_with_gemini(self, file_bytes: bytes, page_count: int) -> list[TextChunk]:
        """Use Gemini multimodal PDF understanding as OCR fallback for scanned PDFs."""
        client = self._get_genai()
        ocr_prompt = (
            "Extract all readable text from this scanned PDF page by page. "
            "Prefix each page's content with an exact marker like '=== PAGE 1 ===', '=== PAGE 2 ===', etc. "
            "Preserve headings, tables, and key numbers accurately. Do not summarize."
        )
        response = client.models.generate_content(
            model=self.settings.gemini_chat_model,
            contents=[
                types.Part.from_bytes(data=file_bytes, mime_type="application/pdf"),
                ocr_prompt,
            ],
            config=types.GenerateContentConfig(temperature=0.1),
        )
        raw_text = (response.text or "").strip()
        if not raw_text:
            return []

        chunks: list[TextChunk] = []
        chunk_index = 0
        sections = re.split(r"===\s*PAGE\s+(\d+)\s*===", raw_text, flags=re.IGNORECASE)

        if len(sections) > 1:
            # sections alternates: [prefix, page_num, page_text, page_num, page_text, ...]
            for idx in range(1, len(sections), 2):
                page_num = min(max(int(sections[idx]), 1), max(page_count, 1))
                page_text = sections[idx + 1] if idx + 1 < len(sections) else ""
                for piece in _split_text(page_text, chunk_size=1400, overlap=200):
                    chunks.append(TextChunk(chunk_index=chunk_index, page_number=page_num, content=piece))
                    chunk_index += 1
        else:
            for piece in _split_text(raw_text, chunk_size=1400, overlap=200):
                chunks.append(TextChunk(chunk_index=chunk_index, page_number=1, content=piece))
                chunk_index += 1

        return chunks

    def ingest_pdf(self, filename: str, file_bytes: bytes) -> dict[str, Any]:
        """Extract text (with Gemini OCR fallback), store PDF in Supabase Storage, and index chunks."""
        page_count, chunks = extract_pdf_chunks(file_bytes, chunk_size=1400, overlap=200)
        if not chunks:
            chunks = self._ocr_pdf_with_gemini(file_bytes, page_count)
        if not chunks:
            raise ValueError("Could not extract any readable text from this PDF, even with OCR.")

        supabase = self._get_supabase()
        embeddings = self.embed_texts([c.content for c in chunks], task_type="RETRIEVAL_DOCUMENT")

        doc_uuid = str(uuid.uuid4())
        storage_path: str | None = f"{self.user_id}/{doc_uuid}.pdf"
        try:
            supabase.storage.from_(PDF_BUCKET).upload(
                storage_path,
                file_bytes,
                {"content-type": "application/pdf", "upsert": "true"},
            )
        except Exception:
            # Non-fatal if bucket hasn't been created yet; RAG still works without side-by-side preview
            storage_path = None

        doc_res = (
            supabase.table("pdf_documents")
            .insert(
                {
                    "id": doc_uuid,
                    "user_id": self.user_id,
                    "filename": filename,
                    "file_size": len(file_bytes),
                    "page_count": page_count,
                    "chunk_count": len(chunks),
                    "storage_path": storage_path,
                }
            )
            .execute()
        )
        if not doc_res.data:
            raise RuntimeError("Failed to create document record in Supabase.")

        document = doc_res.data[0]
        rows = [
            {
                "user_id": self.user_id,
                "document_id": doc_uuid,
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
            supabase.table("pdf_documents").delete().eq("id", doc_uuid).eq("user_id", self.user_id).execute()
            raise

        return document

    def list_documents(self) -> list[dict[str, Any]]:
        """List all uploaded PDFs owned by the authenticated user."""
        supabase = self._get_supabase()
        res = (
            supabase.table("pdf_documents")
            .select("id, filename, file_size, page_count, chunk_count, storage_path, created_at")
            .eq("user_id", self.user_id)
            .order("created_at", desc=True)
            .execute()
        )
        return res.data or []

    def get_document_signed_url(self, document_id: str) -> str:
        """Create a short-lived signed URL for viewing a user's PDF in the browser."""
        supabase = self._get_supabase()
        res = (
            supabase.table("pdf_documents")
            .select("storage_path")
            .eq("id", document_id)
            .eq("user_id", self.user_id)
            .limit(1)
            .execute()
        )
        rows = res.data or []
        if not rows or not rows[0].get("storage_path"):
            raise ValueError("PDF preview is not available for this document (re-upload to enable preview).")

        signed = supabase.storage.from_(PDF_BUCKET).create_signed_url(rows[0]["storage_path"], 3600)
        url = signed.get("signedURL") or signed.get("signedUrl")
        if not url:
            raise RuntimeError("Failed to generate signed PDF URL.")
        return url

    def delete_document(self, document_id: str) -> None:
        """Delete a user's document, its Storage object, and cascade-delete its chunks."""
        supabase = self._get_supabase()
        res = (
            supabase.table("pdf_documents")
            .select("storage_path")
            .eq("id", document_id)
            .eq("user_id", self.user_id)
            .limit(1)
            .execute()
        )
        rows = res.data or []
        if rows and rows[0].get("storage_path"):
            try:
                supabase.storage.from_(PDF_BUCKET).remove([rows[0]["storage_path"]])
            except Exception:
                pass
        supabase.table("pdf_documents").delete().eq("id", document_id).eq("user_id", self.user_id).execute()

    # ---- Chat Threads & History ----

    def list_threads(self, document_id: str | None = None) -> list[dict[str, Any]]:
        """List chat threads for the user and selected document scope."""
        supabase = self._get_supabase()
        query = (
            supabase.table("pdf_chat_threads")
            .select("id, document_id, title, created_at, updated_at")
            .eq("user_id", self.user_id)
        )
        if document_id:
            query = query.eq("document_id", document_id)
        else:
            query = query.is_("document_id", "null")
        res = query.order("updated_at", desc=True).limit(50).execute()
        return res.data or []

    def create_thread(self, document_id: str | None = None, title: str = "New Chat") -> dict[str, Any]:
        """Create a new chat thread."""
        supabase = self._get_supabase()
        res = (
            supabase.table("pdf_chat_threads")
            .insert(
                {
                    "user_id": self.user_id,
                    "document_id": document_id,
                    "title": title[:80],
                }
            )
            .execute()
        )
        if not res.data:
            raise RuntimeError("Failed to create chat thread.")
        return res.data[0]

    def delete_thread(self, thread_id: str) -> None:
        """Delete a chat thread and its messages."""
        supabase = self._get_supabase()
        supabase.table("pdf_chat_threads").delete().eq("id", thread_id).eq("user_id", self.user_id).execute()

    def get_chat_history(
        self,
        document_id: str | None = None,
        thread_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Load persisted chat messages for a thread or document scope."""
        supabase = self._get_supabase()
        query = (
            supabase.table("pdf_chat_messages")
            .select("id, role, content, sources, document_id, thread_id, created_at")
            .eq("user_id", self.user_id)
        )
        if thread_id:
            query = query.eq("thread_id", thread_id)
        elif document_id:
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
        thread_id: str | None = None,
        sources: list[dict[str, Any]] | None = None,
    ) -> None:
        """Persist a single chat message to Supabase and bump thread timestamp/title."""
        supabase = self._get_supabase()
        payload: dict[str, Any] = {
            "user_id": self.user_id,
            "document_id": document_id,
            "role": role,
            "content": content,
            "sources": sources or [],
        }
        if thread_id:
            payload["thread_id"] = thread_id
        supabase.table("pdf_chat_messages").insert(payload).execute()

        if thread_id and role == "user":
            try:
                snippet = " ".join(content.split())[:48]
                supabase.table("pdf_chat_threads").update(
                    {"title": snippet or "Chat"}
                ).eq("id", thread_id).eq("user_id", self.user_id).eq("title", "New Chat").execute()
            except Exception:
                pass

    def clear_chat_history(
        self,
        document_id: str | None = None,
        thread_id: str | None = None,
    ) -> None:
        """Delete persisted chat history for a thread or document scope."""
        supabase = self._get_supabase()
        query = supabase.table("pdf_chat_messages").delete().eq("user_id", self.user_id)
        if thread_id:
            query = query.eq("thread_id", thread_id)
        elif document_id:
            query = query.eq("document_id", document_id)
        else:
            query = query.is_("document_id", "null")
        query.execute()

    # ---- RAG Retrieval & Generation ----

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
        thread_id: str | None = None,
        history: list[dict[str, str]] | None = None,
        match_count: int = 8,
    ) -> Iterator[str]:
        """Stream RAG answer tokens as Server-Sent Events and persist the conversation."""
        self.save_chat_message("user", question, document_id=document_id, thread_id=thread_id)

        client = self._get_genai()
        prompt, sources = self._prepare_rag_context(question, document_id, history, match_count)

        yield f"data: {json.dumps({'type': 'sources', 'sources': sources})}\n\n"

        if prompt is None:
            fallback = (
                "I couldn't find relevant information in your uploaded PDF(s) to answer that question. "
                "Try rephrasing or uploading a document that covers this topic."
            )
            self.save_chat_message(
                "assistant", fallback, document_id=document_id, thread_id=thread_id, sources=[]
            )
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
        self.save_chat_message(
            "assistant", answer_text, document_id=document_id, thread_id=thread_id, sources=sources
        )
        yield f"data: {json.dumps({'type': 'done'})}\n\n"
