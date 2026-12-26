import importlib
import io
import os
import re
import time
import uuid
import base64
import logging
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import List, Optional, Sequence, Iterator, Iterable, Tuple, Union, Dict, Any

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
import asyncio
import json as _json
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout

from ai.vision import vision_transcribe
from config.settings import get_runtime_dir, set_subject_name, RequestConfig
from ai.orchestrator import Orchestrator
from apollo.agent.structured_llm import error_frames, error_label
from config.weights import WEIGHT_MIN, WEIGHT_MAX, get_env_weights
from ai.main_ai import (
    extract_keywords,
    parse_question,
    solve_with_bundle,
    solve_with_bundle_stream,
    format_answer,
)
from config.contracts import ParsedTask
from citations.formatter import format_citations
from knowledge.teacher_weekly import TeacherWeeklyStorage
from workspaces.manager import (
    WorkspaceConfigError,
    WorkspaceNotFound,
    WorkspaceError,
    build_workspace_manager,
)
from auth import (
    AuthContext,
    auto_enroll_student_membership,
    has_membership,
    resolve_auth_context,
    validate_required_env,
)
from database.models import ChatMessage
from database.session import get_async_session, run_async
from inputs.live.routes import create_live_router
from inputs.speech.routes import create_speech_router
from inputs.validation import validation_error_response
from inputs.work.context import earlier_reading
from inputs.work.schema import WorkIn
from inputs.work.store import latest_reading
from inputs.work.turn import WorkTurn, error_event, read_turn, save_turn
from chats.service import (
    append_turn,
    build_memory_context,
    get_chat_session_for_user,
    get_or_create_chat_session_for_user,
    list_recent_turns,
    refresh_memory_summary,
)
from apollo.api import (
    router as apollo_router,
    register_exception_handlers as _register_apollo_exception_handlers,
)

try:  # pragma: no cover - optional dependency detection
    importlib.import_module("python_multipart")
    _HAS_MULTIPART = True
except ModuleNotFoundError:  # pragma: no cover
    _HAS_MULTIPART = False

# Load environment variables from .env if present (python-dotenv preferred),
# with a minimal fallback parser so local dev works without extra deps.
try:  # pragma: no cover - convenience
    from dotenv import load_dotenv  # type: ignore

    load_dotenv(override=True)
except Exception:

    def _load_env_fallback() -> None:
        try:
            repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
            env_path = os.path.join(repo_root, ".env")
            if not os.path.isfile(env_path):
                return
            with open(env_path, "r", encoding="utf-8") as fh:
                for line in fh:
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    if "=" not in s:
                        continue
                    key, val = s.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"').strip("'")
                    os.environ[key] = val
        except Exception:
            pass

    _load_env_fallback()

log = logging.getLogger("ai_ta_server")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


# -------- Models --------
class AttachmentIn(BaseModel):
    name: str
    mime: str = Field(..., description="e.g., image/png")
    data_url: str = Field(..., description="data:<mime>;base64,<...>")


_teacher_storage: Optional[TeacherWeeklyStorage] = None
try:
    TEACHER_TOTAL_WEEKS = int(os.getenv("TEACHER_TOTAL_WEEKS", "16"))
except ValueError:
    TEACHER_TOTAL_WEEKS = 16


def _get_teacher_storage() -> TeacherWeeklyStorage:
    global _teacher_storage
    if _teacher_storage is None:
        base_dir = os.getenv("TEACHER_WEEKS_DIR")
        _teacher_storage = TeacherWeeklyStorage(base_dir=base_dir, total_weeks=TEACHER_TOTAL_WEEKS)
    return _teacher_storage


_workspace_manager = None


def _get_workspace_manager():
    """Return the workspace manager, creating it lazily on first call."""
    global _workspace_manager
    if _workspace_manager is None:
        try:
            _workspace_manager = build_workspace_manager()
        except WorkspaceConfigError as exc:
            log.error("Failed to initialize workspace manager: %s", exc)
            raise
    return _workspace_manager


class AskRequest(BaseModel):
    question: str
    chat_id: str = Field(..., min_length=1, max_length=200)
    search_space_id: int = Field(..., gt=0)
    class_name: Optional[str] = Field(
        default=None,
        alias="class",
        description="Deprecated: class identifier is ignored by ask endpoints; use search_space_id.",
    )
    course_id: Optional[str] = None
    doc_sets: Optional[List[str]] = Field(
        default=None,
        description="Deprecated: doc_sets overrides are ignored; configure materials via class workspace.",
    )
    attachments: Optional[List[AttachmentIn]] = Field(default_factory=list)
    alias_miner: Optional[bool] = None
    proximity: Optional[bool] = None
    prf: Optional[bool] = None
    def_bias: Optional[bool] = None
    sanitize: Optional[bool] = None

    class Config:
        allow_population_by_field_name = True


class AskStreamRequest(AskRequest):
    work: Optional[WorkIn] = None


class UploadOut(BaseModel):
    id: str
    week: int
    kind: str
    title: str
    status: Optional[str] = None
    uploaded_at: Optional[str] = None
    source_name: Optional[str] = None
    page_count: Optional[int] = None
    index_path: Optional[str] = None
    doc_id: Optional[str] = None
    material_id: Optional[str] = None
    error_message: Optional[str] = None
    warning_count: int = 0
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    ocr_provider: Optional[str] = None
    ocr_summary: Dict[str, Any] = Field(default_factory=dict)


class TeacherSectionOut(BaseModel):
    latest: Optional[UploadOut]
    history: List[UploadOut]


class TeacherWeekOut(BaseModel):
    week: int
    notes: TeacherSectionOut
    slides: TeacherSectionOut


class WeightBoundsOut(BaseModel):
    min: float = Field(..., ge=0.0)
    max: float = Field(..., gt=0.0)


class RetrievalWeightValues(BaseModel):
    textbook: float = Field(..., ge=WEIGHT_MIN, le=WEIGHT_MAX)
    slides: float = Field(..., ge=WEIGHT_MIN, le=WEIGHT_MAX)
    notes: float = Field(..., ge=WEIGHT_MIN, le=WEIGHT_MAX)
    homework: float = Field(..., ge=WEIGHT_MIN, le=WEIGHT_MAX)
    exams: float = Field(..., ge=WEIGHT_MIN, le=WEIGHT_MAX)
    other: float = Field(..., ge=WEIGHT_MIN, le=WEIGHT_MAX)

    def to_dict(self) -> Dict[str, float]:
        return {
            "textbook": self.textbook,
            "slides": self.slides,
            "notes": self.notes,
            "homework": self.homework,
            "exams": self.exams,
            "other": self.other,
        }


class TeacherRetrievalWeightsOut(BaseModel):
    search_space_id: int
    course: str
    weights: RetrievalWeightValues
    defaults: RetrievalWeightValues
    bounds: WeightBoundsOut


class TeacherRetrievalWeightsUpdateIn(BaseModel):
    search_space_id: int = Field(..., gt=0)
    weights: RetrievalWeightValues


class TeacherCourseOut(BaseModel):
    search_space_id: int
    course: str
    slug: str
    current_week: int
    weeks: List[TeacherWeekOut]
    # Course-wide textbook (not pinned to a week). Always present; empty section
    # when no textbook has been uploaded.
    textbook: TeacherSectionOut


class TeacherCurrentWeekIn(BaseModel):
    search_space_id: int = Field(..., gt=0)
    current_week: int = Field(..., ge=1, le=TEACHER_TOTAL_WEEKS)

    class Config:
        allow_population_by_field_name = True


# -------- Utils --------
DATA_URL_RE = re.compile(r"^data:(?P<mime>[^;]+);base64,(?P<data>.+)$", re.DOTALL)


def _serialize_upload(entry: Optional[Dict[str, Any]]) -> Optional[UploadOut]:
    if not isinstance(entry, dict):
        return None
    try:
        return UploadOut(**entry)
    except Exception:
        log.warning("Failed to serialize teacher upload entry")
        return None


def _serialize_section(section: Optional[Dict[str, Any]]) -> TeacherSectionOut:
    latest = _serialize_upload((section or {}).get("latest"))
    history_raw = (section or {}).get("history") or []
    history: List[UploadOut] = []
    for item in history_raw:
        serialized = _serialize_upload(item)
        if serialized:
            history.append(serialized)
    return TeacherSectionOut(latest=latest, history=history)


def _serialize_course_payload(payload: Dict[str, Any]) -> TeacherCourseOut:
    weeks_out: List[TeacherWeekOut] = []
    for block in payload.get("weeks", []):
        if not isinstance(block, dict):
            continue
        week_num = int(block.get("week", 0) or 0)
        notes = _serialize_section(block.get("notes"))
        slides = _serialize_section(block.get("slides"))
        weeks_out.append(TeacherWeekOut(week=week_num, notes=notes, slides=slides))
    weeks_out.sort(key=lambda w: w.week)
    # Tolerate payloads without a textbook key — serialize to an empty section.
    textbook = _serialize_section(payload.get("textbook"))
    return TeacherCourseOut(
        search_space_id=int(payload.get("search_space_id", 0) or 0),
        course=str(payload.get("course", "")),
        slug=str(payload.get("slug", "")),
        current_week=int(payload.get("current_week", 1) or 1),
        weeks=weeks_out,
        textbook=textbook,
    )


