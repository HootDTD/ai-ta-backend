"""Lightweight runtime configuration helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_WIRE = os.getenv("RETRIEVAL_WIRE_LOG", "off").lower() not in {"0", "off", "false", "no"}
_PRIORITY = {"default": 0, "meta": 1, "env": 2, "cli": 3}

_SUBJECT_NAME: str | None = None
_SUBJECT_SOURCE: str = "default"
_SUBJECT_PRIORITY: int = -1
_SUBJECT_LOGGED = False
_CITATION_LABEL: str | None = None
_RUNTIME_DIR: Path | None = None


def _sanitize_subject(name: str | None) -> str:
    if not isinstance(name, str):
        return ""
    cleaned = " ".join(name.strip().split())
    if not cleaned:
        return ""
    if len(cleaned) > 50:
        cleaned = cleaned[:50].rstrip()
    return cleaned


def _log_subject() -> None:
    global _SUBJECT_LOGGED
    if not _WIRE or _SUBJECT_NAME is None or _SUBJECT_LOGGED:
        return
    source = _SUBJECT_SOURCE.upper() if _SUBJECT_SOURCE else "DEFAULT"
    print(f'[Config] subject="{_SUBJECT_NAME}" (source={source})', flush=True)
    _SUBJECT_LOGGED = True


def _apply_default() -> None:
    global _SUBJECT_NAME, _SUBJECT_SOURCE, _SUBJECT_PRIORITY
    if _SUBJECT_NAME is None:
        _SUBJECT_NAME = "course/textbook"
        _SUBJECT_SOURCE = "default"
        _SUBJECT_PRIORITY = _PRIORITY["default"]
        _log_subject()


def set_subject_name(name: str | None, source: str) -> None:
    """Set the active subject name honoring precedence."""

    global _SUBJECT_NAME, _SUBJECT_SOURCE, _SUBJECT_PRIORITY, _SUBJECT_LOGGED

    src_norm = (source or "default").lower()
    priority = _PRIORITY.get(src_norm, 0)
    cleaned = _sanitize_subject(name)

    if not cleaned:
        if src_norm == "default":
            _apply_default()
        return

    if priority < _SUBJECT_PRIORITY:
        return

    if priority == _SUBJECT_PRIORITY and _SUBJECT_NAME == cleaned:
        return

    _SUBJECT_NAME = cleaned
    _SUBJECT_SOURCE = src_norm
    _SUBJECT_PRIORITY = priority
    _SUBJECT_LOGGED = False
    _log_subject()


def get_subject_name() -> str:
    """Return the active subject, applying environment/default fallbacks."""

    global _SUBJECT_NAME, _SUBJECT_PRIORITY

    if _SUBJECT_NAME is None:
        env_val = os.getenv("TEXTBOOK_SUBJECT")
        if env_val:
            set_subject_name(env_val, "env")
        else:
            _apply_default()
    return _SUBJECT_NAME or "course/textbook"


def get_subject_source() -> str:
    get_subject_name()
    return _SUBJECT_SOURCE


def get_subject_priority() -> int:
    get_subject_name()
    return _SUBJECT_PRIORITY


def get_citation_label() -> str:
    """Return the configured citation label, defaulting to ``"Textbook"``."""

    global _CITATION_LABEL

    if _CITATION_LABEL is not None:
        return _CITATION_LABEL

    raw = os.getenv("CITATION_LABEL", "Textbook")
    if isinstance(raw, str):
        cleaned = " ".join(raw.strip().split())
    else:  # pragma: no cover - defensive, env vars are strings
        cleaned = ""

    if not cleaned:
        cleaned = "Textbook"

    _CITATION_LABEL = cleaned
    return _CITATION_LABEL


def get_runtime_dir() -> Path:
    """Return the runtime directory, defaulting to repo-root ./runtime."""

    global _RUNTIME_DIR

    if _RUNTIME_DIR is not None:
        return _RUNTIME_DIR

    raw = os.getenv("RUNTIME_DIR", "runtime")
    base = Path(__file__).resolve().parents[1]
    path = Path(raw)
    if not path.is_absolute():
        path = (base / path).resolve()
    _RUNTIME_DIR = path
    return _RUNTIME_DIR


_REQ_PRIORITY = {"default": 0, "meta": 1, "env": 2, "cli": 3, "server": 3}


@dataclass
class RequestConfig:
    """Per-request configuration. Thread-safe replacement for module globals.

    The HTTP server creates one per ``/ask`` request so concurrent requests
    never share subject state.  CLI callers can use ``from_env()`` or leave
    the existing module-level helpers in place.
    """

    subject_name: str = "course/textbook"
    subject_source: str = "default"
    subject_priority: int = -1
    citation_label: str = "Textbook"
    runtime_dir: Path | None = None

    @classmethod
    def from_env(cls) -> RequestConfig:
        """Create a config seeded from environment variables."""
        cfg = cls()

        env_subject = os.getenv("TEXTBOOK_SUBJECT")
        if env_subject:
            cfg.set_subject(env_subject, "env")

        raw_label = os.getenv("CITATION_LABEL", "Textbook")
        if isinstance(raw_label, str):
            cleaned = " ".join(raw_label.strip().split())
        else:
            cleaned = ""
        cfg.citation_label = cleaned or "Textbook"

        raw_dir = os.getenv("RUNTIME_DIR", "runtime")
        base = Path(__file__).resolve().parents[1]
        path = Path(raw_dir)
        if not path.is_absolute():
            path = (base / path).resolve()
        cfg.runtime_dir = path
        return cfg

    def set_subject(self, name: str | None, source: str) -> None:
        """Set subject name honoring precedence (mirrors ``set_subject_name``)."""
        src_norm = (source or "default").lower()
        priority = _REQ_PRIORITY.get(src_norm, 0)
        cleaned = _sanitize_subject(name)
        if not cleaned:
            return
        if priority < self.subject_priority:
            return
        if priority == self.subject_priority and self.subject_name == cleaned:
            return
        self.subject_name = cleaned
        self.subject_source = src_norm
        self.subject_priority = priority


# ---------------------------------------------------------------------------
# pgvector / SurfSense integration settings
# ---------------------------------------------------------------------------


def use_pgvector_retrieval() -> bool:
    """Return True when the new pgvector retrieval path is enabled."""
    return os.getenv("USE_PGVECTOR_RETRIEVAL", "false").lower() not in {"0", "false", "off", "no"}


def interaction1_enabled() -> bool:
    """Return True when session-scoped Apollo grounding is enabled."""
    return os.getenv("INTERACTION1", "false").lower() not in {"0", "false", "off", "no"}


def interaction2_enabled() -> bool:
    """Return True when the Apollo grading path may consume course grounding.

    Independent of ``INTERACTION1`` (which only decides whether a session's
    grounding bundle is BUILT): a bundle may exist and go unused, and this flag
    may be on while every session's bundle is NULL. Default OFF — with it off
    the adjudication and narrative prompts are byte-identical to the pre-feature
    build.
    """
    return os.getenv("INTERACTION2", "false").lower() not in {"0", "false", "off", "no"}


def interaction3_enabled() -> bool:
    """Return True when Apollo Done remediation citations are enabled."""
    return os.getenv("INTERACTION3", "false").lower() not in {"0", "false", "off", "no"}


def interaction5_enabled() -> bool:
    """Return True when the Apollo Hoot-assist grading cap is enabled.

    INTERACTION5 (default OFF): when on — and the problem's concept passes
    ``interaction_allowed_for_concept`` at the Done call site — the grading
    pipeline credit-caps every rubric node a Hoot lookup aside explained for the
    student (flat cap, no earn-back). Off, or no aside was used, grading is
    byte-identical to the pre-feature path. Mirrors the ``interaction1/2/3``
    truthy parsing exactly.
    """
    return os.getenv("INTERACTION5", "false").lower() not in {"0", "false", "off", "no"}


def interaction_concepts() -> frozenset[str]:
    """Return the normalized concept slugs allowed to use interaction features."""
    raw = os.getenv("INTERACTION_CONCEPTS", "")
    return frozenset(slug for item in raw.split(",") if (slug := item.strip().casefold()))


def interaction_allowed_for_concept(slug: str | None) -> bool:
    """Return True when interaction features are unrestricted or allow this concept."""
    allowlist = interaction_concepts()
    return not allowlist or (slug or "").casefold() in allowlist


# Apollo P3.2 wrongness ladder. The ordinal IS the safety design: every rung is
# a superset of the one below it and the kill switch is a single decrement.
# 0 = byte-identical to the pre-feature build, 4 = the (dark) score ceiling.
_WRONGNESS_LEVEL_MIN = 0
_WRONGNESS_LEVEL_MAX = 4


def wrongness_level() -> int:
    """Return ``APOLLO_WRONGNESS_LEVEL`` clamped to 0-4 (default/garbage → 0).

    The Apollo P3.2 contested-credit ladder (spec 2026-08-12 §2.3/§2.6): 0
    serves nothing, 1 produces + persists + shadow-logs findings, 2 adds probe
    priority / the done-gate / cross-attempt question memory, 3 adds the
    narrative line + teacher surfaces + the corrected-misconception XP bonus,
    and 4 (built dark, nothing sets it) applies the bounded score ceiling.

    Absent, empty, or non-numeric values read as 0 — an unparseable flag must
    never accidentally serve a consequence. Out-of-range values clamp rather
    than raise, so a typo'd ``9`` cannot reach past the highest built rung.

    **Single-reader rule:** the ONLY caller is
    ``apollo.overseer.wrongness.effective_wrongness_level``, which pairs it with
    ``interaction_allowed_for_concept`` so the ladder can pilot on one concept
    (exactly the INTERACTION5 pattern). No other module may read this flag —
    ``test_wrongness_flag.py`` asserts the env var name appears in exactly one
    non-test source file.
    """
    raw = os.getenv("APOLLO_WRONGNESS_LEVEL", "")
    try:
        level = int(str(raw).strip())
    except (TypeError, ValueError):
        return _WRONGNESS_LEVEL_MIN
    return max(_WRONGNESS_LEVEL_MIN, min(_WRONGNESS_LEVEL_MAX, level))


NODE_JUDGE_GPT = "gpt"
NODE_JUDGE_JEV = "jev"


def apollo_node_judge() -> str:
    """Return the Apollo Done node judge: ``"gpt"`` (default) or ``"jev"``.

    ``APOLLO_NODE_JUDGE=jev`` grades node coverage with the TypeSafe Jev
    per-turn judge (``apollo/overseer/jev_node_judge.py``); any Jev failure
    raises (no GPT fallback; local experiment only). Absent, empty, or
    any other value reads as ``"gpt"`` — an unparseable flag must never switch
    the grader of record.
    """
    raw = os.getenv("APOLLO_NODE_JUDGE", "").strip().casefold()
    return NODE_JUDGE_JEV if raw == NODE_JUDGE_JEV else NODE_JUDGE_GPT


def apollo_node_judge_jev_course_ids() -> frozenset[int]:
    """Course ids whose Apollo Done path uses Jev even when the global flag is GPT.

    ``APOLLO_NODE_JUDGE_JEV_COURSE_IDS`` is a comma-separated allowlist. Blank
    entries, non-integers, and non-positive ids are ignored so a malformed
    deployment value cannot accidentally widen the Jev pilot.
    """
    course_ids: set[int] = set()
    for value in os.getenv("APOLLO_NODE_JUDGE_JEV_COURSE_IDS", "").split(","):
        try:
            course_id = int(value.strip())
        except (TypeError, ValueError):
            continue
        if course_id > 0:
            course_ids.add(course_id)
    return frozenset(course_ids)


def apollo_node_judge_for_course(course_id: int | None) -> str:
    """Resolve the Done node judge, with the global Jev flag taking precedence."""
    if apollo_node_judge() == NODE_JUDGE_JEV:
        return NODE_JUDGE_JEV
    return (
        NODE_JUDGE_JEV
        if course_id is not None and course_id in apollo_node_judge_jev_course_ids()
        else NODE_JUDGE_GPT
    )


def get_jev_api_key() -> str:
    """TypeSafe Jev bearer token (``JEV_API_KEY``); empty when unset."""
    return os.getenv("JEV_API_KEY", "")


def get_embedding_dim() -> int:
    """Vector dimension for embeddings (must match the model used at index time)."""
    return int(os.getenv("EMBEDDING_DIM", "3072"))


def get_embedding_model() -> str:
    """OpenAI embedding model name."""
    return os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-large")


def get_supabase_db_url() -> str:
    """Async PostgreSQL connection string (asyncpg) for SQLAlchemy."""
    return os.getenv("SUPABASE_DB_URL", "")


# ---------------------------------------------------------------------------
# Neo4j (ApolloV3 KG layer)
# ---------------------------------------------------------------------------


def get_neo4j_uri() -> str:
    return os.getenv("NEO4J_URI", "")


def get_neo4j_username() -> str:
    return os.getenv("NEO4J_USERNAME", "")


def get_neo4j_password() -> str:
    return os.getenv("NEO4J_PASSWORD", "")


def get_neo4j_database() -> str:
    return os.getenv("NEO4J_DATABASE", "")


def neo4j_configured() -> bool:
    """True when all four NEO4J_* vars are present (used by health checks/tests)."""
    return all(
        [
            get_neo4j_uri(),
            get_neo4j_username(),
            get_neo4j_password(),
            get_neo4j_database(),
        ]
    )


def rerankers_enabled() -> bool:
    """Return True when the optional reranking step is active."""
    return os.getenv("RERANKERS_ENABLED", "false").lower() not in {"0", "false", "off", "no"}


def get_reranker_model() -> str:
    return os.getenv("RERANKER_MODEL", "cross-encoder")


__all__ = [
    "set_subject_name",
    "get_subject_name",
    "get_subject_source",
    "get_subject_priority",
    "get_citation_label",
    "get_runtime_dir",
    "RequestConfig",
    # pgvector settings
    "use_pgvector_retrieval",
    "interaction1_enabled",
    "interaction2_enabled",
    "interaction3_enabled",
    "interaction5_enabled",
    "interaction_concepts",
    "interaction_allowed_for_concept",
    "wrongness_level",
    "get_embedding_dim",
    "get_embedding_model",
    "get_supabase_db_url",
    "rerankers_enabled",
    "get_reranker_model",
    # Neo4j (ApolloV3)
    "get_neo4j_uri",
    "get_neo4j_username",
    "get_neo4j_password",
    "get_neo4j_database",
    "neo4j_configured",
]
