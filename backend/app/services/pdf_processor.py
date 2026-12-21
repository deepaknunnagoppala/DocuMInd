from dataclasses import dataclass
from io import BytesIO
from pypdf import PdfReader


@dataclass
class TextChunk:
    """Represents a single text chunk extracted from a PDF page."""

    chunk_index: int
    page_number: int
    content: str


def _split_text(text: str, chunk_size: int = 900, overlap: int = 150) -> list[str]:
    """Split text into overlapping chunks, preferring sentence/whitespace boundaries."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    length = len(cleaned)

    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            # Try to break at a sentence boundary or space near the end
            split_at = cleaned.rfind(". ", start + chunk_size // 2, end)
            if split_at != -1:
                end = split_at + 1
            else:
                space_at = cleaned.rfind(" ", start + chunk_size // 2, end)
                if space_at != -1:
                    end = space_at

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= length:
            break
        start = max(end - overlap, start + 1)

    return chunks


def extract_pdf_chunks(
    file_bytes: bytes,
    chunk_size: int = 900,
    overlap: int = 150,
) -> tuple[int, list[TextChunk]]:
    """Extract text chunks with 1-based page numbers from raw PDF bytes."""
    reader = PdfReader(BytesIO(file_bytes))
    page_count = len(reader.pages)
    chunks: list[TextChunk] = []
    chunk_index = 0

    for page_idx, page in enumerate(reader.pages, start=1):
        raw_text = page.extract_text() or ""
        for piece in _split_text(raw_text, chunk_size=chunk_size, overlap=overlap):
            chunks.append(
                TextChunk(
                    chunk_index=chunk_index,
                    page_number=page_idx,
                    content=piece,
                )
            )
            chunk_index += 1

    return page_count, chunks

