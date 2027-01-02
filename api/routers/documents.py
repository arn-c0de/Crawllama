"""Local documents the agent can search. They are shared by all users of the installation."""
import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import AfterValidator, BaseModel, Field, model_validator

from api import runtime
from api.dependencies import ADMIN_READ, ADMIN_WRITE, get_principal_id
from api.errors import http_errors, require_available
from api.sessions import principal_file_name
from tools.document_text import UnreadableDocument, extract_text
from tools.documents import IndexFull, UploadConflict, UploadEmpty, UploadPart
from tools.rag_search import EMBEDDING_ERROR, EmbeddingUnavailable
from tools.vector_index import VectorIndex

router = APIRouter(prefix="/documents", tags=["documents"])
logger = logging.getLogger("crawllama")

MAX_PART_CHARS = 40_000
MAX_PARTS = 100
MAX_PASSAGES = 50_000
_converting = asyncio.Semaphore(1)  # one file at a time: reading a PDF keeps a core busy


def _name(value: str) -> str:
    name = " ".join(value.split())
    if not name or not name.isprintable():
        raise ValueError("Invalid document name")
    return name


Name = Annotated[str, AfterValidator(_name)]


class DocumentPart(BaseModel):
    name: Name = Field(..., min_length=1, max_length=200)
    text: str = Field(..., max_length=MAX_PART_CHARS)
    part: int = Field(0, ge=0, lt=MAX_PARTS)
    parts: int = Field(1, ge=1, le=MAX_PARTS)
    upload: str | None = Field(None, pattern=r"^[0-9a-f]{32}$", description="ID returned for the first part")

    @model_validator(mode="after")
    def _consistent(self):
        if self.part >= self.parts or (self.part == 0) != (self.upload is None):
            raise ValueError("Invalid part number")
        return self


class DocumentRemoval(BaseModel):
    name: Name = Field(..., min_length=1, max_length=200)
    upload: str | None = Field(None, pattern=r"^[0-9a-f]{32}$", description="Only this unfinished upload")


def _index() -> VectorIndex:
    agent = require_available(runtime.agent, "Agent not available")
    manager = agent.tool_registry.rag_manager
    if manager is None or manager.collection is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Local document search is switched off or not available")
    return manager.collection


def _forget_cached_answers() -> None:
    """Cached answers may quote a document that has just been changed or deleted."""
    cache = getattr(runtime.agent, "cache", None)
    if cache is not None:
        try:
            cache.clear()
        except Exception as exc:
            logger.warning("Document change saved but response cache invalidation failed (%s)", type(exc).__name__)


@router.get("", dependencies=ADMIN_READ)
async def list_documents():
    """Indexed documents with their size."""
    with http_errors("Failed to list the documents"):
        return {"documents": await runtime.run_agent_operation(lambda: _index().sources())}


@router.post("", dependencies=ADMIN_WRITE)
async def add_document(request: DocumentPart, principal_id: str = Depends(get_principal_id)):
    """Index a text document. Long ones are sent in parts.

    The last part replaces an earlier document with the same name.
    """
    def add() -> dict:
        index = _index()
        part = UploadPart(request.name, principal_file_name(principal_id), request.text,
                          request.part, request.parts, request.upload)
        try:
            upload = index.upload_part(part, max_passages=MAX_PASSAGES)
        except UploadConflict as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "The document upload is out of sync. Start it again.") from exc
        except UploadEmpty as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is empty") from exc
        except EmbeddingUnavailable as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, EMBEDDING_ERROR) from exc
        except IndexFull as exc:
            raise HTTPException(
                status.HTTP_507_INSUFFICIENT_STORAGE, "The document index is full. Delete documents first."
            ) from exc
        except Exception as exc:
            logger.warning("Document indexing failed (%s)", type(exc).__name__)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The document could not be indexed.") from exc
        if request.part == request.parts - 1:
            _forget_cached_answers()
        return {"upload": upload}

    with http_errors("Failed to add the document"):
        return await runtime.run_agent_operation(add)


@router.post("/text", dependencies=ADMIN_WRITE)
async def document_text(request: Request):
    """Convert a PDF or Word file, sent as the request body, to text.

    Nothing is saved. The page adds the text like that of any other document.
    """
    data = await request.body()
    with http_errors("Failed to read the file"):
        try:
            async with _converting:
                return {"text": await asyncio.to_thread(extract_text, data)}
        except UnreadableDocument as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.delete("", dependencies=ADMIN_WRITE)
async def delete_document(request: DocumentRemoval, principal_id: str = Depends(get_principal_id)):
    """Remove a document from the index."""
    def remove() -> int:
        index = _index()
        if request.upload is not None:
            return index.cancel_upload(request.name, request.upload, principal_file_name(principal_id))
        removed = index.remove_source(request.name)
        if removed:
            _forget_cached_answers()
        return removed

    with http_errors("Failed to delete the document"):
        removed = await runtime.run_agent_operation(remove)
        if not removed and request.upload is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
        return {"removed": removed}