def _resolve_request_auth(request: Request) -> AuthContext:
    try:
        return resolve_auth_context(request)
    except HTTPException:
        raise
    except RuntimeError as exc:
        log.error("Auth config validation failed: %s", exc)
        raise HTTPException(status_code=500, detail="Server auth configuration error")


def _require_course_membership(
    request: Request,
    *,
    search_space_id: int,
    role: Optional[str] = None,
) -> AuthContext:
    auth = _resolve_request_auth(request)

    async def _run() -> bool:
        async with get_async_session() as db_session:
            allowed = await has_membership(
                db_session,
                user_id=auth.user_id,
                search_space_id=search_space_id,
                role=role,
            )
            if allowed:
                return True

            # Optional convenience path: enroll authenticated users as students
            # on first access to student endpoints (role unset or student).
            if role in (None, "student"):
                enrolled = await auto_enroll_student_membership(
                    db_session,
                    user_id=auth.user_id,
                    search_space_id=search_space_id,
                )
                if enrolled:
                    return await has_membership(
                        db_session,
                        user_id=auth.user_id,
                        search_space_id=search_space_id,
                        role=role,
                    )
            return False

    try:
        allowed = run_async(_run())
    except HTTPException:
        raise
    except Exception as exc:
        log.error(
            "Membership check failed for user=%s space=%s: %s", auth.user_id, search_space_id, exc
        )
        raise HTTPException(status_code=500, detail="Membership validation failed")

    if not allowed:
        raise HTTPException(status_code=403, detail="Forbidden for this course")
    return auth


