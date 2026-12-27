"""HTTP API for the KnowledgeOps AI knowledge engine.

This is an initial local-development API. Add authentication and tenant-aware
authorization before exposing it to an untrusted network.
"""
from __future__ import annotations

import io
import os
from collections import Counter
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from document_processor import chunk_text, extract_text
from rag import generate_answer
from storage import delete_document, initialize_database, load_documents, save_documents
from vector_store import create_embeddings, search_documents

app = FastAPI(
    title="KnowledgeOps AI API",
    description="Document ingestion, semantic retrieval, and grounded Q&A.",
    version="0.1.0",
)

origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:3000,http://localhost:5173"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=4, ge=1, le=10)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_history: list[dict[str, str]] = Field(default_factory=list)


@app.on_event("startup")
def startup() -> None:
    initialize_database()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "knowledgeops-ai-api"}


@app.get("/documents")
def list_documents() -> dict[str, Any]:
    _, sources, _ = load_documents()
    counts = Counter(sources)
    return {
        "documents": [
            {"filename": filename, "chunk_count": count}
            for filename, count in sorted(counts.items())
        ],
        "total_documents": len(counts),
        "total_chunks": len(sources),
    }


@app.post("/documents")
async def upload_documents(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    chunks: list[str] = []
    sources: list[str] = []
    accepted_files: list[str] = []

    for upload in files:
        filename = upload.filename or "unnamed"
        if not filename.lower().endswith((".pdf", ".txt")):
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported file type: {filename}. Upload PDF or TXT files.",
            )
        raw = await upload.read()
        if not raw:
            continue
        file_like = io.BytesIO(raw)
        file_like.name = filename
        try:
            extracted = extract_text(file_like)
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail=f"Could not process {filename}: {exc}"
            ) from exc
        file_chunks = chunk_text(extracted)
        if file_chunks:
            chunks.extend(file_chunks)
            sources.extend([filename] * len(file_chunks))
            accepted_files.append(filename)

    if not chunks:
        raise HTTPException(status_code=422, detail="No readable text found in uploads.")

    try:
        embeddings = create_embeddings(chunks)
        save_documents(chunks, sources, embeddings)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Document indexing failed: {exc}") from exc

    return {
        "message": "Documents indexed successfully.",
        "files": accepted_files,
        "chunks_created": len(chunks),
    }


@app.delete("/documents/{filename}")
def remove_document(filename: str) -> dict[str, str]:
    delete_document(filename)
    return {"message": f"Deleted document: {filename}"}


@app.post("/search")
def search(request: SearchRequest) -> dict[str, Any]:
    documents, sources, embeddings = load_documents()
    if not documents:
        return {"results": []}
    try:
        results = search_documents(
            request.query,
            documents,
            embeddings,
            sources=sources,
            top_k=request.top_k,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Search failed: {exc}") from exc
    return {"results": results}


@app.post("/ask")
def ask(request: AskRequest) -> dict[str, Any]:
    documents, sources, embeddings = load_documents()
    if not documents:
        raise HTTPException(status_code=409, detail="Upload documents before asking questions.")
    try:
        results = search_documents(
            request.question, documents, embeddings, sources=sources, top_k=4
        )
        if not results:
            answer = "I cannot find sufficient evidence in the uploaded documents."
        else:
            answer = generate_answer(
                request.question, results, request.conversation_history
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Answer generation failed: {exc}") from exc
    return {"answer": answer, "sources": results}