def _attachments_for_chat_turn(attachments: Sequence[AttachmentIn]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for att in attachments:
        out.append(
            {
                "name": att.name,
                "mime": att.mime,
            }
        )
    return out


def _user_turn_content(question: str, attachments: Sequence[AttachmentIn]) -> str:
    cleaned = (question or "").strip()
    if cleaned:
        return cleaned
    if attachments:
        return "[image-only question]"
    return ""


def _build_retrieval_weight_overrides(
    *,
    workspace: Any,
    teacher_storage: Optional[TeacherWeeklyStorage],
    search_space_id: int,
) -> Dict[str, float]:
    weight_overrides = get_env_weights()
    weight_overrides.update(getattr(workspace, "weight_overrides", None) or {})
    for material in getattr(workspace, "materials", []) or []:
        if getattr(material, "weight_override", None) is not None:
            weight_overrides[material.kind] = material.weight_override
    if teacher_storage is not None:
        try:
            teacher_weights = teacher_storage.get_retrieval_weights_by_search_space(search_space_id)
        except Exception:
            log.warning("Failed to get teacher retrieval weights")
        else:
            weight_overrides.update(teacher_weights)
    return weight_overrides


async def _append_user_turn(
    db_session: AsyncSession,
    *,
    auth: AuthContext,
    chat_id: str,
    search_space_id: int,
    user_content: str,
    attachments: Sequence[AttachmentIn],
    meta: Optional[Dict[str, Any]] = None,
) -> Tuple[str, ChatMessage]:
    """Add the user turn; return the memory from before it and the uncommitted turn."""
    existing = await get_chat_session_for_user(
        db_session,
        chat_id=chat_id,
        user_id=auth.user_id,
    )
    if existing is not None and int(existing.course_id) != int(search_space_id):
        raise HTTPException(status_code=400, detail="search_space_id mismatch for chat_id")

    session = existing or await get_or_create_chat_session_for_user(
        db_session,
        chat_id=chat_id,
        user_id=auth.user_id,
        search_space_id=int(search_space_id),
        meta=meta or {},
    )
    if meta:
        # Merge, don't replace: meta also carries orchestrator state
        # (bundle_cache fingerprint) written by persist_turn_outcome —
        # a blind overwrite here invalidated the session cache every turn.
        session.metadata_ = {**(session.metadata_ or {}), **meta}

    recent_turns = await list_recent_turns(
        db_session,
        chat_session_id=int(session.id),
        user_id=auth.user_id,
        course_id=int(session.course_id),
    )
    memory_context = build_memory_context(session.memory_summary or "", recent_turns)
    reading = await latest_reading(
        db_session,
        chat_session_id=int(session.id),
        user_id=auth.user_id,
        course_id=int(session.course_id),
    )
    if reading is not None:
        memory_context = f"{memory_context}\n\n{earlier_reading(reading)}"

    message = await append_turn(
        db_session,
        chat_session_id=int(session.id),
        user_id=auth.user_id,
        course_id=int(session.course_id),
        role="user",
        content=user_content,
        attachments=_attachments_for_chat_turn(attachments),
    )
    session.updated_at = datetime.now(UTC)
    return memory_context, message


async def _load_memory_and_append_user_turn_async(**user_turn: Any) -> str:
    async with get_async_session() as db_session:
        memory_context, _ = await _append_user_turn(db_session, **user_turn)
        await db_session.commit()
        return memory_context


def _load_memory_and_append_user_turn(
    *,
    auth: AuthContext,
    chat_id: str,
    search_space_id: int,
    user_content: str,
    attachments: Sequence[AttachmentIn],
    meta: Optional[Dict[str, Any]] = None,
) -> str:
    return run_async(
        _load_memory_and_append_user_turn_async(
            auth=auth,
            chat_id=chat_id,
            search_space_id=search_space_id,
            user_content=user_content,
            attachments=attachments,
            meta=meta,
        )
    )


async def _load_memory_and_append_work_turn_async(
    *, work_turn: WorkTurn, **user_turn: Any
) -> Tuple[str, bool]:
    async with get_async_session() as db_session:
        memory_context, message = await _append_user_turn(db_session, **user_turn)
        saved = await save_turn(db_session, message=message, turn=work_turn)
        await db_session.commit()
        return memory_context, saved


def _load_memory_and_append_work_turn(
    *, work_turn: WorkTurn, **user_turn: Any
) -> Tuple[str, bool]:
    """Returns the memory context and whether the drawing and transcript were stored."""
    return run_async(_load_memory_and_append_work_turn_async(work_turn=work_turn, **user_turn))


def _debug_error_detail(prefix: str, exc: Exception) -> str:
    """Attach exception detail only when explicitly enabled for local debugging."""
    if (os.getenv("DEBUG_HTTP_ERRORS", "0") or "").strip() != "1":
        return prefix
    return f"{prefix}: {type(exc).__name__}: {exc}"


def _keywords_from_bundle(bundle: Any) -> List[str]:
    """Robustly pull the ≤8-term keyword list off a ResearchBundle for write-only
    persistence (§10 RQ5 hedge). Returns [] for a None/AUGMENT/cache bundle that
    carries no found_terms. Does NOT re-cap at 8 — the bound is upstream in
    extract_and_filter_keywords."""
    terms = (
        getattr(bundle, "found_terms", None)
        or getattr(getattr(bundle, "metadata", None), "found_terms", None)
        or []
    )
    return [str(t) for t in terms]


async def _append_assistant_turn_and_refresh_async(
    *,
    auth: AuthContext,
    chat_id: str,
    search_space_id: int,
    assistant_content: str,
    citations: Optional[List[Dict[str, Any]]] = None,
    keywords: Optional[List[str]] = None,  # §10 RQ5 hedge — write-only chat keywords
) -> None:
    async with get_async_session() as db_session:
        session = await get_chat_session_for_user(
            db_session,
            chat_id=chat_id,
            user_id=auth.user_id,
        )
        if session is None:
            # Defensive fallback if chat row was deleted mid-request.
            session = await get_or_create_chat_session_for_user(
                db_session,
                chat_id=chat_id,
                user_id=auth.user_id,
                search_space_id=int(search_space_id),
                meta={},
            )
        elif int(session.course_id) != int(search_space_id):
            raise HTTPException(status_code=400, detail="search_space_id mismatch for chat_id")

        await append_turn(
            db_session,
            chat_session_id=int(session.id),
            user_id=auth.user_id,
            course_id=int(session.course_id),
            role="assistant",
            content=assistant_content,
            model=os.getenv("SOLVER_MODEL", "gpt-4o"),
            citations=list(citations) if citations else None,
            keywords=list(keywords) if keywords else None,  # None/empty -> [] in append_turn
        )
        await refresh_memory_summary(
            db_session,
            chat_session=session,
            user_id=auth.user_id,
            course_id=int(session.course_id),
        )
        session.updated_at = datetime.now(UTC)
        await db_session.commit()


def _append_assistant_turn_and_refresh(
    *,
    auth: AuthContext,
    chat_id: str,
    search_space_id: int,
    assistant_content: str,
    citations: Optional[List[Dict[str, Any]]] = None,
    keywords: Optional[List[str]] = None,  # §10 RQ5 hedge — write-only chat keywords
) -> None:
    run_async(
        _append_assistant_turn_and_refresh_async(
            auth=auth,
            chat_id=chat_id,
            search_space_id=search_space_id,
            assistant_content=assistant_content,
            citations=citations,
            keywords=keywords,
        )
    )


def _save_attachments(attachments: Sequence[AttachmentIn]) -> List[str]:
    """Decode data URLs and write to runtime/uploads. Returns list of file paths."""
    paths: List[str] = []
    if not attachments:
        return paths

    outdir = get_runtime_dir() / "uploads"
    outdir.mkdir(parents=True, exist_ok=True)

    for att in attachments:
        m = DATA_URL_RE.match(att.data_url)
        if not m:
            log.warning("Skipping attachment with non data-url: %s", att.name)
            continue
        try:
            b = base64.b64decode(m.group("data").encode("utf-8"), validate=True)
        except Exception:
            log.debug("Strict base64 decode failed, using lenient fallback")
            # lenient decode fallback
            b = base64.b64decode(m.group("data").encode("utf-8"))
        # derive extension from mime
        ext = ""
        if "/" in att.mime:
            ext = "." + att.mime.split("/")[-1].lower().split(";")[0]
        fname = f"{uuid.uuid4().hex}_{att.name}".replace(" ", "_")
        if not os.path.splitext(fname)[1] and ext:
            fname += ext
        path = outdir / fname
        with open(path, "wb") as f:
            f.write(b)
        paths.append(str(path))
    return paths


def _iter_text(obj: Union[str, bytes, Iterable, Iterator]) -> Iterator[str]:
    """Normalize various return types to an iterator of text chunks."""
    if obj is None:
        yield ""
        return
    if isinstance(obj, bytes):
        yield obj.decode("utf-8", errors="ignore")
        return
    if isinstance(obj, str):
        yield obj
        return
    # Iterable / Iterator of unknown elements
    for x in obj:  # type: ignore
        if isinstance(x, bytes):
            yield x.decode("utf-8", errors="ignore")
        else:
            yield str(x)


def _structured_citations_from_bundle(
    bundle: Any, used_markers: Optional[List[str]]
) -> List[Dict[str, Any]]:
    if not used_markers:
        return []
    used_set = {m.strip() for m in used_markers if isinstance(m, str) and m.strip()}
    if not used_set:
        return []

    entries: List[Dict[str, Any]] = []
    id_to_row: Dict[str, Dict[str, Any]] = {}
    store_meta: Dict[str, Dict[str, Any]] = {}

    for sn in getattr(bundle, "snippets", []) or []:
        marker = getattr(sn, "citation_marker", "") or ""
        if marker not in used_set:
            continue
        sn_id = getattr(sn, "id", None)
        sn_meta = getattr(sn, "metadata", None) or {}
        sn_type = sn_meta.get("material_kind") or sn_meta.get("kind") or "other"
        # Upload ids and document ids are separate number spaces: a bare
        # number as the key would let web document 412 and upload 412 share
        # one metadata entry and swap viewers.
        if sn_meta.get("teacher_upload_id"):
            store_key = f"upload:{sn_meta['teacher_upload_id']}"
        elif sn_meta.get("document_id"):
            store_key = f"doc:{sn_meta['document_id']}"
        else:
            store_key = str(getattr(sn, "doc_title", None) or sn_id or sn_type)
        entries.append({"id": sn_id, "snippet": sn})
        if sn_id is not None:
            id_to_row[sn_id] = {
                "store_key": store_key,
                "store_kind": sn_type,
                "source_path": getattr(sn, "source_path", ""),
                "page": getattr(sn, "page", None),
                "bbox": sn_meta.get("bbox"),
            }
        if store_key not in store_meta:
            store_meta[store_key] = {
                "kind": sn_type,
                "week": sn_meta.get("week"),
                "average_confidence": sn_meta.get("ocr_confidence"),
                "ocr_provider": sn_meta.get("ocr_provider"),
                "teacher_upload_id": sn_meta.get("teacher_upload_id"),
                "page_asset": sn_meta.get("page_asset"),
                "raw_latex": sn_meta.get("raw_latex"),
                "source_url": sn_meta.get("source_url"),
                "section_locator": sn_meta.get("section_locator"),
                "document_id": sn_meta.get("document_id"),
            }

    _, structured = format_citations(entries, id_to_row, store_meta)
    return structured


# -------- App --------
app = FastAPI(title="AI-TA HTTP Server", version="0.1.0")
app.include_router(apollo_router)
app.include_router(create_speech_router(_require_course_membership))
app.include_router(create_live_router(_require_course_membership))
_register_apollo_exception_handlers(app)
app.add_exception_handler(RequestValidationError, validation_error_response)


@app.on_event("startup")
def _validate_startup_env() -> None:
    validate_required_env()


# CORS
cors_origins = os.getenv("CORS_ALLOW_ORIGINS", "*")
allow_origins = [o.strip() for o in cors_origins.split(",")] if cors_origins else ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount AI-use reports router
try:
    from reports.ai_use.routes import router as reports_router
except Exception:  # pragma: no cover - optional router import failure
    reports_router = None  # type: ignore

if reports_router is not None:
    app.include_router(reports_router)

# Mount chats router (simple transcript storage)
try:
    from chats.routes import router as chats_router
except Exception:  # pragma: no cover - optional router import failure
    chats_router = None  # type: ignore

if chats_router is not None:
    app.include_router(chats_router)


@app.get("/teacher/weeks", response_model=TeacherCourseOut)
def get_teacher_weeks(
    request: Request, search_space_id: int = Query(..., gt=0)
) -> TeacherCourseOut:
    _require_course_membership(request, search_space_id=search_space_id, role="teacher")
    manager = _get_teacher_storage()
    try:
        payload = manager.list_course_by_search_space(search_space_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _serialize_course_payload(payload)


@app.post("/teacher/weeks/current", response_model=TeacherCourseOut)
def set_teacher_current_week(payload: TeacherCurrentWeekIn, request: Request) -> TeacherCourseOut:
    _require_course_membership(
        request,
        search_space_id=int(payload.search_space_id),
        role="teacher",
    )
    manager = _get_teacher_storage()
    try:
        manager.set_current_week_by_search_space(payload.search_space_id, payload.current_week)
        data = manager.list_course_by_search_space(payload.search_space_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return _serialize_course_payload(data)


@app.get("/teacher/retrieval-weights", response_model=TeacherRetrievalWeightsOut)
def get_teacher_retrieval_weights(
    request: Request,
    search_space_id: int = Query(..., gt=0),
) -> TeacherRetrievalWeightsOut:
    _require_course_membership(request, search_space_id=search_space_id, role="teacher")
    manager = _get_teacher_storage()
    try:
        weights = manager.get_retrieval_weights_by_search_space(search_space_id)
        course_payload = manager.list_course_by_search_space(search_space_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    defaults = get_env_weights()
    return TeacherRetrievalWeightsOut(
        search_space_id=search_space_id,
        course=str(course_payload.get("course", "")),
        weights=RetrievalWeightValues(**weights),
        defaults=RetrievalWeightValues(**defaults),
        bounds=WeightBoundsOut(min=WEIGHT_MIN, max=WEIGHT_MAX),
    )


@app.post("/teacher/retrieval-weights", response_model=TeacherRetrievalWeightsOut)
def update_teacher_retrieval_weights(
    payload: TeacherRetrievalWeightsUpdateIn,
    request: Request,
) -> TeacherRetrievalWeightsOut:
    _require_course_membership(
        request,
        search_space_id=int(payload.search_space_id),
        role="teacher",
    )
    manager = _get_teacher_storage()
    try:
        updated = manager.update_retrieval_weights_by_search_space(
            payload.search_space_id,
            payload.weights.to_dict(),
        )
        course_payload = manager.list_course_by_search_space(payload.search_space_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    defaults = get_env_weights()
    return TeacherRetrievalWeightsOut(
        search_space_id=int(payload.search_space_id),
        course=str(course_payload.get("course", "")),
        weights=RetrievalWeightValues(**updated),
        defaults=RetrievalWeightValues(**defaults),
        bounds=WeightBoundsOut(min=WEIGHT_MIN, max=WEIGHT_MAX),
    )


@app.post("/teacher/uploads/{upload_id}/retry", response_model=UploadOut, status_code=202)
def retry_teacher_upload(upload_id: int, request: Request) -> UploadOut:
    manager = _get_teacher_storage()
    try:
        search_space_id = manager.get_upload_search_space_id(int(upload_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    _require_course_membership(request, search_space_id=search_space_id, role="teacher")

    try:
        record = manager.retry_upload(int(upload_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        log.exception("Failed to retry teacher upload %s", upload_id)
        raise HTTPException(status_code=500, detail=str(exc) or "Failed to retry upload")

    return UploadOut(**record.to_dict())


if _HAS_MULTIPART:

    @app.post("/teacher/upload", response_model=UploadOut, status_code=202)
    def upload_teacher_material(
        request: Request,
        search_space_id: int = Form(...),
        week: int = Form(...),
        kind: str = Form(...),
        title: str = Form(""),
        file: UploadFile = File(...),
    ) -> UploadOut:
        auth = _require_course_membership(
            request,
            search_space_id=int(search_space_id),
            role="teacher",
        )
        filename = file.filename or "teacher-upload.pdf"
        name_path = Path(filename)
        if name_path.suffix.lower() != ".pdf":
            raise HTTPException(status_code=400, detail="Only PDF uploads are supported")

        tmp_dir = Path(tempfile.mkdtemp(prefix="teacher_upload_"))
        tmp_path = tmp_dir / name_path.name

        try:
            with tmp_path.open("wb") as dest:
                while True:
                    chunk = file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    dest.write(chunk)
            if tmp_path.stat().st_size == 0:
                raise HTTPException(status_code=400, detail="Uploaded file is empty")

            manager = _get_teacher_storage()
            record = manager.enqueue_upload_by_search_space(
                int(search_space_id),
                week=int(week),
                kind=kind,
                pdf_path=tmp_path,
                title=title or name_path.stem,
                uploaded_by=auth.user_id,
            )
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except RuntimeError as exc:
            log.exception("Teacher ingestion failed")
            raise HTTPException(status_code=500, detail=str(exc) or "Failed to process upload")
        except Exception as exc:
            log.exception("Failed to process teacher upload")
            raise HTTPException(status_code=500, detail=f"Failed to process upload: {exc}") from exc
        finally:
            try:
                file.file.close()
            except Exception:
                pass
            shutil.rmtree(tmp_dir, ignore_errors=True)

        return UploadOut(**record.to_dict())

else:  # pragma: no cover - fallback when python-multipart missing

    @app.post("/teacher/upload")
    async def upload_teacher_material_unavailable() -> None:
        raise HTTPException(
            status_code=503,
            detail="File upload support requires the 'python-multipart' package.",
        )


# ---------------------------------------------------------------------------
# Invite links
# ---------------------------------------------------------------------------


class InviteLinkCreateIn(BaseModel):
    search_space_id: int = Field(..., gt=0)
    role: str = Field(..., pattern="^(student|teacher)$")
    max_uses: Optional[int] = Field(default=None, ge=1)
    expires_at: Optional[str] = None


class InviteLinkOut(BaseModel):
    id: int
    code: str
    search_space_id: int
    role: str
    is_active: bool
    max_uses: Optional[int]
    use_count: int
    expires_at: Optional[str]
    created_at: str


class InviteResolveOut(BaseModel):
    search_space_id: int
    course_name: str
    role: str


class InviteRedeemOut(BaseModel):
    success: bool
    search_space_id: int
    role: str
    course_name: str


def _generate_invite_code() -> str:
    import secrets

    return secrets.token_urlsafe(16)


@app.post("/invite-links", response_model=InviteLinkOut)
def create_invite_link(payload: InviteLinkCreateIn, request: Request) -> InviteLinkOut:
    """Create (or regenerate) an invite link for a course+role. Teacher only."""
    auth = _require_course_membership(
        request,
        search_space_id=payload.search_space_id,
        role="teacher",
    )

    from database.models import CourseInvite
    from sqlalchemy import select as sa_select, update as sa_update

    parsed_expires = None
    if payload.expires_at:
        from datetime import datetime as _dt, timezone as _tz

        try:
            parsed_expires = _dt.fromisoformat(payload.expires_at)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid expires_at format (use ISO 8601)")

    async def _run():
        async with get_async_session() as db_session:
            # Deactivate existing active links for this course+role
            await db_session.execute(
                sa_update(CourseInvite)
                .where(
                    CourseInvite.course_id == payload.search_space_id,
                    CourseInvite.role == payload.role,
                    CourseInvite.is_active == True,  # noqa: E712
                )
                .values(is_active=False)
            )

            link = CourseInvite(
                code=_generate_invite_code(),
                course_id=payload.search_space_id,
                role=payload.role,
                created_by=auth.user_id,
                is_active=True,
                max_uses=payload.max_uses,
                expires_at=parsed_expires,
            )
            db_session.add(link)
            await db_session.commit()
            await db_session.refresh(link)
            return link

    link = run_async(_run())
    return InviteLinkOut(
        id=link.id,
        code=link.code,
        search_space_id=link.course_id,
        role=link.role,
        is_active=link.is_active,
        max_uses=link.max_uses,
        use_count=link.use_count,
        expires_at=link.expires_at.isoformat() if link.expires_at else None,
        created_at=link.created_at.isoformat() if link.created_at else "",
    )


@app.get("/invite-links", response_model=list[InviteLinkOut])
def list_invite_links(
    request: Request,
    search_space_id: int = Query(..., gt=0),
) -> list[InviteLinkOut]:
    """List invite links for a course. Teacher only."""
    _require_course_membership(request, search_space_id=search_space_id, role="teacher")

    from database.models import CourseInvite
    from sqlalchemy import select as sa_select

    async def _run():
        async with get_async_session() as db_session:
            result = await db_session.execute(
                sa_select(CourseInvite)
                .where(CourseInvite.course_id == search_space_id)
                .order_by(CourseInvite.created_at.desc())
            )
            return result.scalars().all()

    links = run_async(_run())
    return [
        InviteLinkOut(
            id=link.id,
            code=link.code,
            search_space_id=link.course_id,
            role=link.role,
            is_active=link.is_active,
            max_uses=link.max_uses,
            use_count=link.use_count,
            expires_at=link.expires_at.isoformat() if link.expires_at else None,
            created_at=link.created_at.isoformat() if link.created_at else "",
        )
        for link in links
    ]


@app.delete("/invite-links/{link_id}", status_code=204)
def revoke_invite_link(link_id: int, request: Request):
    """Revoke an invite link. Teacher only."""
    from database.models import CourseInvite
    from sqlalchemy import select as sa_select

    async def _run():
        async with get_async_session() as db_session:
            result = await db_session.execute(
                sa_select(CourseInvite).where(CourseInvite.id == link_id)
            )
            link = result.scalars().first()
            if not link:
                raise HTTPException(status_code=404, detail="Invite link not found")
            return link.course_id, link

    search_space_id, _ = run_async(_run())
    _require_course_membership(request, search_space_id=search_space_id, role="teacher")

    async def _revoke():
        async with get_async_session() as db_session:
            result = await db_session.execute(
                sa_select(CourseInvite).where(CourseInvite.id == link_id)
            )
            link = result.scalars().first()
            if link:
                link.is_active = False
                await db_session.commit()

    run_async(_revoke())
    return None


@app.get("/invite-links/resolve/{code}", response_model=InviteResolveOut)
def resolve_invite_link(code: str) -> InviteResolveOut:
    """Public endpoint: resolve an invite code to course info."""
    from database.models import CourseInvite, Course
    from sqlalchemy import select as sa_select
    from datetime import datetime as _dt, timezone as _tz

    async def _run():
        async with get_async_session() as db_session:
            result = await db_session.execute(
                sa_select(CourseInvite).where(
                    CourseInvite.code == code,
                    CourseInvite.is_active == True,  # noqa: E712
                )
            )
            link = result.scalars().first()
            if not link:
                raise HTTPException(status_code=404, detail="Invalid or expired invite link")

            # Check expiration
            if link.expires_at and _dt.now(_tz.utc) >= link.expires_at:
                raise HTTPException(status_code=404, detail="Invalid or expired invite link")

            # Check max uses
            if link.max_uses is not None and link.use_count >= link.max_uses:
                raise HTTPException(status_code=404, detail="Invalid or expired invite link")

            # Get course name
            space_result = await db_session.execute(
                sa_select(Course).where(Course.id == link.course_id)
            )
            space = space_result.scalars().first()
            course_name = space.name if space else "Unknown Course"

            return {
                "search_space_id": link.course_id,
                "course_name": course_name,
                "role": link.role,
            }

    data = run_async(_run())
    return InviteResolveOut(**data)


@app.post("/invite-links/redeem/{code}", response_model=InviteRedeemOut)
def redeem_invite_link(code: str, request: Request) -> InviteRedeemOut:
    """Authenticated endpoint: redeem an invite code to join a course."""
    auth = _resolve_request_auth(request)

    from database.models import CourseInvite, CourseMembership, Course
    from sqlalchemy import select as sa_select
    from sqlalchemy.exc import IntegrityError
    from datetime import datetime as _dt, timezone as _tz

    async def _run():
        async with get_async_session() as db_session:
            # Look up the invite link
            result = await db_session.execute(
                sa_select(CourseInvite).where(
                    CourseInvite.code == code,
                    CourseInvite.is_active == True,  # noqa: E712
                )
            )
            link = result.scalars().first()
            if not link:
                raise HTTPException(status_code=404, detail="Invalid or expired invite link")

            if link.expires_at and _dt.now(_tz.utc) >= link.expires_at:
                raise HTTPException(status_code=404, detail="Invalid or expired invite link")

            if link.max_uses is not None and link.use_count >= link.max_uses:
                raise HTTPException(status_code=404, detail="Invalid or expired invite link")

            # Check existing membership
            mem_result = await db_session.execute(
                sa_select(CourseMembership).where(
                    CourseMembership.user_id == auth.user_id,
                    CourseMembership.course_id == link.course_id,
                )
            )
            existing = mem_result.scalars().first()

            if existing:
                if existing.role == link.role or (
                    existing.role == "teacher" and link.role == "student"
                ):
                    # Already enrolled with same or higher role — idempotent
                    link.use_count += 1
                    await db_session.commit()
                elif existing.role == "student" and link.role == "teacher":
                    # Upgrade student to teacher
                    existing.role = "teacher"
                    link.use_count += 1
                    await db_session.commit()
            else:
                # Create new membership
                membership = CourseMembership(
                    user_id=auth.user_id,
                    course_id=link.course_id,
                    role=link.role,
                )
                db_session.add(membership)
                link.use_count += 1
                try:
                    await db_session.commit()
                except IntegrityError:
                    await db_session.rollback()

            # Get course name
            space_result = await db_session.execute(
                sa_select(Course).where(Course.id == link.course_id)
            )
            space = space_result.scalars().first()
            course_name = space.name if space else "Unknown Course"

            return {
                "success": True,
                "search_space_id": link.course_id,
                "role": link.role,
                "course_name": course_name,
            }

    data = run_async(_run())
    return InviteRedeemOut(**data)


async def _resolve_material_upload(db_session, *, upload_id: Optional[int], doc_id: Optional[int]):
    """Resolve a citation's source material to its ``app.uploads`` row.

    ``upload_id`` wins when present; otherwise ``doc_id`` matches
    ``Upload.document_id`` — several upload rows can point at one document
    across re-uploads, so newest wins.
    """
    from sqlalchemy import select as sa_select

    from database.models import Upload

    stmt = sa_select(Upload)
    if upload_id is not None:
        stmt = stmt.where(Upload.id == upload_id)
    else:
        stmt = stmt.where(Upload.document_id == doc_id).order_by(Upload.id.desc())
    return (await db_session.execute(stmt)).scalars().first()


@app.get("/materials/file-url")
def get_material_file_url(
    request: Request,
    upload_id: Optional[int] = None,
    doc_id: Optional[int] = None,
):
    """Short-lived signed URL for a cited course material's source PDF.

    Resolution: ``upload_id`` (the ``teacher_upload_id`` every structured
    citation carries) or ``doc_id`` (the document id review pointers carry)
    → ``app.uploads`` row → private-bucket ``storage_key`` → 5-minute signed
    URL. The signed URL is what makes new-tab opens work: a plain browser
    GET can't carry the Bearer header, so membership is checked HERE and
    expiry is enforced by Supabase on the minted link. Materials without a
    stored source file (pre-storage ingestion paths) 404.
    """
    from knowledge.teacher_weekly import DEFAULT_UPLOAD_BUCKET
    from vendors.supabase_storage import SupabaseStorageClient

    if upload_id is None and doc_id is None:
        raise HTTPException(status_code=400, detail="Provide upload_id or doc_id")

    async def _load():
        async with get_async_session() as db_session:
            return await _resolve_material_upload(
                db_session, upload_id=upload_id, doc_id=doc_id
            )

    upload = run_async(_load())
    if upload is None:
        raise HTTPException(status_code=404, detail="Material not found")

    _require_course_membership(request, search_space_id=int(upload.course_id))

    storage_key = (upload.storage_key or "").strip()
    if not storage_key:
        raise HTTPException(status_code=404, detail="No source file stored for this material")

    bucket = (os.getenv("TEACHER_UPLOAD_BUCKET") or DEFAULT_UPLOAD_BUCKET).strip() or DEFAULT_UPLOAD_BUCKET
    try:
        url = SupabaseStorageClient().create_signed_url(
            bucket=bucket, object_key=storage_key, expires_in=300
        )
    except Exception as exc:
        log.error("Signed URL mint failed for upload=%s: %s", upload.id, exc)
        raise HTTPException(status_code=502, detail="Could not create a file link")
    return {"url": url, "expires_in": 300}


@app.get("/materials/section")
def get_material_section(
    request: Request,
    doc_id: int = Query(..., gt=0, le=2_147_483_647),
):
    """Text of one web-sourced textbook section, for the student source view.

    A web section has no PDF to sign a link for; the viewer renders its stored
    chunks and marks the ones a citation names. 404 for anything that is not a
    visible web document; membership of the document's course is required.
    """
    from knowledge.web_textbook_indexing import load_web_section_view

    # Authenticate before touching the database, so an anonymous caller
    # cannot tell a live section (401) from a missing one (404).
    _resolve_request_auth(request)

    async def _load():
        async with get_async_session() as db_session:
            return await load_web_section_view(db_session, document_id=doc_id)

    view = run_async(_load())
    if view is None:
        raise HTTPException(status_code=404, detail="Section not found")

    _require_course_membership(request, search_space_id=int(view["course_id"]))
    return {key: value for key, value in view.items() if key != "course_id"}


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/classes")
def list_classes():
    """Return available search spaces for the class dropdown."""
    from database.models import Course
    from database.session import get_async_session, run_async
    from sqlalchemy import select as sa_select

    async def _fetch():
        async with get_async_session() as session:
            result = await session.execute(sa_select(Course).order_by(Course.name))
            return result.scalars().all()

    try:
        spaces = run_async(_fetch())
    except Exception as exc:
        log.exception("Failed to load classes from app.courses")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to load classes. Check SUPABASE_DB_URL, DB connectivity, and migrations. Error: {exc}",
        )
    return [
        {
            "id": s.id,
            "slug": s.slug,
            "name": s.name,
            "subject_name": s.subject_name,
        }
        for s in spaces
    ]


class CreateClassIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    subject_name: str = Field(default="", max_length=200)


@app.post("/classes", status_code=201)
def create_class(payload: CreateClassIn, request: Request):
    """Create a new class and assign the creator as teacher."""
    auth = _resolve_request_auth(request)
    from database.models import CourseMembership, Course
    from database.session import get_async_session, run_async
    import re

    name = payload.name.strip()
    subject = (payload.subject_name or name).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")

    async def _create():
        async with get_async_session() as session:
            space = Course(name=name, slug=slug, subject_name=subject)
            session.add(space)
            await session.flush()
            membership = CourseMembership(
                user_id=auth.user_id,
                course_id=space.id,
                role="teacher",
            )
            session.add(membership)
            await session.commit()
            await session.refresh(space)
            return space

    try:
        space = run_async(_create())
    except Exception as exc:
        log.exception("Failed to create class for user=%s", auth.user_id)
        raise HTTPException(status_code=500, detail=f"Failed to create class: {exc}")

    return {
        "id": space.id,
        "slug": space.slug,
        "name": space.name,
        "subject_name": space.subject_name,
    }


@app.get("/my-classes")
def list_my_classes(request: Request):
    """Return only classes the authenticated user is enrolled in."""
    auth = _resolve_request_auth(request)
    from database.models import CourseMembership, Course
    from database.session import get_async_session, run_async
    from sqlalchemy import select as sa_select

    async def _fetch():
        async with get_async_session() as session:
            result = await session.execute(
                sa_select(Course)
                .join(
                    CourseMembership,
                    CourseMembership.course_id == Course.id,
                )
                .where(CourseMembership.user_id == auth.user_id)
                .order_by(Course.name)
            )
            return result.scalars().all()

    try:
        spaces = run_async(_fetch())
    except Exception as exc:
        log.exception("Failed to load enrolled classes for user=%s", auth.user_id)
        raise HTTPException(status_code=500, detail=f"Failed to load enrolled classes: {exc}")

    return [
        {
            "id": s.id,
            "slug": s.slug,
            "name": s.name,
            "subject_name": s.subject_name,
        }
        for s in spaces
    ]


# ---------------------------------------------------------------------------
# pgvector retrieval helper
# ---------------------------------------------------------------------------


def _ask_pgvector(
    q_effective: str,
    workspace,
    weight_overrides: dict,
    cfg,
    top_k: Optional[int] = None,
    token_budget: Optional[int] = None,
) -> "ResearchBundle":
    """Run the pgvector retrieval pipeline and return a ResearchBundle.

    Uses the shared background event loop so asyncpg connections stay alive.
    ``top_k``/``token_budget`` default to env (K_SEM/TOKEN_BUDGET); the
    retrieval-mode orchestrator passes smaller values for AUGMENT top-ups.
    """
    from config.contracts import ResearchBundle, ResearchMetadata
    from retrieval.pipeline import retrieve_for_question
    from retrieval.context_packer import _summarize_snippets
    from database.session import get_async_session, run_async
    from ai.main_ai import extract_and_filter_keywords

    search_space_id = int(workspace.metadata.get("search_space_id", 0))
    if not search_space_id:
        raise RuntimeError(
            "Workspace missing search_space_id — run migrations and seed the DB."
        )

    if token_budget is None:
        token_budget = int(os.getenv("TOKEN_BUDGET", "6000"))

    # Extract keywords (role: hints appended to original question, not standalone targets)
    # extract_and_filter_keywords returns (context_summary, term_list)
    try:
        _t_kw = time.perf_counter()
        _ctx_summary, raw_keywords = extract_and_filter_keywords(q_effective)
        log.info("[timing] keyword_extraction=%.2fs", time.perf_counter() - _t_kw)
        keywords: List[str] = []
        for entry in raw_keywords or []:
            if isinstance(entry, dict):
                term = entry.get("term") or entry.get("keyword") or entry.get("name")
                if isinstance(term, str) and term.strip():
                    keywords.append(term.strip())
            elif isinstance(entry, str) and entry.strip():
                keywords.append(entry.strip())
    except Exception:
        keywords = []

    async def _run():
        async with get_async_session() as db_session:
            return await retrieve_for_question(
                query=q_effective,
                keywords=keywords,
                search_space_id=search_space_id,
                db_session=db_session,
                weight_overrides=weight_overrides or {},
                top_k=top_k if top_k is not None else int(os.getenv("K_SEM", "20")),
                token_budget=token_budget,
            )

    _t_retr = time.perf_counter()
    snippets, diagnostics = run_async(_run())
    log.info("[timing] retrieval_total=%.2fs", time.perf_counter() - _t_retr)

    # Extract structured knowledge from snippet text (equations, glossary, etc.)
    equations, glossary, assumptions, _ = _summarize_snippets(snippets)

    allowed_markers = [sn.citation_marker for sn in snippets if sn.citation_marker]

    metadata = ResearchMetadata(
        keyword_iterations=[
            {"round": 1, "combined_query": diagnostics.get("combined_query", q_effective)}
        ],
        found_terms=[],
        not_found_terms=[],
        attempted_terms=[q_effective],
        missing_terms=[],
        final_query=diagnostics.get("combined_query", q_effective),
        original_query=q_effective,
        concept_matches={},
        concept_match_details={},
        coverage_gaps=[],
        refinement_queries=[],
        subject=cfg.subject_name if cfg else "",
        allowed_markers=allowed_markers,
        hit_count_sem=diagnostics.get("hit_count_sem", 0),
    )

    return ResearchBundle(
        metadata=metadata,
        snippets=snippets,
        equations=equations,
        assumptions=assumptions,
        glossary=glossary,
        coverage_gaps=[],
        refinement_queries=[],
        used_ids=[sn.id for sn in snippets],
        stats=diagnostics,
        provenance={"source": "pgvector", **{k: str(v) for k, v in diagnostics.items()}},
        allowed_markers=allowed_markers,
        found_terms=[],
        not_found_terms=[],
        attempted_terms=[q_effective],
        subject=cfg.subject_name if cfg else "",
    )


# ---------------------------------------------------------------------------
# Retrieval-mode orchestrator hooks (always on; fail open to FRESH)
# ---------------------------------------------------------------------------


def _prepare_router_context_sync(
    *,
    auth,
    chat_id: str,
    search_space_id: int,
    question: str,
    has_attachments: bool,
):
    """Decide NONE/AUGMENT/FRESH for this turn. Returns None (= legacy FRESH
    path) when anything fails."""
    from ai.router import wiring as router_wiring

    try:
        return run_async(
            router_wiring.prepare_router_context(
                chat_id=chat_id,
                user_id=auth.user_id,
                search_space_id=search_space_id,
                question=question,
                has_attachments=has_attachments,
            )
        )
    except Exception as exc:
        log.warning(
            "Router context preparation failed — legacy path: error=%s kind=%s at=%s",
            *error_label(exc),
            error_frames(exc),
        )
        return None


def _retrieve_bundle_with_router(
    *,
    router_ctx,
    q_effective: str,
    workspace,
    weight_overrides: dict,
    cfg,
) -> Tuple["ResearchBundle", int]:
    """Pick the retrieval path from the router decision.

    NONE → rebuild bundle from the session cache (no retrieval, cached
    citation scores skip the scoring wave). AUGMENT → small top-up retrieval
    merged with the cache. FRESH / no router → legacy path unchanged.
    Returns (bundle, retrieval_latency_ms).
    """
    from ai.router import wiring as router_wiring

    _t = time.perf_counter()
    decision_mode = router_ctx.decision.mode if router_ctx else "FRESH"
    cached = router_ctx.cached if router_ctx else None
    subject = cfg.subject_name if cfg else ""

    if decision_mode == "NONE" and cached is not None:
        bundle = router_wiring.bundle_from_cache(
            cached,
            q_effective=q_effective,
            subject=subject,
            reason=router_ctx.decision.reason,
        )
    elif decision_mode == "AUGMENT" and cached is not None:
        fresh = _ask_pgvector(
            q_effective=q_effective,
            workspace=workspace,
            weight_overrides=weight_overrides,
            cfg=cfg,
            top_k=router_wiring.augment_top_k(),
            token_budget=router_wiring.augment_token_budget(),
        )
        bundle = router_wiring.merge_augment_bundle(
            cached,
            fresh,
            q_effective=q_effective,
            subject=subject,
            reason=router_ctx.decision.reason,
        )
    else:
        bundle = _ask_pgvector(
            q_effective=q_effective,
            workspace=workspace,
            weight_overrides=weight_overrides,
            cfg=cfg,
        )
    return bundle, int((time.perf_counter() - _t) * 1000)


def _persist_router_outcome_sync(
    *,
    auth,
    chat_id: str,
    router_ctx,
    bundle,
    question: str,
    retrieval_ms: Optional[int],
    answer_ms: Optional[int],
) -> None:
    """Save the answered bundle into the session cache + telemetry row.
    Never raises."""
    from ai.router import wiring as router_wiring

    try:
        run_async(
            router_wiring.persist_turn_outcome(
                chat_id=chat_id,
                user_id=auth.user_id,
                ctx=router_ctx,
                bundle=bundle,
                question=question,
                latency_retrieval_ms=retrieval_ms,
                latency_answer_ms=answer_ms,
            )
        )
    except Exception as exc:
        log.warning(
            "Router outcome persistence failed (non-fatal): error=%s kind=%s at=%s",
            *error_label(exc),
            error_frames(exc),
        )


# Intentionally sync `def` — FastAPI auto-threads sync endpoints.
# Do NOT change to `async def` unless the entire pipeline is made async.
@app.post("/ask")
def post_ask(payload: AskRequest, request: Request):
    """Accept a question and/or image attachments, stream back plain-text answer.

    Now supports image-only queries. Either a non-empty `question` OR at least
    one attachment must be provided. Image attachments are decoded and saved to
    `runtime/uploads/` and their file paths are passed along to the core.
    """
    # Validate input: allow (question) OR (attachments)
    q = (payload.question or "").strip()
    atts = payload.attachments or []
    if not q and not atts:
        raise HTTPException(status_code=400, detail="Provide a question or image attachments")

    chat_id = (payload.chat_id or "").strip()
    if not chat_id:
        raise HTTPException(status_code=400, detail="chat_id is required")

    search_space_id = int(payload.search_space_id)
    auth = _require_course_membership(
        request,
        search_space_id=search_space_id,
    )

    if payload.doc_sets:
        raise HTTPException(
            status_code=400,
            detail="doc_sets overrides are disabled; configure materials within the class workspace.",
        )

    try:
        workspace = _get_workspace_manager().get(str(search_space_id))
    except WorkspaceNotFound:
        raise HTTPException(status_code=404, detail="Unknown search_space_id")
    except WorkspaceConfigError as exc:
        log.error("Workspace misconfiguration for search_space_id=%s: %s", search_space_id, exc)
        raise HTTPException(status_code=500, detail="Class workspace is misconfigured")
    except WorkspaceError as exc:  # pragma: no cover - defensive
        log.exception("Failed to load workspace for search_space_id=%s", search_space_id)
        raise HTTPException(status_code=500, detail="Failed to load class workspace") from exc

    class_name = (payload.class_name or "").strip() or workspace.class_name
    subject_name = workspace.subject_name or class_name

    teacher_storage: Optional[TeacherWeeklyStorage] = None
    try:
        teacher_storage = _get_teacher_storage()
    except Exception:
        log.warning("Failed to load teacher weekly storage")
        teacher_storage = None

    try:
        image_paths = _save_attachments(atts)
    except Exception as e:
        log.exception("Attachment decode failed")
        raise HTTPException(status_code=400, detail=f"Invalid attachments: {e}")

    # Augment question with image-derived keywords (mirrors backend.qa ask behavior)
    q_effective = q
    image_text = ""
    if image_paths:
        try:
            image_text = vision_transcribe(image_paths) or ""
        except Exception:
            log.warning("Vision transcription failed for uploaded images")
            image_text = ""
    if image_text:
        try:
            image_context = extract_keywords(image_text) or ""
        except Exception:
            log.warning("Keyword extraction from image text failed")
            image_context = ""
        fallback_image_query = " ".join(image_text.split())[:500]
        image_query = image_context.strip() if image_context.strip() else fallback_image_query
        if q_effective and image_query:
            q_effective = q_effective.rstrip() + " \n" + image_query
        elif image_query:
            q_effective = image_query

    chat_meta = {
        "search_space_id": search_space_id,
        "class_name": workspace.class_name,
        "subject_name": subject_name,
    }
    user_content = _user_turn_content(q_effective or q, atts)
    memory_context = ""
    try:
        memory_context = _load_memory_and_append_user_turn(
            auth=auth,
            chat_id=chat_id,
            search_space_id=search_space_id,
            user_content=user_content,
            attachments=atts,
            meta=chat_meta,
        )
    except HTTPException:
        raise
    except Exception as exc:
        log.error(
            "Failed to load chat memory or append user turn: error=%s kind=%s at=%s",
            *error_label(exc),
            error_frames(exc),
        )
        raise HTTPException(
            status_code=500,
            detail=_debug_error_detail("Failed to persist chat turn", exc),
        )

    if memory_context:
        current_prompt = q_effective.strip() or user_content
        q_effective = f"{memory_context}\n\nCurrent question:\n{current_prompt}".strip()

    # Retrieval-mode orchestrator: decide NONE/AUGMENT/FRESH from the RAW
    # question (memory prefix would drown the routing evidence). None = legacy.
    router_ctx = _prepare_router_context_sync(
        auth=auth,
        chat_id=chat_id,
        search_space_id=search_space_id,
        question=q,
        has_attachments=bool(atts),
    )

    weight_overrides = _build_retrieval_weight_overrides(
        workspace=workspace,
        teacher_storage=teacher_storage,
        search_space_id=search_space_id,
    )

    stdout_buffer = io.StringIO()
    answer_chunks: List[str] = []
    structured_citations: List[Dict[str, Any]] = []
    error_text: Optional[str] = None
    bundle = None
    retrieval_ms: Optional[int] = None
    answer_ms: Optional[int] = None

    try:
        cfg = RequestConfig.from_env()
        cfg.set_subject(subject_name, "server")

        # Run retrieval and question parsing in parallel — parse_question
        # only needs q_effective, no dependency on retrieval results.
        # parse_question is submitted first (outside redirect_stdout) since
        # it only uses logging, not print(). _ask_pgvector is the function
        # that prints wire-log lines captured by redirect_stdout.
        with ThreadPoolExecutor(max_workers=2) as _pool:
            parse_future = (
                _pool.submit(parse_question, q_effective, subject=cfg.subject_name)
                if q_effective.strip()
                else None
            )

            with redirect_stdout(stdout_buffer):
                bundle, retrieval_ms = _retrieve_bundle_with_router(
                    router_ctx=router_ctx,
                    q_effective=q_effective,
                    workspace=workspace,
                    weight_overrides=weight_overrides,
                    cfg=cfg,
                )

            parsed_task: Optional[ParsedTask] = None
            if parse_future is not None:
                try:
                    parsed_task = parse_future.result()
                except Exception as exc:
                    log.error(
                        "Question parsing failed: error=%s kind=%s at=%s",
                        *error_label(exc),
                        error_frames(exc),
                    )
                    parsed_task = None

        if parsed_task is None:
            fallback_problem = q_effective.strip() or "Question"
            parsed_task = ParsedTask(
                problem_type=fallback_problem,
                asked_outputs=["answer"],
                asked_output_keys=["answer"],
            )

        _t_answer = time.perf_counter()
        solution = solve_with_bundle(
            parsed_task,
            bundle,
            subject=cfg.subject_name,
        )
        final = format_answer(
            solution,
            bundle,
            include_background=False,
            subject=cfg.subject_name,
        )
        answer_ms = int((time.perf_counter() - _t_answer) * 1000)
        answer_chunks.append(final.text)
        structured_citations = _structured_citations_from_bundle(
            bundle, getattr(final, "citations", [])
        )
    except Exception as e:
        log.error(
            "qa ask pipeline failed: error=%s kind=%s at=%s", *error_label(e), error_frames(e)
        )
        error_text = f"[error] {e}"

    answer_text = "".join(answer_chunks).strip()
    if error_text and not answer_text:
        answer_text = error_text

    raw_logs = stdout_buffer.getvalue().splitlines()
    wire_logs = [
        line.strip()
        for line in raw_logs
        if line.strip().startswith("[Main AI") or line.strip().startswith("[Indexer AI")
    ]

    payload_out = {
        "answer": answer_text,
        "logs": wire_logs,
        "citations": structured_citations,
    }

    assistant_turn = answer_text.strip() or error_text or "[error] Unknown error"
    try:
        _append_assistant_turn_and_refresh(
            auth=auth,
            chat_id=chat_id,
            search_space_id=search_space_id,
            assistant_content=assistant_turn,
            citations=structured_citations,
            keywords=_keywords_from_bundle(bundle),  # write-only; [] if bundle has none
        )
    except Exception as exc:
        log.warning(
            "Failed to persist assistant turn for chat_id=%s error=%s kind=%s at=%s",
            chat_id,
            *error_label(exc),
            error_frames(exc),
        )

    if router_ctx is not None:
        _persist_router_outcome_sync(
            auth=auth,
            chat_id=chat_id,
            router_ctx=router_ctx,
            bundle=bundle if not error_text else None,
            question=q,
            retrieval_ms=retrieval_ms,
            answer_ms=answer_ms,
        )

    return JSONResponse(payload_out)


# ---------------------------------------------------------------------------
# SSE streaming variant — same pipeline, but streams progress events so the
# frontend can show real-time status updates instead of a blank wait.
# ---------------------------------------------------------------------------


def _sse_event(event: str, data: dict) -> str:
    """Format a single Server-Sent Event."""
    return f"event: {event}\ndata: {_json.dumps(data, ensure_ascii=False)}\n\n"


async def _aiter_in_thread(make_gen, loop):
    """Run a blocking generator (make_gen()) in a worker thread; async-yield its
    items as they are produced. Exceptions propagate."""
    queue: "asyncio.Queue" = asyncio.Queue()
    _SENTINEL = object()

    def _worker():
        try:
            for item in make_gen():
                loop.call_soon_threadsafe(queue.put_nowait, ("item", item))
        except Exception as exc:  # noqa: BLE001
            loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, ("done", _SENTINEL))

    fut = loop.run_in_executor(None, _worker)
    try:
        while True:
            kind, payload = await queue.get()
            if kind == "item":
                yield payload
            elif kind == "error":
                raise payload
            else:
                break
    finally:
        await fut


@app.post("/ask/stream")
async def post_ask_stream(payload: AskStreamRequest, request: Request):
    """Streaming variant of /ask — returns SSE events with progress + final answer."""

    # --- Validation (identical to /ask) ------------------------------------
    q = (payload.question or "").strip()
    atts = payload.attachments or []
    if not q and not atts and payload.work is None:
        raise HTTPException(status_code=400, detail="Provide a question or image attachments")

    chat_id = (payload.chat_id or "").strip()
    if not chat_id:
        raise HTTPException(status_code=400, detail="chat_id is required")

    search_space_id = int(payload.search_space_id)
    auth = _require_course_membership(
        request,
        search_space_id=search_space_id,
    )

    if payload.doc_sets:
        raise HTTPException(
            status_code=400,
            detail="doc_sets overrides are disabled; configure materials within the class workspace.",
        )

    try:
        workspace = _get_workspace_manager().get(str(search_space_id))
    except WorkspaceNotFound:
        raise HTTPException(status_code=404, detail="Unknown search_space_id")
    except WorkspaceConfigError as exc:
        log.error("Workspace misconfiguration for search_space_id=%s: %s", search_space_id, exc)
        raise HTTPException(status_code=500, detail="Class workspace is misconfigured")
    except WorkspaceError as exc:
        log.exception("Failed to load workspace for search_space_id=%s", search_space_id)
        raise HTTPException(status_code=500, detail="Failed to load class workspace") from exc

    async def _generate():
        stream_loop = asyncio.get_running_loop()
        class_name = (payload.class_name or "").strip() or workspace.class_name
        subject_name = workspace.subject_name or class_name

        teacher_storage: Optional[TeacherWeeklyStorage] = None
        try:
            teacher_storage = _get_teacher_storage()
        except Exception:
            log.warning("Failed to load teacher weekly storage")

        turn: Optional[WorkTurn] = None
        if payload.work is not None:
            yield _sse_event(
                "status", {"stage": "understanding", "message": "Reading your work..."}
            )
            try:
                turn = await read_turn(q, payload.work, [att.data_url for att in atts])
            except Exception as exc:
                log.error(
                    "Reading the work failed: error=%s kind=%s at=%s",
                    *error_label(exc),
                    error_frames(exc),
                )
                yield _sse_event("error", error_event(exc))
                return

        try:
            image_paths = [] if turn else _save_attachments(atts)
        except Exception as e:
            log.exception("Attachment decode failed")
            yield _sse_event("error", {"message": f"Invalid attachments: {e}"})
            return

        q_effective = q
        image_text = ""
        if image_paths:
            yield _sse_event(
                "status", {"stage": "vision", "message": "Reading image attachments..."}
            )
            try:
                image_text = vision_transcribe(image_paths) or ""
            except Exception:
                log.warning("Vision transcription failed for uploaded images")
                image_text = ""
        if image_text:
            try:
                image_context = extract_keywords(image_text) or ""
            except Exception:
                log.warning("Keyword extraction from image text failed")
                image_context = ""
            fallback_image_query = " ".join(image_text.split())[:500]
            image_query = image_context.strip() if image_context.strip() else fallback_image_query
            if q_effective and image_query:
                q_effective = q_effective.rstrip() + " \n" + image_query
            elif image_query:
                q_effective = image_query

        chat_meta = {
            "search_space_id": search_space_id,
            "class_name": workspace.class_name,
            "subject_name": subject_name,
        }
        user_content = turn.content if turn else _user_turn_content(q_effective or q, atts)
        user_turn = {
            "auth": auth,
            "chat_id": chat_id,
            "search_space_id": search_space_id,
            "user_content": user_content,
            "attachments": atts,
            "meta": chat_meta,
        }
        saved = False
        try:
            if turn:
                memory_context, saved = await stream_loop.run_in_executor(
                    None,
                    lambda: _load_memory_and_append_work_turn(work_turn=turn, **user_turn),
                )
            else:
                memory_context = await stream_loop.run_in_executor(
                    None, lambda: _load_memory_and_append_user_turn(**user_turn)
                )
        except HTTPException as exc:
            yield _sse_event("error", error_event(exc) if turn else {"message": exc.detail})
            return
        except Exception as exc:
            log.error(
                "Failed to load chat memory or append user turn: error=%s kind=%s at=%s",
                *error_label(exc),
                error_frames(exc),
            )
            yield _sse_event(
                "error",
                error_event(exc)
                if turn
                else {"message": _debug_error_detail("Failed to persist chat turn", exc)},
            )
            return

        if turn:
            yield _sse_event(
                "interpretation", {**turn.reading.interpretation(), "saved": saved}
            )
            q_effective = turn.query
        elif memory_context:
            current_prompt = q_effective.strip() or user_content
            q_effective = f"{memory_context}\n\nCurrent question:\n{current_prompt}".strip()

        # Retrieval-mode orchestrator: decide NONE/AUGMENT/FRESH from the RAW
        # question (memory prefix would drown the routing evidence).
        router_question = turn.query if turn else q
        router_ctx = await stream_loop.run_in_executor(
            None,
            lambda: _prepare_router_context_sync(
                auth=auth,
                chat_id=chat_id,
                search_space_id=search_space_id,
                question=router_question,
                has_attachments=bool(atts),
            ),
        )

        weight_overrides = _build_retrieval_weight_overrides(
            workspace=workspace,
            teacher_storage=teacher_storage,
            search_space_id=search_space_id,
        )

        bundle = None
        retrieval_ms: Optional[int] = None
        answer_ms: Optional[int] = None
        try:
            cfg = RequestConfig.from_env()
            cfg.set_subject(subject_name, "server")

            # --- Stage 1: Retrieval + parse (parallel) ---------------------
            yield _sse_event(
                "status", {"stage": "retrieving", "message": "Searching course materials..."}
            )

            bundle_future = stream_loop.run_in_executor(
                None,
                lambda: _retrieve_bundle_with_router(
                    router_ctx=router_ctx,
                    q_effective=q_effective,
                    workspace=workspace,
                    weight_overrides=weight_overrides,
                    cfg=cfg,
                ),
            )
            parse_future = (
                stream_loop.run_in_executor(
                    None, lambda: parse_question(q_effective, subject=cfg.subject_name)
                )
                if q_effective.strip()
                else None
            )

            bundle, retrieval_ms = await bundle_future

            parsed_task: Optional[ParsedTask] = None
            if parse_future is not None:
                try:
                    parsed_task = await parse_future
                except Exception as exc:
                    log.error(
                        "Question parsing failed: error=%s kind=%s at=%s",
                        *error_label(exc),
                        error_frames(exc),
                    )
            if parsed_task is None:
                fallback_problem = q_effective.strip() or "Question"
                parsed_task = ParsedTask(
                    problem_type=fallback_problem,
                    asked_outputs=["answer"],
                    asked_output_keys=["answer"],
                )

            # --- Stage 2: Scoring + solution ------------------------------
            n_snippets = len(bundle.snippets) if bundle.snippets else 0
            yield _sse_event(
                "status",
                {
                    "stage": "analyzing",
                    "message": f"Analyzing {n_snippets} relevant excerpt{'s' if n_snippets != 1 else ''}...",
                },
            )

            _t_answer = time.perf_counter()
            solution = None
            work_arguments = turn.solver_arguments(memory_context) if turn else {}
            async for kind, value in _aiter_in_thread(
                lambda: solve_with_bundle_stream(
                    parsed_task, bundle, subject=cfg.subject_name, **work_arguments
                ),
                stream_loop,
            ):
                if kind == "reasoning":
                    yield _sse_event("reasoning", {"text": value})
                elif kind == "token":
                    yield _sse_event("token", {"text": value})
                elif kind == "solution":
                    solution = value
            if turn and not (solution and solution.steps.strip()):
                raise RuntimeError("the solver gave no answer to a work turn")
            if solution is None:
                # Defensive: stream produced no solution; fall back to blocking solve.
                solution = await stream_loop.run_in_executor(
                    None, lambda: solve_with_bundle(parsed_task, bundle, subject=cfg.subject_name)
                )

            # --- Stage 3: Format ------------------------------------------
            yield _sse_event("status", {"stage": "formatting", "message": "Preparing answer..."})

            final = format_answer(
                solution,
                bundle,
                include_background=False,
                subject=cfg.subject_name,
            )
            answer_ms = int((time.perf_counter() - _t_answer) * 1000)
            answer_text = final.text or ""
            structured_citations = _structured_citations_from_bundle(
                bundle, getattr(final, "citations", [])
            )

            yield _sse_event(
                "answer",
                {
                    "answer": answer_text,
                    "citations": structured_citations,
                    "logs": [],
                },
            )

            try:
                persist_citations = list(structured_citations)
                await stream_loop.run_in_executor(
                    None,
                    lambda: _append_assistant_turn_and_refresh(
                        auth=auth,
                        chat_id=chat_id,
                        search_space_id=search_space_id,
                        assistant_content=answer_text.strip() or "[empty answer]",
                        citations=persist_citations,
                        keywords=_keywords_from_bundle(bundle),
                    ),
                )
            except Exception as exc:
                log.warning(
                    "Failed to persist assistant turn for chat_id=%s error=%s kind=%s at=%s",
                    chat_id,
                    *error_label(exc),
                    error_frames(exc),
                )

            if router_ctx is not None:
                await stream_loop.run_in_executor(
                    None,
                    lambda: _persist_router_outcome_sync(
                        auth=auth,
                        chat_id=chat_id,
                        router_ctx=router_ctx,
                        bundle=bundle,
                        question=router_question,
                        retrieval_ms=retrieval_ms,
                        answer_ms=answer_ms,
                    ),
                )

        except Exception as e:
            log.error(
                "SSE ask pipeline failed: error=%s kind=%s at=%s",
                *error_label(e),
                error_frames(e),
            )
            error = error_event(e) if turn else {"message": f"[error] {e}"}
            error_message = error["message"]
            yield _sse_event("error", error)
            try:
                await stream_loop.run_in_executor(
                    None,
                    lambda: _append_assistant_turn_and_refresh(
                        auth=auth,
                        chat_id=chat_id,
                        search_space_id=search_space_id,
                        assistant_content=error_message,
                        citations=[],
                    ),
                )
            except Exception as exc:
                log.warning(
                    "Failed to persist assistant error turn for chat_id=%s error=%s kind=%s at=%s",
                    chat_id,
                    *error_label(exc),
                    error_frames(exc),
                )

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Optional: allow `python -m backend.server`
if __name__ == "__main__":
    import uvicorn  # type: ignore

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("backend.server:app", host="0.0.0.0", port=port, reload=True)
