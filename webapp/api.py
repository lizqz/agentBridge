"""HTTP adapter for the React interface.

This module only translates HTTP payloads to the existing workflow APIs. The
extraction, confirmation, decision, generation, validation, and distillation
implementations remain in their original modules.
"""

from __future__ import annotations

import copy
import ctypes
import gc
import hashlib
import io
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from collections.abc import Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.config import load_project_env
from core.llm import get_llm_settings
from core.logging_setup import (
    configure_logging,
    request_id_var,
    reset_request_id,
    set_request_id,
)
from ir_agent.workflow import (
    WorkflowServices,
    WorkflowSession,
    start_agent_workflow_session,
    stream_agent_workflow_session,
    workflow_session_state,
)
from ir_pipeline.confirmation import (
    PREDECISION_GROUPS,
    actionable_pending,
    finalize_pending_group,
    load_confirmation_artifact,
    pending_rows,
    prepare_ir_for_automatic_confirmation,
    reconcile_pending_confirmations,
    validate_confirmed_ir,
)
from ir_pipeline.document_format import (
    describe_document_format,
    sniff_document_format,
)
from ir_pipeline.validation import (
    reference_integrity_errors,
    validate_group,
)
from project_distiller import DistillationError, analyze_project_archive
from webapp.analysis_cache import CachedDistillation, DistillationCache, sha256_path
from webapp.auth import (
    SESSION_COOKIE,
    LoginRateLimitError,
    PasswordAuth,
)
from webapp.confirmation_evidence import NO_EVIDENCE_TEXT, build_confirmation_evidence
from webapp.confirmation_forms import (
    DEFAULT_HTTP_ENDPOINT_TEMPLATE,
    DEPLOYMENT_REFERENCE_TYPE,
    PLATFORM_DEFAULT,
    ConfirmationFormError,
    apply_communication_form,
    apply_crypto_form,
    apply_transaction_form,
    reconcile_transaction_code_changes_with_summary,
    transaction_codes,
)
from webapp.doc_conversion import convert_doc_to_docx
from webapp.guided_confirmation import (
    GUIDED_FIELD_SPECS,
    GuidedConfirmationError,
    prepare_group_guidance,
    render_group_guidance_summary,
    validated_group_guidance_values,
)
from webapp.integration_mode import (
    DEFAULT_TASK_MODE,
    EXTEND_TASK_MODE,
    PLACEMENT_HEADERS,
    PlacementValidationError,
    TASK_MODE_CHOICES,
    build_extension_workflow_services,
    confirm_integration_placements,
    register_cached_integration_archive,
)
from webapp.pdf_entry import (
    PdfEntryRejected,
    pdf_entry_enabled,
    prepare_pdf_document,
)
from webapp.request_logging import install_request_logging

from webapp.task_store import GenerationTaskStore, TaskArtifact

LOGGER = logging.getLogger(__name__)

UPLOAD_ROOT = PROJECT_ROOT / "generated" / "react-uploads"
RUN_ROOT = PROJECT_ROOT / "generated" / "web-runs"
DISTILLER_ROOT = PROJECT_ROOT / "generated" / "project-distiller-runs"
DISTILLER_CACHE_ROOT = PROJECT_ROOT / "generated" / "project-distiller-cache"
DEMO_ARCHIVE_SHA256 = (
    "4f032e6749512ed11dc4ad0167f057e93fcd62b34f0c40af62c467cb75f99e98"
)
DEMO_SNAPSHOT_ROOT = (
    PROJECT_ROOT
    / "generated"
    / "contract-preview"
    / "c8c648ca73694ca5a2a5a9146bf6ab26"
    / "report"
)
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
TASK_DATABASE = PROJECT_ROOT / "generated" / "agentbridge.sqlite3"
MAX_SOURCE_PREVIEW_BYTES = 1_000_000
DEFAULT_DEMO_REPLAY_SECONDS = 60.0

ALLOWED_DOCUMENT_SUFFIXES = {".docx", ".doc", ".md", ".markdown", ".txt", ".pdf"}
ALLOWED_ARCHIVE_SUFFIXES = {".zip"}
MAX_PDF_UPLOAD_BYTES = 100 * 1024 * 1024


@dataclass
class AgentRecord:
    workflow: WorkflowSession
    partial_ir: dict[str, Any]
    pending: list[dict[str, Any]]
    document_path: Path
    task_mode: str
    document_sha256: str = ""
    created_at: float = field(default_factory=time.monotonic)
    last_used_at: float = field(default_factory=time.monotonic)
    confirmation_previews: dict[str, dict[str, Any]] = field(default_factory=dict)
    confirmed_communication_codes: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class DownloadRecord:
    path: Path
    filename: str


@dataclass
class AnalysisJob:
    job_id: str
    kind: str
    archive_path: Path
    archive_sha256: str
    started_at: float
    cache_hit: bool
    status: str
    progress: float
    message: str
    events: list[dict[str, Any]]
    result: dict[str, Any] | None = None
    error: str | None = None
    request_id: str = "-"


_CACHED_REPLAY_TIMELINE = (
    (0.00, 0.02, "scope", "正在界定工程分析范围"),
    (0.08, 0.10, "source-index", "正在建立源码结构索引"),
    (0.18, 0.20, "file-dependencies", "正在梳理文件级依赖方向"),
    (0.30, 0.34, "call-graph", "正在下钻类与方法协作链路"),
    (0.44, 0.48, "responsibility", "正在归纳类的职责候选"),
    (0.58, 0.62, "layering", "正在比较七层位置候选"),
    (0.72, 0.76, "cross-check", "正在交叉核验 AI 判断与规则证据"),
    (0.84, 0.88, "architecture", "正在评估骨架结构的适用程度"),
    (0.94, 0.96, "deliverables", "正在组织结果与可下载产物"),
    (1.00, 1.00, "complete", "工程分析完成"),
)


class PlacementConfirmation(BaseModel):
    rows: list[list[Any]]


class GroupUpdate(BaseModel):
    value: Any


class EntryTypePreview(BaseModel):
    value: str


class GuidedModulePreview(BaseModel):
    values: dict[str, Any]


class ConfirmationCommit(BaseModel):
    draft: dict[str, Any]


class WorkflowConfirmation(BaseModel):
    partialIr: dict[str, Any]


class LoginRequest(BaseModel):
    password: str


_AGENT_SESSIONS: dict[str, AgentRecord] = {}
_DOWNLOADS: dict[str, DownloadRecord] = {}
_LOCK = threading.Lock()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _release_sessions_for_document(document_sha256: str, task_mode: str) -> list[str]:
    """Release unfinished sessions of the same document so a re-upload regenerates."""
    with _LOCK:
        stale = [
            session_id
            for session_id, record in _AGENT_SESSIONS.items()
            if record.document_sha256 == document_sha256
            and record.task_mode == task_mode
        ]
        for session_id in stale:
            _AGENT_SESSIONS.pop(session_id, None)
    for session_id in stale:
        LOGGER.info(
            "重复上传同一文档，已释放旧会话 sessionId=%s documentSha256=%s taskMode=%s",
            session_id,
            document_sha256[:12],
            task_mode,
        )
    if stale:
        _reclaim_memory()
    return stale


SESSION_JANITOR_INTERVAL_SECONDS = 60.0
DEFAULT_AGENT_SESSION_TTL_SECONDS = 7200.0
DEFAULT_ANALYSIS_JOB_TTL_SECONDS = 3600.0


def _ttl_seconds(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(value, 0.0)


def _reclaim_memory() -> None:
    """Return freed Python heap pages to the OS so RSS does not stay at peak."""
    gc.collect()
    if not sys.platform.startswith("linux"):
        return
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        return


def _session_id_from_agent_path(path: str) -> str | None:
    parts = path.split("/")
    if len(parts) >= 4 and parts[1] == "api" and parts[2] == "agent":
        session_id = parts[3]
        if not session_id or session_id == "start":
            return None
        return session_id
    return None


def _touch_session_by_path(path: str) -> None:
    """Refresh last-used time for any API operation on the session (TTL renews)."""
    session_id = _session_id_from_agent_path(path)
    if not session_id:
        return
    with _LOCK:
        record = _AGENT_SESSIONS.get(session_id)
    if record is not None:
        record.last_used_at = time.monotonic()


def _purge_expired_sessions(ttl_seconds: float | None = None) -> list[str]:
    """Release sessions idle past the TTL (not a concurrency cap)."""
    ttl = (
        _ttl_seconds("AGENT_SESSION_TTL_SECONDS", DEFAULT_AGENT_SESSION_TTL_SECONDS)
        if ttl_seconds is None
        else ttl_seconds
    )
    if ttl <= 0:
        return []
    now = time.monotonic()
    with _LOCK:
        expired = [
            session_id
            for session_id, record in _AGENT_SESSIONS.items()
            if now - record.last_used_at > ttl
        ]
        for session_id in expired:
            _AGENT_SESSIONS.pop(session_id, None)
    for session_id in expired:
        LOGGER.warning(
            "Agent 会话超时未使用，已自动释放 sessionId=%s ttlSeconds=%.0f",
            session_id,
            ttl,
        )
    if expired:
        _reclaim_memory()
    return expired


def _http_error(error: Exception, *, status_code: int = 400) -> HTTPException:
    detail: dict[str, Any] = {"message": str(error)}
    error_code = getattr(error, "code", None)
    if isinstance(error_code, str) and error_code:
        detail["errorCode"] = error_code
    if isinstance(error, PlacementValidationError):
        detail["issues"] = list(error.issues)
    LOGGER.warning(
        "请求处理失败 status=%s errorType=%s error=%s",
        status_code,
        type(error).__name__,
        error,
    )
    return HTTPException(status_code=status_code, detail=detail)


def _save_upload(upload: UploadFile, allowed_suffixes: set[str]) -> Path:
    original_name = Path(upload.filename or "upload").name
    suffix = Path(original_name).suffix.lower()
    if suffix not in allowed_suffixes:
        expected = "、".join(sorted(allowed_suffixes))
        raise HTTPException(
            status_code=415,
            detail={"message": f"不支持的文件格式，请上传 {expected} 文件。"},
        )
    if suffix == ".pdf" and not pdf_entry_enabled():
        raise HTTPException(
            status_code=415,
            detail={
                "message": "PDF 入口当前未启用，请上传 .docx 文件。",
                "errorCode": "PDF_ENTRY_DISABLED",
            },
        )
    target_dir = UPLOAD_ROOT / uuid4().hex
    target_dir.mkdir(parents=True, exist_ok=False)
    target = target_dir / original_name
    with target.open("wb") as output:
        shutil.copyfileobj(upload.file, output)
    resolved = target.resolve()
    if suffix == ".pdf":
        if resolved.stat().st_size > MAX_PDF_UPLOAD_BYTES:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise HTTPException(
                status_code=422,
                detail={
                    "message": (
                        f"PDF 体积超过 {MAX_PDF_UPLOAD_BYTES // (1024 * 1024)}MB，"
                        "请拆分后重试。"
                    ),
                    "errorCode": "PDF_TOO_LARGE",
                },
            )
        kind = sniff_document_format(resolved)
        if kind != "pdf":
            shutil.rmtree(target_dir, ignore_errors=True)
            LOGGER.warning(
                "上传文件格式与后缀不符 filename=%s suffix=%s actualKind=%s",
                original_name,
                suffix,
                kind,
            )
            raise HTTPException(
                status_code=415,
                detail={"message": describe_document_format(kind)},
            )
    if suffix in {".doc", ".docx"}:
        kind = sniff_document_format(resolved)
        invalid = (suffix == ".docx" and kind != "docx") or (
            suffix == ".doc" and kind not in {"doc", "docx"}
        )
        if invalid:
            shutil.rmtree(target_dir, ignore_errors=True)
            LOGGER.warning(
                "上传文件格式与后缀不符 filename=%s suffix=%s actualKind=%s",
                original_name,
                suffix,
                kind,
            )
            raise HTTPException(
                status_code=415,
                detail={"message": describe_document_format(kind)},
            )
    LOGGER.info(
        "上传文件已保存 filename=%s suffix=%s sizeBytes=%d target=%s",
        original_name,
        suffix,
        resolved.stat().st_size,
        resolved,
    )
    return resolved


def _cleanup_upload_dir(path: Path) -> None:
    """Remove the per-upload directory created by ``_save_upload`` on rejection."""
    try:
        parent = path.resolve().parent
    except OSError:
        return
    if parent.parent != UPLOAD_ROOT.resolve():
        return
    shutil.rmtree(parent, ignore_errors=True)


def _register_download(path_value: str | Path | None, filename: str | None = None) -> str | None:
    if not path_value:
        return None
    path = Path(path_value).resolve()
    if not path.is_file():
        return None
    token = uuid4().hex
    with _LOCK:
        _DOWNLOADS[token] = DownloadRecord(path=path, filename=filename or path.name)
    LOGGER.debug(
        "下载令牌已登记 token=%s filename=%s sizeBytes=%d",
        token,
        filename or path.name,
        path.stat().st_size,
    )
    return f"/api/downloads/{token}"


GENERATED_PROJECT_IGNORED_PARTS = frozenset(
    {".git", ".idea", ".gradle", "build", "target", "__MACOSX"}
)


def _project_artifact_files(project_path: Path) -> list[Path]:
    return [
        path
        for path in sorted(project_path.rglob("*"))
        if path.is_file()
        and not any(
            part in GENERATED_PROJECT_IGNORED_PARTS
            for part in path.relative_to(project_path).parts
        )
    ]


def _archive_generated_project(project_path: Path, archive_path: Path) -> Path:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in _project_artifact_files(project_path):
            archive.write(path, path.relative_to(project_path).as_posix())
    return archive_path


def _generated_files(
    project_path: Path,
    generation_manifest: dict[str, Any] | None = None,
    *,
    extension_project: bool,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    manifest = generation_manifest if isinstance(generation_manifest, dict) else {}
    changes = manifest.get("changes")
    change_items = changes if isinstance(changes, list) else []
    change_types = {
        str(item.get("path", "")): str(item.get("operation", "")).upper()
        for item in change_items
        if isinstance(item, dict) and item.get("path")
    }
    for path in _project_artifact_files(project_path):
        relative = path.relative_to(project_path).as_posix()
        if path.suffix == ".java":
            kind = "Java 源码"
        elif path.name == "pom.xml":
            kind = "Maven 配置"
        elif path.name.endswith("manifest.json"):
            kind = "生成清单"
        elif path.name == "README.md":
            kind = "项目说明"
        else:
            kind = "工程文件"
        operation = change_types.get(relative)
        if operation == "ADD" or relative == "change-manifest.json":
            change_type = "ADDED"
        elif operation in {"MODIFY", "UPDATE"}:
            change_type = "MODIFIED"
        elif extension_project:
            change_type = "EXISTING"
        else:
            change_type = "ADDED"
        rows.append({"kind": kind, "path": relative, "changeType": change_type})
    return rows


def _source_language(path: PurePosixPath) -> str:
    if path.name == "pom.xml" or path.suffix == ".xml":
        return "xml"
    return {
        ".java": "java",
        ".json": "json",
        ".md": "markdown",
        ".markdown": "markdown",
        ".properties": "ini",
        ".yml": "yaml",
        ".yaml": "yaml",
        ".gradle": "groovy",
        ".txt": "plaintext",
    }.get(path.suffix.lower(), "plaintext")


def _source_preview(archive: TaskArtifact, requested_path: str) -> dict[str, Any]:
    normalized = requested_path.replace("\\", "/").strip("/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or path.is_absolute()
        or ".." in path.parts
        or any(not part or part == "." for part in path.parts)
    ):
        raise HTTPException(
            status_code=400,
            detail={"message": "源码路径无效。"},
        )

    try:
        with zipfile.ZipFile(io.BytesIO(archive.content)) as project:
            try:
                info = project.getinfo(path.as_posix())
            except KeyError as error:
                raise HTTPException(
                    status_code=404,
                    detail={"message": "工程中不存在该源码文件。"},
                ) from error
            if info.is_dir():
                raise HTTPException(
                    status_code=404,
                    detail={"message": "请选择具体的源码文件。"},
                )
            if info.file_size > MAX_SOURCE_PREVIEW_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail={"message": "源码文件超过 1 MB，请下载工程后查看。"},
                )
            content = project.read(info)
    except zipfile.BadZipFile as error:
        raise HTTPException(
            status_code=500,
            detail={"message": "持久化工程 ZIP 已损坏，无法预览源码。"},
        ) from error

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise HTTPException(
            status_code=415,
            detail={"message": "该文件不是 UTF-8 文本，无法在线预览。"},
        ) from error
    return {
        "path": path.as_posix(),
        "language": _source_language(path),
        "sizeBytes": len(content),
        "content": text,
    }


def _task_artifact(
    kind: str,
    path_value: str | Path | None,
    filename: str,
    media_type: str,
) -> TaskArtifact | None:
    if not path_value:
        return None
    path = Path(path_value).resolve()
    if not path.is_file():
        return None
    return TaskArtifact(kind, filename, media_type, path.read_bytes())


def _persistent_downloads(task_id: str, kinds: Iterable[str]) -> dict[str, str | None]:
    available = set(kinds)
    return {
        kind: f"/api/tasks/{task_id}/artifacts/{kind}"
        if kind in available
        else None
        for kind in ("project", "workflowReport", "validationReport")
    }


def _missing_entry_transactions(partial_ir: dict[str, Any]) -> list[dict[str, Any]]:
    transactions = partial_ir.get("transactions")
    if not isinstance(transactions, list):
        return []
    return [
        item
        for item in transactions
        if isinstance(item, dict)
        and str(item.get("entryType", "")).strip().upper()
        not in {"HTTP", "SOCKET"}
    ]


_MODULE_CONFIRMATION_COPY = {
    "transactions": (
        "入口交易清单",
        "交易清单中的关键定义是否完整且与原文一致？",
        "交易标识和名称会影响后续字段、通讯与生成代码的归属。",
    ),
    "fieldTables": (
        "字段定义",
        "请求和应答字段的名称、类型与约束是否完整？",
        "字段定义会直接决定 DTO、序列化和输入校验。",
    ),
    "codeTables": (
        "码值映射",
        "码表的维度、作用域和代码含义是否需要补充？",
        "码值归属或转换方向错误会产生错误的业务含义。",
    ),
    "cryptography": (
        "加解密配置",
        "加密方案、分组模式、密文编码和密钥引用是否完整？",
        "这些值决定双方能否使用相同算法和配置正确解密报文。",
    ),
    "communications": (
        "通讯入口",
        "报文格式、字符集、路由方式和入口参数是否完整？",
        "通讯定义会影响报文还原、交易路由和 HTTP 或 Socket 入口生成。",
    ),
}

_MODULE_EVIDENCE_FIELD_ORDER = {
    "cryptography": (
        "mode",
        "peerPublicKeyName",
        "selfPrivateKeyName",
        "sessionKeyLength",
        "schemeId",
        "ciphertextEncoding",
    ),
    "communications": (
        "entryType",
        "messageFormat",
        "endpointTemplate",
        "routingStrategy",
        "transactionCodeField",
    ),
}


def _entry_type_confirmation_item(
    record: AgentRecord,
    evidence_map: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    affected = _missing_entry_transactions(record.partial_ir)
    if not affected:
        return None

    spec = GUIDED_FIELD_SPECS["transactions"]["entryType"]
    descriptions = dict(spec.value_descriptions)
    evidence = evidence_map["transactions"]["entryType"]
    labels: list[str] = []
    for index, transaction in enumerate(affected, start=1):
        code = str(transaction.get("transactionCode", "")).strip()
        name = str(transaction.get("transactionName", "")).strip()
        labels.append(" - ".join(part for part in (code, name) if part) or f"交易 {index}")
    reasons = list(
        dict.fromkeys(
            str(item.get("reason", "")).strip()
            for item in actionable_pending(record.pending)
            if str(item.get("taskId", "")).split(":", 1)[0] == "transactions"
            and str(item.get("reason", "")).strip()
        )
    )
    return {
        "id": "transactions.entryType",
        "group": "transactions",
        "fieldKey": "entryType",
        "moduleLabel": "入口交易清单",
        "title": "确认入口类型",
        "question": spec.question,
        "impact": spec.impact,
        "reason": "；".join(reasons),
        "path": spec.path,
        "required": True,
        "automatic": False,
        "status": "pending",
        "options": [
            {
                "value": value,
                "label": value,
                "description": descriptions.get(value, value),
            }
            for value in spec.allowed_values
        ],
        "affectedLabels": labels,
        "evidence": evidence.as_dict(),
    }


def _module_evidence(
    group: str,
    evidence_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    excerpts: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    blocks = evidence_map.get(group, {})
    preferred_fields = _MODULE_EVIDENCE_FIELD_ORDER.get(group, ())
    field_order = [
        *preferred_fields,
        *(
            field_key
            for field_key in blocks
            if field_key not in preferred_fields and field_key != "selectedTransactions"
        ),
    ]
    for field_key in field_order:
        block = blocks.get(field_key)
        if block is None:
            continue
        for excerpt in block.excerpts:
            key = (excerpt.location, excerpt.quote)
            if key in seen:
                continue
            seen.add(key)
            excerpts.append({"location": excerpt.location, "quote": excerpt.quote})
            if len(excerpts) >= 6:
                break
        if len(excerpts) >= 6:
            break
    first = excerpts[0] if excerpts else {"location": "", "quote": ""}
    return {
        "group": group,
        "fieldKey": "module",
        "found": bool(excerpts),
        "location": first["location"],
        "quote": first["quote"],
        "message": "" if excerpts else NO_EVIDENCE_TEXT,
        "excerpts": excerpts,
    }


_REFERENCE_OPTIONS = (
    ("CONFIG_ITEM", "配置项", "使用普通配置名查找，适合开关等非密钥值。"),
    ("ENVIRONMENT_VARIABLE", "环境变量", "运行时通过环境变量名查找。"),
    ("SECRET_ALIAS", "密钥别名", "密钥管理系统中的别名，不是密钥内容。"),
    (
        "DEPLOYMENT_PLACEHOLDER",
        "部署时补充",
        "当前写入唯一 TBD 引用，部署前再绑定真实配置。",
    ),
)


def _options(
    values: Iterable[tuple[Any, str, str]],
) -> list[dict[str, Any]]:
    return [
        {"value": value, "label": label, "description": description}
        for value, label, description in values
    ]


def _uniform(values: Iterable[Any]) -> Any:
    present = [value for value in values if value not in (None, "")]
    if not present or any(value != present[0] for value in present[1:]):
        return None
    return copy.deepcopy(present[0])


def _pending_group(record: AgentRecord, group: str) -> bool:
    return any(
        str(item.get("taskId", "")).split(":", 1)[0] == group
        for item in actionable_pending(record.pending)
    )


def _remember_confirmation_preview(
    record: AgentRecord,
    confirmation_id: str,
    draft: dict[str, Any],
) -> None:
    record.confirmation_previews[confirmation_id] = copy.deepcopy(draft)


def _require_matching_confirmation_preview(
    record: AgentRecord,
    confirmation_id: str,
    draft: dict[str, Any],
) -> None:
    expected = record.confirmation_previews.get(confirmation_id)
    if expected is None or draft != expected:
        raise GuidedConfirmationError(
            "待确认内容与最近一次预览不一致，请重新生成待确认写入。"
        )


def _group_requires_confirmation(record: AgentRecord, group: str) -> bool:
    if group == "communications" and _pending_group(record, group):
        return bool(_unconfirmed_communication_codes(record))
    return _pending_group(record, group) and bool(
        validate_group(group, record.partial_ir.get(group))
    )


def _required_confirmation_groups(record: AgentRecord) -> list[str]:
    result: list[str] = []
    if _missing_entry_transactions(record.partial_ir):
        result.append("transactions")
    for group in PREDECISION_GROUPS:
        if group != "transactions" and _group_requires_confirmation(record, group):
            result.append(group)
    return result


def _guided_field(
    group: str,
    key: str,
    evidence_map: dict[str, dict[str, Any]],
    *,
    label: str,
    meaning: str,
    control: str,
    required: bool,
    options: list[dict[str, Any]] | None = None,
    recommended_value: Any = None,
    value_source: str,
    recommendation_basis: str,
    visible_when: dict[str, Any] | None = None,
    readonly: bool = False,
) -> dict[str, Any]:
    spec = GUIDED_FIELD_SPECS[group][key]
    result = {
        "key": key,
        "label": label,
        "question": spec.question,
        "meaning": meaning,
        "impact": spec.impact,
        "control": control,
        "required": required,
        "readonly": readonly,
        "options": options or [],
        "recommendedValue": recommended_value,
        "valueSource": value_source,
        "recommendationBasis": recommendation_basis,
        "evidence": evidence_map[group][key].as_dict(),
    }
    if visible_when is not None:
        result["visibleWhen"] = visible_when
    return result


def _crypto_initial_values(partial_ir: dict[str, Any]) -> dict[str, Any]:
    codes = transaction_codes(partial_ir)
    crypto = partial_ir.get("cryptography")
    crypto = crypto if isinstance(crypto, dict) else {}
    policies = [
        item
        for item in crypto.get("policies", [])
        if isinstance(item, dict) and item.get("transactionCode") in codes
    ]
    global_reference = crypto.get("globalSwitchReference")
    global_reference = global_reference if isinstance(global_reference, dict) else {}
    enabled_references = [
        item.get("enabledReference", {})
        for item in policies
        if isinstance(item.get("enabledReference"), dict)
    ]
    key_references = [
        reference
        for policy in policies
        for reference in policy.get("keyReferences", [])
        if isinstance(reference, dict)
    ]

    def reference_name(purpose: str) -> str:
        return _uniform(
            item.get("reference", {}).get("referenceName")
            for item in key_references
            if item.get("purpose") == purpose
            and isinstance(item.get("reference"), dict)
        ) or ""

    scheme = _uniform(item.get("schemeId") for item in policies)
    mode = _uniform(
        item.get("algorithms", {}).get("mode")
        for item in policies
        if isinstance(item.get("algorithms"), dict)
    )
    encoding = _uniform(item.get("ciphertextEncoding") for item in policies)
    session_length = _uniform(
        item.get("sessionKey", {}).get("lengthBytes")
        for item in policies
        if isinstance(item.get("sessionKey"), dict)
    )
    key_reference_type = _uniform(
        item.get("reference", {}).get("referenceType")
        for item in key_references
        if isinstance(item.get("reference"), dict)
    )
    configured_references = [
        global_reference,
        *enabled_references,
        *(
            item.get("reference", {})
            for item in key_references
            if isinstance(item.get("reference"), dict)
        ),
    ]
    has_concrete_reference = any(
        (
            str(reference.get("referenceType", "")).strip()
            not in {"", DEPLOYMENT_REFERENCE_TYPE}
        )
        or (
            bool(str(reference.get("referenceName", "")).strip())
            and not str(reference.get("referenceName", "")).strip().startswith("TBD_")
        )
        for reference in configured_references
        if isinstance(reference, dict)
    )
    return {
        "selectedTransactions": codes,
        "globalReferenceType": global_reference.get("referenceType")
        or DEPLOYMENT_REFERENCE_TYPE,
        "globalReferenceName": global_reference.get("referenceName", ""),
        "schemeId": scheme or "ENVELOPE_SM2_SM4",
        "enabledReferenceType": _uniform(
            item.get("referenceType") for item in enabled_references
        )
        or DEPLOYMENT_REFERENCE_TYPE,
        "enabledReferenceName": _uniform(
            item.get("referenceName") for item in enabled_references
        )
        or "",
        "mode": mode or "ECB",
        "ciphertextEncoding": encoding or PLATFORM_DEFAULT,
        "keyReferenceType": key_reference_type or DEPLOYMENT_REFERENCE_TYPE,
        "peerPublicKeyName": reference_name("PEER_PUBLIC_KEY"),
        "selfPrivateKeyName": reference_name("SELF_PRIVATE_KEY"),
        "staticSymmetricKeyName": reference_name("STATIC_SYMMETRIC_KEY"),
        "sessionKeyLength": session_length or PLATFORM_DEFAULT,
        "useDeploymentPlaceholders": not has_concrete_reference,
    }


def _crypto_fields(
    evidence_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    reference_options = _options(_REFERENCE_OPTIONS)
    fields = [
        _guided_field(
            "cryptography",
            "selectedTransactions",
            evidence_map,
            label="适用交易",
            meaning="当前提取到的全部交易，确认时不允许客户端缩小范围。",
            control="readonly-list",
            required=True,
            value_source="EXTRACTED_STRUCTURE",
            recommendation_basis="根据交易清单和已提取加密策略确定。",
            readonly=True,
        ),
        _guided_field(
            "cryptography",
            "schemeId",
            evidence_map,
            label="整体加密方案",
            meaning="决定数据密钥与业务报文如何加密。",
            control="radio",
            required=True,
            options=_options(
                (
                    ("NONE", "不加密", "该交易不使用密码算法。"),
                    (
                        "ENVELOPE_SM2_SM4",
                        "SM2 + SM4 信封加密",
                        "SM4 加密报文，SM2 加密每报文会话密钥。",
                    ),
                    ("STATIC_SM4_ECB", "静态 SM4 ECB", "双方预置同一静态 SM4 密钥。"),
                )
            ),
            recommended_value="ENVELOPE_SM2_SM4",
            value_source="DOCUMENT_CLUE",
            recommendation_basis="原文明确描述每报文临时密钥、SM4 加密和 SM2 公钥加密临时密钥。",
        ),
        _guided_field(
            "cryptography",
            "useDeploymentPlaceholders",
            evidence_map,
            label="缺失部署参数处理",
            meaning="为原文未提供的开关、别名和长度生成可追踪的 TBD 引用。",
            control="radio",
            required=True,
            options=_options(
                (
                    (True, "生成部署占位符", "保留已知文档值，缺失值部署前补齐。"),
                    (False, "现在逐项填写", "已知配置名或密钥别名时使用。"),
                )
            ),
            recommended_value=True,
            value_source="MISSING",
            recommendation_basis="真实文档未提供部署开关、密钥别名与完整编码参数。",
        ),
        _guided_field(
            "cryptography",
            "mode",
            evidence_map,
            label="SM4 分组模式",
            meaning="决定 SM4 如何处理每组数据。",
            control="select",
            required=True,
            options=_options(
                (
                    ("ECB", "ECB", "文档示例使用 encryptEcb。"),
                    ("CBC", "CBC", "需要双方另外约定 IV。"),
                    ("GCM", "GCM", "需要双方支持认证标签。"),
                    (PLATFORM_DEFAULT, "部署时确认", "当前不将未确定值冒充文档事实。"),
                )
            ),
            recommended_value="ECB",
            value_source="DOCUMENT_EXPLICIT",
            recommendation_basis="原文代码示例明确出现 SM4Utils.encryptEcb。",
            visible_when={"schemeId": ["ENVELOPE_SM2_SM4"]},
        ),
        _guided_field(
            "cryptography",
            "ciphertextEncoding",
            evidence_map,
            label="密文文本编码",
            meaning="二进制密文放入 JSON 报文时的文本表示。",
            control="select",
            required=True,
            options=_options(
                (
                    ("BASE64", "BASE64", "文本较短，常用于 JSON 中的二进制值。"),
                    ("HEX", "HEX", "便于逐字节核对，文本更长。"),
                    (PLATFORM_DEFAULT, "部署时确认", "写入独立 TBD 引用。"),
                )
            ),
            recommended_value=PLATFORM_DEFAULT,
            value_source="MISSING",
            recommendation_basis="原文未明确密文是 BASE64 还是 HEX。",
            visible_when={"schemeId": ["ENVELOPE_SM2_SM4", "STATIC_SM4_ECB"]},
        ),
        _guided_field(
            "cryptography",
            "sessionKeyLength",
            evidence_map,
            label="会话密钥长度",
            meaning="每次报文生成的临时密钥字节数。",
            control="number-or-select",
            required=True,
            options=_options(
                (
                    (16, "16 字节", "SM4 标准的 128 位密钥长度，但原文未写字节数。"),
                    (PLATFORM_DEFAULT, "部署时确认", "不把技术默认冒充为文档约定。"),
                )
            ),
            recommended_value=PLATFORM_DEFAULT,
            value_source="MISSING",
            recommendation_basis="原文仅说明每次生成临时密钥，没有声明长度。",
            visible_when={"schemeId": ["ENVELOPE_SM2_SM4"]},
        ),
    ]
    for key, label, meaning, recommendation in (
        ("globalReferenceType", "全局加密开关来源", "运行时从哪里读取整体加密开关。", DEPLOYMENT_REFERENCE_TYPE),
        ("enabledReferenceType", "交易策略开关来源", "每笔交易的加密策略如何独立启停。", DEPLOYMENT_REFERENCE_TYPE),
        ("keyReferenceType", "密钥查找方式", "运行时通过哪类引用找到密钥，不保存密钥内容。", DEPLOYMENT_REFERENCE_TYPE),
    ):
        fields.append(
            _guided_field(
                "cryptography",
                key,
                evidence_map,
                label=label,
                meaning=meaning,
                control="select",
                required=True,
                options=reference_options,
                recommended_value=recommendation,
                value_source="MISSING",
                recommendation_basis="原文未给出运行时配置来源或别名。",
                visible_when={"useDeploymentPlaceholders": [False]},
            )
        )
    for key, label, meaning, visible_when in (
        ("globalReferenceName", "全局开关配置名", "运行时查找全局开关的名称或别名。", {"globalReferenceType": ["CONFIG_ITEM", "ENVIRONMENT_VARIABLE", "SECRET_ALIAS"]}),
        ("enabledReferenceName", "交易开关配置名", "运行时查找交易策略开关的名称或别名。", {"enabledReferenceType": ["CONFIG_ITEM", "ENVIRONMENT_VARIABLE", "SECRET_ALIAS"]}),
        ("peerPublicKeyName", "对端公钥别名", "本方发送时用该公钥加密临时 SM4 密钥。", {"schemeId": ["ENVELOPE_SM2_SM4"]}),
        ("selfPrivateKeyName", "本方私钥别名", "本方接收时用该私钥解开对端传来的临时密钥。", {"schemeId": ["ENVELOPE_SM2_SM4"]}),
        ("staticSymmetricKeyName", "静态 SM4 密钥别名", "静态方案中双方预置的对称密钥别名。", {"schemeId": ["STATIC_SM4_ECB"]}),
    ):
        fields.append(
            _guided_field(
                "cryptography",
                key,
                evidence_map,
                label=label,
                meaning=meaning,
                control="text",
                required=True,
                recommended_value="",
                value_source="MISSING",
                recommendation_basis="如果已知密钥管理别名可填写；否则使用部署占位符。不得填写真实密钥。",
                visible_when=visible_when,
            )
        )
    return fields


def _unconfirmed_communication_codes(record: AgentRecord) -> list[str]:
    return [
        code
        for code in transaction_codes(record.partial_ir)
        if code not in record.confirmed_communication_codes
    ]


def _communication_batch_transactions(record: AgentRecord) -> list[dict[str, Any]]:
    if _missing_entry_transactions(record.partial_ir):
        return []
    unresolved = set(_unconfirmed_communication_codes(record))
    candidates = [
        item
        for item in record.partial_ir.get("transactions", [])
        if isinstance(item, dict)
        and str(item.get("transactionCode", "")).strip() in unresolved
    ]
    if not candidates:
        return []
    entry_type = str(candidates[0].get("entryType", "")).strip().upper()
    return [
        item
        for item in candidates
        if str(item.get("entryType", "")).strip().upper() == entry_type
    ]


def _communication_batch_entry_type(
    batch_transactions: list[dict[str, Any]],
) -> str | None:
    if not batch_transactions:
        return None
    entry_type = str(batch_transactions[0].get("entryType", "")).strip().upper()
    return entry_type if entry_type in {"HTTP", "SOCKET"} else None


def _communication_batch_codes(
    batch_transactions: list[dict[str, Any]],
) -> list[str]:
    return [
        str(item.get("transactionCode", "")).strip()
        for item in batch_transactions
        if str(item.get("transactionCode", "")).strip()
    ]


def _validate_communication_batch_selection(
    record: AgentRecord,
    selected: Any,
    batch_transactions: list[dict[str, Any]],
) -> list[str]:
    if not isinstance(selected, list) or not selected:
        raise GuidedConfirmationError("请至少选择一笔当前批次中的交易。")
    if not all(isinstance(code, str) and code.strip() for code in selected):
        raise GuidedConfirmationError("适用交易只能包含非空交易代码。")
    requested = [code.strip() for code in selected]
    if len(set(requested)) != len(requested):
        raise GuidedConfirmationError("适用交易不能重复选择。")

    transactions = {
        str(item.get("transactionCode", "")).strip(): item
        for item in record.partial_ir.get("transactions", [])
        if isinstance(item, dict) and str(item.get("transactionCode", "")).strip()
    }
    unknown = [code for code in requested if code not in transactions]
    if unknown:
        raise GuidedConfirmationError("选择了未知交易：" + "、".join(unknown))

    entry_types = {
        str(transactions[code].get("entryType", "")).strip().upper()
        for code in requested
    }
    if len(entry_types) > 1:
        raise GuidedConfirmationError(
            "一次只能为同一通讯入口类型的交易应用配置，请分批确认。"
        )

    batch_codes = _communication_batch_codes(batch_transactions)
    outside = [code for code in requested if code not in set(batch_codes)]
    if outside:
        raise GuidedConfirmationError(
            "所选交易不属于当前待确认批次：" + "、".join(outside)
        )
    requested_set = set(requested)
    return [code for code in batch_codes if code in requested_set]


def _communication_initial_values(
    partial_ir: dict[str, Any],
    selected_codes: Iterable[str],
    entry_type: str | None,
    *,
    evidence_format: str | None = None,
) -> dict[str, Any]:
    selected_set = set(selected_codes)
    codes = [code for code in transaction_codes(partial_ir) if code in selected_set]
    communications = [
        item
        for item in partial_ir.get("communications", [])
        if isinstance(item, dict)
        and selected_set.intersection(item.get("transactionCodes", []))
    ]
    message_format = _uniform(item.get("messageFormat") for item in communications)
    character_encoding = _uniform(
        item.get("characterEncoding") for item in communications
    )
    routing = _uniform(item.get("routingStrategy") for item in communications)
    resolved_routing = (
        "TRANSACTION_CODE"
        if entry_type == "SOCKET"
        else routing or "METHOD_LEVEL"
    )
    sockets = [item.get("socket", {}) for item in communications if isinstance(item.get("socket"), dict)]
    http = [item.get("http", {}) for item in communications if isinstance(item.get("http"), dict)]
    resolved_message_format = evidence_format or message_format or ""
    return {
        "selectedTransactions": codes,
        "entryType": entry_type,
        "messageFormat": resolved_message_format,
        "characterEncoding": character_encoding or "UTF-8",
        "routingStrategy": resolved_routing,
        "endpointTemplate": _existing_http_endpoint_template(
            communications,
            codes,
            resolved_routing,
        ),
        "contentType": _content_type_for_message_format(resolved_message_format)
        or _uniform(item.get("contentType") for item in http)
        or "",
        "framing": _uniform(item.get("framing") for item in sockets) or "",
        "transactionCodeField": _uniform(
            item.get("transactionCodeField") for item in sockets
        )
        or "JYDM",
        "lengthHeaderBytes": _uniform(
            item.get("lengthHeaderBytes") for item in sockets
        ),
        "delimiter": _uniform(item.get("delimiter") for item in sockets) or "",
        "fixedLengthBytes": _uniform(
            item.get("fixedLengthBytes") for item in sockets
        ),
    }


def _evidence_message_format(
    evidence_map: dict[str, dict[str, Any]],
) -> str | None:
    block = evidence_map.get("communications", {}).get("messageFormat")
    excerpts = getattr(block, "excerpts", ())
    quotes = [str(getattr(item, "quote", "")) for item in excerpts]
    combined = "\n".join(quotes)
    formats = {
        value
        for value in ("JSON", "XML")
        if re.search(rf"(?<![A-Za-z0-9_]){value}(?![A-Za-z0-9_])", combined, re.IGNORECASE)
    }
    return next(iter(formats)) if len(formats) == 1 else None


def _record_evidence_message_format(record: AgentRecord) -> str | None:
    evidence_map = build_confirmation_evidence(
        record.document_path,
        record.partial_ir,
        record.pending,
    )
    return _evidence_message_format(evidence_map)


def _content_type_for_message_format(message_format: Any) -> str:
    normalized = str(message_format or "").strip().upper()
    if normalized == "JSON":
        return "application/json"
    if normalized == "XML":
        return "application/xml"
    return ""


def _existing_http_endpoint_template(
    communications: list[dict[str, Any]],
    selected_codes: list[str],
    routing_strategy: str,
) -> str:
    endpoint_by_code: dict[str, str] = {}
    selected = set(selected_codes)
    for communication in communications:
        http = communication.get("http")
        if not isinstance(http, dict):
            continue
        endpoint = str(http.get("endpointPath", "")).strip()
        if not endpoint:
            continue
        for code in communication.get("transactionCodes", []):
            if code in selected:
                endpoint_by_code[str(code)] = endpoint

    paths = [endpoint_by_code[code] for code in selected_codes if code in endpoint_by_code]
    if not paths:
        return DEFAULT_HTTP_ENDPOINT_TEMPLATE
    if len(selected_codes) == 1:
        return paths[0]
    if len(paths) != len(selected_codes):
        return ""

    templates: list[str] = []
    for code in selected_codes:
        path = endpoint_by_code[code]
        if "{transactionCode}" in path:
            templates.append(path)
            continue
        templates.append(
            re.sub(re.escape(code), "{transactionCode}", path, count=1, flags=re.IGNORECASE)
        )
    inferred = _uniform(templates)
    if inferred and "{transactionCode}" in inferred:
        return str(inferred)
    if len(set(paths)) == 1:
        shared_path = paths[0]
        if routing_strategy == "DIRECT_MANAGER":
            return shared_path
        return f"{shared_path.rstrip('/')}/{{transactionCode}}"
    return DEFAULT_HTTP_ENDPOINT_TEMPLATE


def _communication_fields(
    evidence_map: dict[str, dict[str, Any]],
    batch_transactions: list[dict[str, Any]],
    entry_type: str | None,
    initial_values: dict[str, Any],
    evidence_format: str | None,
) -> list[dict[str, Any]]:
    transaction_options = []
    for transaction in batch_transactions:
        code = str(transaction.get("transactionCode", "")).strip()
        name = str(transaction.get("transactionName", "")).strip()
        transaction_options.append(
            {
                "value": code,
                "label": " - ".join(part for part in (code, name) if part),
                "description": f"将本批 {entry_type or ''} 通讯配置应用到该交易。",
            }
        )
    routing_options = (
        _options(
            (
                ("METHOD_LEVEL", "每交易独立方法", "HTTP 按明确的交易方法路由。"),
                ("DIRECT_MANAGER", "统一管理器分发", "HTTP 先进入统一管理器再分发。"),
            )
        )
        if entry_type == "HTTP"
        else _options(
            (("TRANSACTION_CODE", "按交易码分发", "Socket 从报文字段读取交易码。"),)
        )
    )
    fields = [
        _guided_field("communications", "selectedTransactions", evidence_map, label="适用交易", meaning="先选择本次要统一配置的交易，下方配置只会写入这些交易；其余交易留到下一批确认。", control="checkbox-list", required=True, options=transaction_options, recommended_value=_communication_batch_codes(batch_transactions), value_source="EXTRACTED_STRUCTURE", recommendation_basis=f"当前批次只包含入口类型同为 {entry_type or '待确认'} 的未确认交易。"),
        _guided_field("communications", "entryType", evidence_map, label="通讯入口", meaning="决定生成 HTTP 端点还是 Socket 分帧。", control="readonly", required=True, options=_options((("HTTP", "HTTP", "网页请求入口。"), ("SOCKET", "Socket", "长连接字节流入口。"))), recommended_value=entry_type, value_source="CONFIRMED_PREVIOUS_STEP", recommendation_basis="继承入口交易清单中已显式确认的类型，不重复询问。", readonly=True),
        _guided_field("communications", "messageFormat", evidence_map, label="报文格式", meaning="决定用 JSON 还是 XML 解析正文。", control="readonly" if evidence_format else "select", required=True, options=_options((("JSON", "JSON", "JSON 对象报文。"), ("XML", "XML", "XML 节点报文。"))), recommended_value=initial_values.get("messageFormat") or None, value_source="DOCUMENT_EXPLICIT" if evidence_format else "EXTRACTED_OR_MANUAL", recommendation_basis=f"原文明确说明报文采用 {evidence_format} 格式。" if evidence_format else "原文没有唯一明确 JSON 或 XML；请核对现有提取值并人工确认。", readonly=bool(evidence_format)),
        _guided_field("communications", "characterEncoding", evidence_map, label="字符集", meaning="报文字节转换成文字所使用的编码。", control="select", required=True, options=_options((("UTF-8", "UTF-8", "通用默认，兼容中文和 JSON。"), ("GBK", "GBK", "仅当对方系统明确使用 GBK 时选择。"))), recommended_value="UTF-8", value_source="ENGINEERING_DEFAULT", recommendation_basis="原文未声明字符集；UTF-8 只是工程推荐，仍需人工确认。"),
        _guided_field("communications", "routingStrategy", evidence_map, label="交易路由方式", meaning="收到报文后如何选择对应的交易处理器。", control="select" if entry_type == "HTTP" else "readonly", required=True, options=routing_options, recommended_value="TRANSACTION_CODE" if entry_type == "SOCKET" else "METHOD_LEVEL", value_source="ENGINEERING_DEFAULT", recommendation_basis="Socket 必须按交易码路由；HTTP 默认推荐每交易独立方法。", readonly=entry_type == "SOCKET"),
        _guided_field("communications", "endpointTemplate", evidence_map, label="HTTP 路径模板", meaning="生成适配工程对外暴露的路径，不是生产主机地址。", control="text", required=True, recommended_value=initial_values.get("endpointTemplate") or None, value_source="EXISTING_BINDING_OR_DEFAULT", recommendation_basis="优先保留已有 HTTP 路径；同时应用多笔交易时，路径模板必须包含 {transactionCode}。", visible_when={"entryType": ["HTTP"]}),
        _guided_field("communications", "contentType", evidence_map, label="HTTP Content-Type", meaning="HTTP 请求用它声明正文解析器。", control="readonly", required=True, options=_options((("application/json", "application/json", "JSON 报文的标准类型。"), ("application/xml", "application/xml", "XML 报文类型。"))), recommended_value=initial_values.get("contentType") or None, value_source="DERIVED_FROM_CONFIRMED_VALUE", recommendation_basis="由当前确认的报文格式自动推导，不需要单独选择。", visible_when={"entryType": ["HTTP"]}, readonly=True),
        _guided_field("communications", "framing", evidence_map, label="Socket 分帧方式", meaning="连续字节流中如何识别一条完整报文。", control="select", required=True, options=_options((("LENGTH_PREFIXED", "长度前缀", "先读取固定字节的报文长度。"), ("DELIMITER_TERMINATED", "分隔符结束", "遇到约定分隔符时结束当前报文。"), ("FIXED_LENGTH", "固定长度", "每条报文使用相同字节数。"), ("BINARY_FRAME", "定长二进制帧", "按文档定义的消息头字段顺序读取定长帧，载荷为报文正文。"))), recommended_value=initial_values.get("framing") or None, value_source="DOCUMENT_EXPLICIT" if initial_values.get("framing") == "BINARY_FRAME" else "MISSING", recommendation_basis="文档逐字段给出了消息头、消息体和消息尾的字节数。" if initial_values.get("framing") == "BINARY_FRAME" else "文档没有分帧证据，不能从“专线”或报文长度推断。", visible_when={"entryType": ["SOCKET"]}),
        _guided_field("communications", "transactionCodeField", evidence_map, label="Socket 交易码字段", meaning="Socket 路由器从该字段取得交易代码。", control="text", required=True, recommended_value="JYDM", value_source="DOCUMENT_EXPLICIT", recommendation_basis="文档字段表明确标识 JYDM 为交易代码。", visible_when={"entryType": ["SOCKET"]}),
        _guided_field("communications", "lengthHeaderBytes", evidence_map, label="长度头字节数", meaning="长度前缀本身占用的字节数。", control="number", required=True, recommended_value=None, value_source="MISSING", recommendation_basis="文档未说明，必须由协议方确认。", visible_when={"framing": ["LENGTH_PREFIXED"]}),
        _guided_field("communications", "delimiter", evidence_map, label="报文分隔符", meaning="标识一条 Socket 报文结束的字符。", control="text", required=True, recommended_value="", value_source="MISSING", recommendation_basis="文档未说明，必须由协议方确认。", visible_when={"framing": ["DELIMITER_TERMINATED"]}),
        _guided_field("communications", "fixedLengthBytes", evidence_map, label="固定报文字节数", meaning="每条 Socket 报文的固定总长度。", control="number", required=True, recommended_value=None, value_source="MISSING", recommendation_basis="文档未说明，必须由协议方确认。", visible_when={"framing": ["FIXED_LENGTH"]}),
    ]
    return fields


_CRYPTO_HELP_SECTIONS = [
    {
        "title": "密钥用途与密钥引用不是同一件事",
        "description": "purpose 说明这把密钥做什么；reference 只说明运行时去哪里找它。IR 不应保存真实密钥内容。",
    },
    {
        "title": "PEER_PUBLIC_KEY 与 SELF_PRIVATE_KEY",
        "description": "PEER_PUBLIC_KEY 是对端公钥，本方发送时用它加密临时 SM4 密钥；SELF_PRIVATE_KEY 是本方私钥，本方接收时用它解开临时密钥。",
    },
    {
        "title": "STATIC_SYMMETRIC_KEY",
        "description": "只在静态 SM4 方案中使用，表示双方预置的对称密钥别名。不要在页面中粘贴真实密钥。",
    },
]


def _crypto_active_fields(values: dict[str, Any]) -> list[str]:
    scheme = values.get("schemeId")
    use_placeholders = values.get("useDeploymentPlaceholders") is True
    active = ["selectedTransactions", "schemeId", "useDeploymentPlaceholders"]
    if scheme in {"ENVELOPE_SM2_SM4", "STATIC_SM4_ECB"}:
        active.append("ciphertextEncoding")
    if scheme == "ENVELOPE_SM2_SM4":
        active.extend(("mode", "sessionKeyLength"))
    if use_placeholders:
        return active

    active.extend(
        ("globalReferenceType", "enabledReferenceType", "keyReferenceType")
    )
    if values.get("globalReferenceType") != DEPLOYMENT_REFERENCE_TYPE:
        active.append("globalReferenceName")
    if values.get("enabledReferenceType") != DEPLOYMENT_REFERENCE_TYPE:
        active.append("enabledReferenceName")
    if values.get("keyReferenceType") != DEPLOYMENT_REFERENCE_TYPE:
        if scheme == "ENVELOPE_SM2_SM4":
            active.extend(("peerPublicKeyName", "selfPrivateKeyName"))
        elif scheme == "STATIC_SM4_ECB":
            active.append("staticSymmetricKeyName")
    return active


def _communication_active_fields(values: dict[str, Any]) -> list[str]:
    active = [
        "selectedTransactions",
        "entryType",
        "messageFormat",
        "characterEncoding",
        "routingStrategy",
    ]
    if values.get("entryType") == "HTTP":
        active.extend(("endpointTemplate", "contentType"))
        return active
    active.extend(("framing", "transactionCodeField"))
    framing_field = {
        "LENGTH_PREFIXED": "lengthHeaderBytes",
        "DELIMITER_TERMINATED": "delimiter",
        "FIXED_LENGTH": "fixedLengthBytes",
    }.get(values.get("framing"))
    if framing_field:
        active.append(framing_field)
    return active


def _apply_crypto_values(
    partial_ir: dict[str, Any], values: dict[str, Any]
) -> dict[str, Any]:
    return apply_crypto_form(
        partial_ir,
        values["selectedTransactions"],
        values["globalReferenceType"],
        values["globalReferenceName"],
        values["schemeId"],
        values["enabledReferenceType"],
        values["enabledReferenceName"],
        values["mode"],
        values["ciphertextEncoding"],
        values["keyReferenceType"],
        values["peerPublicKeyName"],
        values["selfPrivateKeyName"],
        values["staticSymmetricKeyName"],
        values["sessionKeyLength"],
        values["useDeploymentPlaceholders"],
        respect_explicit_values=True,
    )


def _apply_communication_values(
    partial_ir: dict[str, Any], values: dict[str, Any]
) -> dict[str, Any]:
    return apply_communication_form(
        partial_ir,
        values["selectedTransactions"],
        values["entryType"],
        values["messageFormat"],
        values["characterEncoding"],
        values["routingStrategy"],
        endpoint_template=values["endpointTemplate"],
        content_type=values["contentType"],
        framing=values["framing"],
        transaction_code_field=values["transactionCodeField"],
        length_header_bytes=values["lengthHeaderBytes"],
        delimiter=values["delimiter"],
        fixed_length_bytes=values["fixedLengthBytes"],
    )


def _confirmation_items(record: AgentRecord) -> list[dict[str, Any]]:
    pending = record.pending
    needs_evidence = bool(pending or _missing_entry_transactions(record.partial_ir))
    evidence_map = (
        build_confirmation_evidence(
            record.document_path,
            record.partial_ir,
            pending,
        )
        if needs_evidence
        else {}
    )
    entry_type = _entry_type_confirmation_item(record, evidence_map)
    items: list[dict[str, Any]] = [entry_type] if entry_type is not None else []
    represented_groups = {"transactions"} if entry_type is not None else set()

    for item in actionable_pending(pending):
        task_id = str(item.get("taskId", ""))
        group = task_id.split(":", 1)[0]
        if group not in _MODULE_CONFIRMATION_COPY or group in represented_groups:
            continue
        represented_groups.add(group)
        module_label, question, impact = _MODULE_CONFIRMATION_COPY[group]
        required = _group_requires_confirmation(record, group)
        blocked = group == "communications" and bool(
            _missing_entry_transactions(record.partial_ir)
        )
        batch_transactions: list[dict[str, Any]] = []
        batch_entry_type: str | None = None
        if group == "cryptography":
            fields = _crypto_fields(evidence_map)
            initial_values = _crypto_initial_values(record.partial_ir)
            help_sections = copy.deepcopy(_CRYPTO_HELP_SECTIONS)
        elif group == "communications":
            batch_transactions = _communication_batch_transactions(record)
            batch_entry_type = _communication_batch_entry_type(batch_transactions)
            batch_codes = _communication_batch_codes(batch_transactions)
            evidence_format = _evidence_message_format(evidence_map)
            initial_values = _communication_initial_values(
                record.partial_ir,
                batch_codes,
                batch_entry_type,
                evidence_format=evidence_format,
            )
            fields = _communication_fields(
                evidence_map,
                batch_transactions,
                batch_entry_type,
                initial_values,
                evidence_format,
            )
            help_sections = []
        else:
            fields = []
            initial_values = {}
            help_sections = []
        reasons = list(
            dict.fromkeys(
                str(candidate.get("reason", "")).strip()
                for candidate in actionable_pending(pending)
                if str(candidate.get("taskId", "")).split(":", 1)[0] == group
                and str(candidate.get("reason", "")).strip()
            )
        )
        items.append(
            {
                "id": f"{group}.review",
                "group": group,
                "fieldKey": "module",
                "moduleLabel": module_label,
                "title": f"校对{module_label}",
                "question": question,
                "impact": impact,
                "reason": "；".join(reasons),
                "path": group,
                "required": required,
                "automatic": False,
                "status": "pending",
                "blocked": blocked,
                "blockedReason": (
                    "请先完成入口交易清单中的 HTTP 或 SOCKET 入口类型确认。"
                    if blocked
                    else ""
                ),
                "options": [],
                "affectedLabels": [
                    " - ".join(
                        part
                        for part in (
                            str(transaction.get("transactionCode", "")).strip(),
                            str(transaction.get("transactionName", "")).strip(),
                        )
                        if part
                    )
                    for transaction in batch_transactions
                ]
                if group == "communications"
                else [],
                "evidence": _module_evidence(group, evidence_map),
                "fields": fields,
                "initialValues": initial_values,
                "helpSections": help_sections,
                "batch": (
                    {
                        "entryType": batch_entry_type,
                        "transactionCodes": _communication_batch_codes(
                            batch_transactions
                        ),
                        "remainingCount": len(
                            _unconfirmed_communication_codes(record)
                        ),
                    }
                    if group == "communications"
                    else None
                ),
            }
        )

    cross = next(
        (
            item
            for item in pending
            if str(item.get("taskId", "")) == "crossGroupValidation"
        ),
        None,
    )
    if cross is not None:
        items.append(
            {
                "id": "crossGroupValidation",
                "group": "crossGroupValidation",
                "fieldKey": "automatic",
                "moduleLabel": "跨组一致性",
                "title": "等待跨组自动校验",
                "question": "各分组的交易、字段和通讯引用是否相互一致？",
                "impact": "前置确认保存后系统会自动重新校验，不需要人工选择。",
                "reason": str(cross.get("reason", "")),
                "path": "$",
                "required": False,
                "automatic": True,
                "status": "automatic",
                "blocked": False,
                "options": [],
                "affectedLabels": [],
                "fields": [],
                "initialValues": {},
                "helpSections": [],
                "evidence": {
                    "group": "crossGroupValidation",
                    "fieldKey": "automatic",
                    "found": False,
                    "location": "",
                    "quote": "",
                    "message": "该项由结构化 IR 自动校验，不使用文档原文作为人工选项。",
                    "excerpts": [],
                },
            }
        )
    return items


def _clear_entry_type_pending(
    partial_ir: dict[str, Any], pending: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    remaining = [
        copy.deepcopy(item)
        for item in actionable_pending(pending)
        if str(item.get("taskId", "")) != "transactions"
    ]
    return reconcile_pending_confirmations(partial_ir, remaining)


def _retain_communications_pending(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    remaining_codes: list[str],
) -> list[dict[str, Any]]:
    reason = (
        f"仍有 {len(remaining_codes)} 笔交易待确认通讯配置："
        + "、".join(remaining_codes)
    )
    retained: list[dict[str, Any]] = []
    communication_item: dict[str, Any] | None = None
    for item in actionable_pending(pending):
        if str(item.get("taskId", "")).split(":", 1)[0] != "communications":
            retained.append(copy.deepcopy(item))
            continue
        if communication_item is None:
            communication_item = copy.deepcopy(item)
            communication_item.update(
                {
                    "path": "$.communications",
                    "taskId": "communications",
                    "status": "待人工确认",
                    "reason": reason,
                }
            )
    retained.append(
        communication_item
        or {
            "path": "$.communications",
            "taskId": "communications",
            "status": "待人工确认",
            "reason": reason,
            "attempts": 0,
        }
    )
    return reconcile_pending_confirmations(partial_ir, retained)


def _selected_communication_bindings(
    partial_ir: dict[str, Any], selected_codes: Iterable[str]
) -> list[dict[str, Any]]:
    selected = set(selected_codes)
    return [
        copy.deepcopy(item)
        for item in partial_ir.get("communications", [])
        if isinstance(item, dict)
        and selected.intersection(item.get("transactionCodes", []))
    ]


def _group_entry_count(partial_ir: dict[str, Any], group_name: str) -> int:
    value = partial_ir.get(group_name)
    if group_name == "cryptography" and isinstance(value, dict):
        policies = value.get("policies")
        return len(policies) if isinstance(policies, list) else 0
    if isinstance(value, list):
        return len(value)
    if isinstance(value, dict):
        return len(value)
    return 0


def _agent_payload(session_id: str, record: AgentRecord) -> dict[str, Any]:
    pending = reconcile_pending_confirmations(record.partial_ir, record.pending)
    record.pending = pending
    interrupt_payload = record.workflow.interrupt_payload
    consistency_findings = interrupt_payload.get("consistencyFindings", [])
    if not isinstance(consistency_findings, list):
        consistency_findings = []
    semantic_consistency_audit = interrupt_payload.get(
        "semanticConsistencyAudit", {}
    )
    if not isinstance(semantic_consistency_audit, dict):
        semantic_consistency_audit = {}
    core_groups_available = bool(
        isinstance(record.partial_ir.get("transactions"), list)
        and record.partial_ir.get("transactions")
    )
    confirmation_items = _confirmation_items(record)
    extraction_failures = [
        item for item in pending if item.get("taskId") != "crossGroupValidation"
    ]
    extraction_error = None
    if not core_groups_available:
        extraction_error = {
            "message": "交易清单尚未形成，无法进入提取校对。",
            "items": copy.deepcopy(extraction_failures),
        }
    return {
        "sessionId": session_id,
        "stage": "confirmation" if core_groups_available else "extraction_error",
        "partialIr": copy.deepcopy(record.partial_ir),
        "pendingConfirmations": copy.deepcopy(pending),
        "pendingRows": pending_rows(pending),
        "consistencyFindings": copy.deepcopy(consistency_findings),
        "semanticConsistencyAudit": copy.deepcopy(semantic_consistency_audit),
        "confirmationItems": confirmation_items,
        "extractionError": extraction_error,
        "canContinue": core_groups_available
        and not _missing_entry_transactions(record.partial_ir)
        and not actionable_pending(pending),
    }


_DISTILLER_LAYER_LABELS = {
    "entry": "接入层",
    "orchestration": "编排层",
    "business": "业务层",
    "adaptation": "适配层",
    "downstream": "下游访问层",
    "config": "配置层",
    "db": "数据访问层",
}
_INSIGHT_UNKNOWN = "无法判断"


def _read_json_object(path: str | Path | None) -> dict[str, Any]:
    if not path:
        return {}
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _text_or_unknown(value: Any) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else _INSIGHT_UNKNOWN


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return sorted({item.strip() for item in value if isinstance(item, str) and item.strip()})


def _object_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _insight_status(item: dict[str, Any]) -> str:
    confidence = item.get("confidenceStatus")
    if confidence in {"DETERMINISTIC", "HUMAN_CONFIRMED"}:
        return "DETERMINED"
    if confidence in {"HIGH_CONFIDENCE", "NEEDS_CONFIRMATION"}:
        return "PARTIAL"
    return "UNDETERMINED"


def _project_insights(
    payload: dict[str, Any], template: dict[str, Any]
) -> dict[str, Any]:
    """Build UI-ready insights strictly from structured analysis artifacts."""

    module_items: list[dict[str, Any]] = []
    module_source_by_key: dict[str, dict[str, Any]] = {}
    module_key_by_artifact: dict[str, str] = {}
    for item in _object_list(template.get("modules")):
        key = item.get("key")
        artifact_id = item.get("artifactId")
        if not isinstance(key, str) or not key.strip():
            continue
        normalized_key = key.strip()
        if normalized_key in module_source_by_key:
            continue
        module_source_by_key[normalized_key] = item
        if isinstance(artifact_id, str) and artifact_id.strip():
            module_key_by_artifact.setdefault(artifact_id.strip(), normalized_key)
        module_items.append(
            {
                "key": normalized_key,
                "name": _text_or_unknown(artifact_id),
                "path": _text_or_unknown(item.get("path")),
                "role": _text_or_unknown(item.get("role")),
                "status": _insight_status(item),
            }
        )
    module_items.sort(key=lambda item: (item["key"], item["name"]))

    layer_items: list[dict[str, Any]] = []
    layer_source_by_key: dict[str, dict[str, Any]] = {}
    for item in _object_list(template.get("layers")):
        layer = item.get("layer")
        if not isinstance(layer, str) or not layer.strip():
            continue
        normalized_layer = layer.strip()
        if normalized_layer in layer_source_by_key:
            continue
        layer_source_by_key[normalized_layer] = item
        package_roots = []
        for root in _object_list(item.get("packageRoots")):
            module_key = root.get("moduleKey")
            package_name = root.get("package")
            if not isinstance(module_key, str) or not module_key.strip():
                continue
            if not isinstance(package_name, str) or not package_name.strip():
                continue
            package_roots.append(
                {
                    "moduleKey": module_key.strip(),
                    "package": package_name.strip(),
                    "exemplars": _string_list(root.get("exemplars")),
                }
            )
        package_roots.sort(key=lambda root: (root["moduleKey"], root["package"]))
        layer_items.append(
            {
                "key": normalized_layer,
                "label": _DISTILLER_LAYER_LABELS.get(
                    normalized_layer, normalized_layer
                ),
                "moduleKeys": _string_list(item.get("moduleKeys")),
                "packageRoots": package_roots,
                "preferredGenerationPackage": _text_or_unknown(
                    item.get("preferredGenerationPackage")
                ),
                "status": _insight_status(item),
            }
        )
    layer_items.sort(key=lambda item: item["key"])

    extension_items: list[dict[str, Any]] = []
    extension_source_by_id: dict[str, dict[str, Any]] = {}
    for item in _object_list(template.get("extensionPoints")):
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        module_key = _text_or_unknown(item.get("moduleKey"))
        contract = _text_or_unknown(item.get("contract"))
        extension_id = f"extension:{module_key}:{contract}:{name.strip()}"
        if extension_id in extension_source_by_id:
            continue
        extension_source_by_id[extension_id] = item
        extension_items.append(
            {
                "id": extension_id,
                "name": name.strip(),
                "layer": _text_or_unknown(item.get("layer")),
                "moduleKey": module_key,
                "package": _text_or_unknown(item.get("package")),
                "contractType": _text_or_unknown(item.get("contractType")),
                "contract": contract,
                "description": _text_or_unknown(item.get("description")),
                "status": _insight_status(item),
            }
        )
    extension_items.sort(key=lambda item: item["id"])

    unresolved_items: list[dict[str, Any]] = []
    for index, item in enumerate(_object_list(template.get("unresolved"))):
        item_id = item.get("id")
        unresolved_items.append(
            {
                "id": (
                    item_id.strip()
                    if isinstance(item_id, str) and item_id.strip()
                    else f"unresolved-{index + 1}"
                ),
                "fieldPath": _text_or_unknown(item.get("fieldPath")),
                "description": _text_or_unknown(item.get("description")),
                "candidates": _string_list(item.get("candidates")),
            }
        )
    unresolved_items.sort(key=lambda item: item["id"])

    summary = payload.get("summary")
    total_classes = summary.get("totalClasses", 0) if isinstance(summary, dict) else 0
    if not isinstance(total_classes, int) or isinstance(total_classes, bool):
        total_classes = 0
    project_name = _text_or_unknown(payload.get("projectName"))
    structural_evidence = bool(module_items or layer_items or extension_items)
    if structural_evidence:
        observed_layers = [
            item["label"]
            for item in layer_items
            if item["moduleKeys"] or item["packageRoots"]
        ]
        purpose_evidence = [f"骨架模板记录了 {len(module_items)} 个工程模块。"]
        if observed_layers:
            purpose_evidence.append(
                "模板中存在明确落位的层级：" + "、".join(observed_layers) + "。"
            )
        if total_classes:
            purpose_evidence.append(f"逐类分析覆盖 {total_classes} 个生产类。")
        purpose = {
            "status": "PARTIAL",
            "summary": (
                f"{project_name} 的结构证据显示该工程包含 {len(module_items)} 个模块，"
                f"覆盖 {len(observed_layers)} 个有明确落位的架构层；"
                "模板未声明业务目标，具体业务用途无法判断。"
            ),
            "evidence": purpose_evidence,
        }
    else:
        purpose = {
            "status": "UNDETERMINED",
            "summary": _INSIGHT_UNKNOWN,
            "evidence": [],
        }

    readiness = template.get("readiness")
    readiness_status = readiness.get("status") if isinstance(readiness, dict) else None
    if not structural_evidence:
        skeleton_status = "UNDETERMINED"
        skeleton_summary = _INSIGHT_UNKNOWN
    elif readiness_status == "READY" and module_items and layer_items:
        skeleton_status = "DETERMINED"
        skeleton_summary = (
            f"可抽取 {len(module_items)} 个模块、{len(layer_items)} 个层级和 "
            f"{len(extension_items)} 个扩展点。"
        )
    else:
        skeleton_status = "PARTIAL"
        skeleton_summary = (
            f"已识别 {len(module_items)} 个模块、{len(layer_items)} 个层级和 "
            f"{len(extension_items)} 个扩展点；仍有 {len(unresolved_items)} 项需要确认。"
        )

    extraction_reasons: list[dict[str, str]] = []
    if module_items:
        extraction_reasons.append(
            {
                "subject": "模块结构",
                "reason": f"构建模板明确记录了 {len(module_items)} 个模块及其路径和角色。",
                "evidenceType": "TEMPLATE",
            }
        )
    placed_layers = sum(
        bool(item["moduleKeys"] or item["packageRoots"]) for item in layer_items
    )
    if placed_layers:
        extraction_reasons.append(
            {
                "subject": "架构分层",
                "reason": f"模板明确绑定了 {placed_layers} 个层级的模块或包路径。",
                "evidenceType": "TEMPLATE",
            }
        )
    if extension_items:
        extraction_reasons.append(
            {
                "subject": "扩展点",
                "reason": f"源码契约中识别出 {len(extension_items)} 个可继承或实现的扩展点。",
                "evidenceType": "TEMPLATE",
            }
        )
    rows = payload.get("rows")
    if isinstance(rows, list) and rows:
        extraction_reasons.append(
            {
                "subject": "逐类核验",
                "reason": f"分析产物包含 {len(rows)} 条逐类分层与交叉核验记录。",
                "evidenceType": "CLASSIFICATION",
            }
        )

    nodes: list[dict[str, str]] = []
    for item in module_items:
        nodes.append(
            {
                "id": f"module:{item['key']}",
                "type": "MODULE",
                "label": item["name"],
                "detail": f"角色：{item['role']}；路径：{item['path']}",
                "status": item["status"],
            }
        )
    for item in layer_items:
        nodes.append(
            {
                "id": f"layer:{item['key']}",
                "type": "LAYER",
                "label": item["label"],
                "detail": f"推荐代码包：{item['preferredGenerationPackage']}",
                "status": item["status"],
            }
        )
    for item in extension_items:
        nodes.append(
            {
                "id": item["id"],
                "type": "EXTENSION_POINT",
                "label": item["name"],
                "detail": item["description"],
                "status": item["status"],
            }
        )
    node_ids = {item["id"] for item in nodes}

    relations: list[dict[str, str]] = []

    def add_relation(
        source: str,
        target: str,
        relation_type: str,
        label: str,
        evidence: str,
    ) -> None:
        if source not in node_ids or target not in node_ids:
            return
        relation_id = f"{source}:{relation_type}:{target}"
        if any(item["id"] == relation_id for item in relations):
            return
        relations.append(
            {
                "id": relation_id,
                "source": source,
                "target": target,
                "type": relation_type,
                "label": label,
                "evidence": evidence,
            }
        )

    for module_key, source_item in sorted(module_source_by_key.items()):
        for dependency in _object_list(source_item.get("dependencies")):
            artifact_id = dependency.get("artifactId")
            if not isinstance(artifact_id, str):
                continue
            target_key = module_key_by_artifact.get(artifact_id.strip())
            if target_key:
                add_relation(
                    f"module:{module_key}",
                    f"module:{target_key}",
                    "DEPENDS_ON",
                    "模块依赖",
                    (
                        f"模板 modules[{module_key}].dependencies 明确声明 "
                        f"artifactId={artifact_id.strip()}。"
                    ),
                )
    for layer_key, source_item in sorted(layer_source_by_key.items()):
        explicit_module_keys = set(_string_list(source_item.get("moduleKeys")))
        explicit_module_keys.update(
            root.get("moduleKey", "")
            for root in _object_list(source_item.get("packageRoots"))
            if isinstance(root.get("moduleKey"), str)
        )
        for module_key in sorted(explicit_module_keys):
            add_relation(
                f"layer:{layer_key}",
                f"module:{module_key}",
                "LOCATED_IN",
                "层级落位",
                f"模板 layers[{layer_key}] 明确绑定 moduleKey={module_key}。",
            )
    for extension in extension_items:
        source_item = extension_source_by_id[extension["id"]]
        layer_key = source_item.get("layer")
        module_key = source_item.get("moduleKey")
        if isinstance(layer_key, str):
            add_relation(
                extension["id"],
                f"layer:{layer_key.strip()}",
                "BELONGS_TO_LAYER",
                "扩展点分层",
                f"模板 extensionPoints 明确声明 layer={layer_key.strip()}。",
            )
        if isinstance(module_key, str):
            add_relation(
                extension["id"],
                f"module:{module_key.strip()}",
                "DEFINED_IN",
                "扩展点归属",
                f"模板 extensionPoints 明确声明 moduleKey={module_key.strip()}。",
            )

    node_order = {"MODULE": 0, "LAYER": 1, "EXTENSION_POINT": 2}
    nodes.sort(key=lambda item: (node_order[item["type"]], item["id"]))
    relations.sort(key=lambda item: item["id"])
    return {
        "purpose": purpose,
        "extractableSkeleton": {
            "status": skeleton_status,
            "summary": skeleton_summary,
            "modules": module_items,
            "layers": layer_items,
            "extensionPoints": extension_items,
            "unresolved": unresolved_items,
        },
        "extractionReasons": extraction_reasons,
        "architecture": {
            "nodes": nodes,
            "relations": relations,
        },
    }


def _distillation_payload(report: Any) -> dict[str, Any]:
    summary = report.summary
    payload = {
        "projectName": report.project_name,
        "summary": summary.as_dict()
        if hasattr(summary, "as_dict")
        else {
            "totalClasses": summary.total_classes,
            "layerCounts": summary.layer_counts,
            "undeterminedClasses": summary.undetermined_classes,
            "undeterminedRatio": summary.undetermined_ratio,
            "highConfidenceClasses": summary.high_confidence_classes,
            "reviewClasses": summary.review_classes,
            "reviewRatio": summary.review_ratio,
        },
        "summaryText": summary.display_text(),
        "interpretation": report.ai_interpretation,
        "warnings": report.warnings,
        "rows": report.ai_review_rows(),
    }
    payload["projectInsights"] = _project_insights(
        payload, _read_json_object(getattr(report, "template_path", None))
    )
    return payload


def _snapshot_payload(
    report: dict[str, Any], template: dict[str, Any] | None = None
) -> dict[str, Any]:
    summary = report["summary"]
    layer_counts = summary["layer_counts"]
    counts = "、".join(f"{layer}: {count}" for layer, count in layer_counts.items())
    summary_text = (
        f"总类数：{summary['total_classes']} | AI 分层：{counts} | "
        f"高置信度：{summary.get('high_confidence_classes', 0)} | "
        f"需人工复核：{summary.get('review_classes', 0)}"
        f"（{summary.get('review_ratio', 0.0):.1%}） | "
        f"规则无法判断：{summary['undetermined_classes']}"
        f"（{summary['undetermined_ratio']:.1%}）"
    )
    rows: list[list[str]] = []
    for item in report["classes"]:
        ai_decision = item.get("ai_layer") or "AI 未返回结论"
        if item.get("ai_rationale"):
            ai_decision += f"：{item['ai_rationale']}"
        rule_decision = item.get("layer") or "无法判断"
        if item.get("rationale"):
            rule_decision += f"：{item['rationale']}"
        rows.append(
            [
                str(item["class_name"]),
                ai_decision,
                rule_decision,
                str(item.get("verification_status", "未交叉核验")),
                str(item.get("human_annotation", "未提供")),
            ]
        )
    payload = {
        "projectName": report["project_name"],
        "summary": {
            "totalClasses": summary["total_classes"],
            "layerCounts": layer_counts,
            "undeterminedClasses": summary["undetermined_classes"],
            "undeterminedRatio": summary["undetermined_ratio"],
            "highConfidenceClasses": summary.get("high_confidence_classes", 0),
            "reviewClasses": summary.get("review_classes", 0),
            "reviewRatio": summary.get("review_ratio", 0.0),
        },
        "summaryText": summary_text,
        "interpretation": report.get("ai_interpretation", ""),
        "warnings": report.get("warnings", []),
        "rows": rows,
    }
    payload["projectInsights"] = _project_insights(payload, template or {})
    return payload


def _replay_payload(job: AnalysisJob, duration: float, now: float) -> dict[str, Any]:
    elapsed = max(0.0, now - job.started_at)
    fraction = 1.0 if duration <= 0 else min(1.0, elapsed / duration)
    visible = [item for item in _CACHED_REPLAY_TIMELINE if item[0] <= fraction]
    _offset, progress, _stage, message = visible[-1]
    events = [
        {
            "seq": index + 1,
            "stage": stage,
            "progress": event_progress,
            "message": event_message,
            "status": "complete" if index < len(visible) - 1 else "active",
        }
        for index, (_at, event_progress, stage, event_message) in enumerate(visible)
    ]
    complete = fraction >= 1.0
    if complete:
        events[-1]["status"] = "complete"
    return {
        "status": "complete" if complete else "running",
        "progress": progress,
        "message": message,
        "events": events,
        "estimatedRemainingSeconds": max(0, round(duration - elapsed)),
        "result": copy.deepcopy(job.result) if complete else None,
    }


def create_app(
    *,
    task_database: Path | None = None,
    distiller_cache_root: Path | None = None,
    demo_replay_seconds: float = DEFAULT_DEMO_REPLAY_SECONDS,
    demo_snapshot_root: Path | None = DEMO_SNAPSHOT_ROOT,
    demo_archive_sha256: str | None = DEMO_ARCHIVE_SHA256,
    password_auth: PasswordAuth | None = None,
    load_auth_from_environment: bool = True,
    validate_llm_configuration: bool = True,
) -> FastAPI:
    if demo_replay_seconds < 0:
        raise ValueError("demo_replay_seconds 不能小于 0。")
    if load_auth_from_environment:
        load_project_env()
    logging_options = configure_logging()
    task_store = GenerationTaskStore(task_database or TASK_DATABASE)
    distiller_cache = DistillationCache(
        distiller_cache_root or DISTILLER_CACHE_ROOT
    )
    analysis_jobs: dict[str, AnalysisJob] = {}
    analysis_locks: dict[str, threading.Lock] = {}
    analysis_jobs_lock = threading.Lock()

    auth = (
        PasswordAuth.from_environment()
        if password_auth is None and load_auth_from_environment
        else password_auth
    )
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if validate_llm_configuration:
            settings = get_llm_settings()
            LOGGER.info(
                "AgentBridge 服务启动 LLM model=%s baseUrl=%s timeout=%.1fs "
                "logLevel=%s logFile=%s",
                settings.model,
                settings.base_url,
                settings.timeout,
                logging.getLevelName(logging_options.level),
                logging_options.log_file if logging_options.file_enabled else "-",
            )
        else:
            LOGGER.info("AgentBridge 服务启动（已跳过 LLM 配置校验）")

        def purge_expired_analysis_jobs() -> None:
            ttl = _ttl_seconds(
                "ANALYSIS_JOB_TTL_SECONDS", DEFAULT_ANALYSIS_JOB_TTL_SECONDS
            )
            if ttl <= 0:
                return
            now = time.monotonic()
            with analysis_jobs_lock:
                expired = [
                    job_id
                    for job_id, job in analysis_jobs.items()
                    if now - job.started_at > ttl
                ]
                for job_id in expired:
                    analysis_jobs.pop(job_id, None)
            for job_id in expired:
                LOGGER.warning(
                    "工程分析任务超时，已自动释放 jobId=%s ttlSeconds=%.0f",
                    job_id,
                    ttl,
                )
            if expired:
                _reclaim_memory()

        stop_event = threading.Event()

        def session_janitor() -> None:
            while not stop_event.wait(SESSION_JANITOR_INTERVAL_SECONDS):
                try:
                    _purge_expired_sessions()
                    purge_expired_analysis_jobs()
                except Exception:  # noqa: BLE001
                    LOGGER.exception("会话清理任务异常")

        threading.Thread(
            target=session_janitor,
            name="agentbridge-session-janitor",
            daemon=True,
        ).start()
        try:
            yield
        finally:
            stop_event.set()
        LOGGER.info("AgentBridge 服务关闭")

    app = FastAPI(
        title="AgentBridge React API",
        version="1.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.task_store = task_store
    app.state.distiller_cache = distiller_cache
    app.state.analysis_jobs = analysis_jobs
    app.state.password_auth = auth
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def load_demo_snapshot(
        archive_path: Path,
        archive_sha256: str,
    ) -> CachedDistillation | None:
        if (
            demo_snapshot_root is None
            or demo_archive_sha256 is None
            or archive_sha256 != demo_archive_sha256
        ):
            return None
        snapshot_root = Path(demo_snapshot_root).expanduser().resolve()
        template_path = snapshot_root / "skeleton-template.v1.json"
        markdown_path = snapshot_root / "project-distillation-report.md"
        report_path = snapshot_root / "project-distillation-report.json"
        try:
            template = json.loads(template_path.read_text(encoding="utf-8"))
            report = json.loads(report_path.read_text(encoding="utf-8"))
            if (
                template["source"]["archiveSha256"] != archive_sha256
                or template["source"]["distillationReportSha256"]
                != sha256_path(report_path)
            ):
                return None
            payload = _snapshot_payload(report, template)
        except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError):
            return None
        return distiller_cache.store(
            archive_path,
            payload,
            {
                "template": template_path,
                "markdown": markdown_path,
                "json": report_path,
            },
        )

    def load_cached_archive(
        archive_path: Path,
        archive_sha256: str,
    ) -> CachedDistillation | None:
        return distiller_cache.load_digest(archive_sha256) or load_demo_snapshot(
            archive_path,
            archive_sha256,
        )

    def load_or_analyze(
        archive_path: Path,
        progress_callback: Any | None = None,
    ) -> tuple[CachedDistillation, bool]:
        archive_sha256 = distiller_cache.archive_sha256(archive_path)
        cached = load_cached_archive(archive_path, archive_sha256)
        if cached is not None:
            return cached, True
        with analysis_jobs_lock:
            digest_lock = analysis_locks.setdefault(
                archive_sha256, threading.Lock()
            )
        with digest_lock:
            cached = load_cached_archive(archive_path, archive_sha256)
            if cached is not None:
                return cached, True
            report = analyze_project_archive(
                archive_path,
                output_dir=DISTILLER_ROOT,
                progress_callback=progress_callback,
            )
            payload = _distillation_payload(report)
            return (
                distiller_cache.store(
                    archive_path,
                    payload,
                    {
                        "template": report.template_path,
                        "markdown": report.markdown_path,
                        "json": report.json_path,
                    },
                ),
                False,
            )

    def distiller_result(
        entry: CachedDistillation,
        *,
        cache_hit: bool,
    ) -> dict[str, Any]:
        payload = copy.deepcopy(entry.payload)
        payload["projectInsights"] = _project_insights(
            payload,
            _read_json_object(entry.artifact_paths.get("template")),
        )
        return {
            **payload,
            "archiveSha256": entry.archive_sha256,
            "cached": cache_hit,
            "cacheHit": cache_hit,
            "downloads": {
                kind: _register_download(entry.artifact_paths.get(kind))
                for kind in ("template", "markdown", "json")
            },
        }

    def integration_result(
        entry: CachedDistillation,
        archive_path: Path,
        *,
        cache_hit: bool,
    ) -> dict[str, Any]:
        template_path = entry.artifact_paths["template"]
        context_id, status, interpretation, rows, _template_path = (
            register_cached_integration_archive(
                archive_path,
                template_path,
                project_name=str(entry.payload["projectName"]),
                summary_text=str(entry.payload["summaryText"]),
                ai_interpretation=str(entry.payload.get("interpretation", "")),
            )
        )
        return {
            "contextId": context_id,
            "status": status,
            "interpretation": interpretation,
            "rows": rows,
            "templateDownload": _register_download(template_path),
            "archiveSha256": entry.archive_sha256,
            "cached": cache_hit,
            "cacheHit": cache_hit,
        }

    def result_for_kind(
        kind: str,
        entry: CachedDistillation,
        archive_path: Path,
        *,
        cache_hit: bool,
    ) -> dict[str, Any]:
        if kind == "distiller":
            return distiller_result(entry, cache_hit=cache_hit)
        if kind == "integration":
            return integration_result(
                entry,
                archive_path,
                cache_hit=cache_hit,
            )
        raise ValueError(f"未知分析作业类型：{kind}")

    def record_job_progress(job: AnalysisJob, progress: float, message: str) -> None:
        normalized = min(0.99, max(0.0, float(progress)))
        with analysis_jobs_lock:
            if job.events and job.events[-1]["message"] == message:
                job.events[-1]["progress"] = normalized
            else:
                if job.events:
                    job.events[-1]["status"] = "complete"
                job.events.append(
                    {
                        "seq": len(job.events) + 1,
                        "progress": normalized,
                        "message": message,
                        "status": "active",
                    }
                )
            job.progress = normalized
            job.message = message
        LOGGER.debug(
            "后台分析作业进度 jobId=%s progress=%.2f message=%s",
            job.job_id,
            normalized,
            message,
        )

    def run_analysis_job(job: AnalysisJob) -> None:
        token = set_request_id(job.request_id)
        started = time.perf_counter()
        LOGGER.info(
            "后台分析作业开始 jobId=%s kind=%s archive=%s sha256=%s",
            job.job_id,
            job.kind,
            job.archive_path,
            job.archive_sha256,
        )
        try:
            try:
                entry, cache_hit = load_or_analyze(
                    job.archive_path,
                    lambda value, description: record_job_progress(
                        job, value, description
                    ),
                )
                result = result_for_kind(
                    job.kind,
                    entry,
                    job.archive_path,
                    cache_hit=cache_hit,
                )
            except Exception as error:  # noqa: BLE001 - surfaced through polling
                with analysis_jobs_lock:
                    if job.events:
                        job.events[-1]["status"] = "error"
                    job.status = "error"
                    job.error = str(error)
                    job.message = str(error)
                LOGGER.exception(
                    "后台分析作业失败 jobId=%s kind=%s durationMs=%.1f",
                    job.job_id,
                    job.kind,
                    (time.perf_counter() - started) * 1000,
                )
                return
            with analysis_jobs_lock:
                if job.events:
                    job.events[-1]["status"] = "complete"
                job.events.append(
                    {
                        "seq": len(job.events) + 1,
                        "progress": 1.0,
                        "message": "分析完成",
                        "status": "complete",
                    }
                )
                job.cache_hit = cache_hit
                job.status = "complete"
                job.progress = 1.0
                job.message = "分析完成"
                job.result = result
            LOGGER.info(
                "后台分析作业完成 jobId=%s kind=%s cacheHit=%s durationMs=%.1f",
                job.job_id,
                job.kind,
                cache_hit,
                (time.perf_counter() - started) * 1000,
            )
        finally:
            reset_request_id(token)

    def job_payload(job: AnalysisJob) -> dict[str, Any]:
        if job.cache_hit and job.result is not None:
            state = _replay_payload(job, demo_replay_seconds, time.monotonic())
        else:
            with analysis_jobs_lock:
                state = {
                    "status": job.status,
                    "progress": job.progress,
                    "message": job.message,
                    "events": copy.deepcopy(job.events),
                    "estimatedRemainingSeconds": None,
                    "result": copy.deepcopy(job.result)
                    if job.status == "complete"
                    else None,
                }
        return {
            "jobId": job.job_id,
            "kind": job.kind,
            "archiveSha256": job.archive_sha256,
            "cached": job.cache_hit,
            "cacheHit": job.cache_hit,
            "replay": job.cache_hit,
            "pollAfterMs": 1000,
            "estimatedDurationSeconds": demo_replay_seconds
            if job.cache_hit
            else None,
            **state,
            "error": job.error,
        }

    def start_analysis_job(kind: str, archive: UploadFile) -> dict[str, Any]:
        archive_path = _save_upload(archive, ALLOWED_ARCHIVE_SUFFIXES)
        archive_sha256 = distiller_cache.archive_sha256(archive_path)
        cached = load_cached_archive(archive_path, archive_sha256)
        job = AnalysisJob(
            job_id=uuid4().hex,
            kind=kind,
            archive_path=archive_path,
            archive_sha256=archive_sha256,
            started_at=time.monotonic(),
            cache_hit=cached is not None,
            status="running",
            progress=0.0,
            message="已接收 ZIP，准备开始分析",
            events=[],
            request_id=request_id_var.get(),
        )
        if cached is not None:
            job.result = result_for_kind(
                kind,
                cached,
                archive_path,
                cache_hit=True,
            )
        reused_job: AnalysisJob | None = None
        with analysis_jobs_lock:
            if cached is None:
                for existing in analysis_jobs.values():
                    if (
                        existing.kind == kind
                        and existing.archive_sha256 == archive_sha256
                        and existing.status == "running"
                    ):
                        reused_job = existing
                        break
            if reused_job is None:
                analysis_jobs[job.job_id] = job
        if reused_job is not None:
            shutil.rmtree(archive_path.parent, ignore_errors=True)
            LOGGER.info(
                "后台分析作业复用运行中作业 jobId=%s kind=%s archive=%s sha256=%s "
                "discardedUpload=%s",
                reused_job.job_id,
                reused_job.kind,
                reused_job.archive_path,
                archive_sha256,
                archive_path,
            )
            return job_payload(reused_job)
        LOGGER.info(
            "后台分析作业已创建 jobId=%s kind=%s archive=%s sha256=%s cacheHit=%s",
            job.job_id,
            job.kind,
            archive_path,
            archive_sha256,
            job.cache_hit,
        )
        if cached is None:
            threading.Thread(
                target=run_analysis_job,
                args=(job,),
                name=f"agentbridge-{kind}-{job.job_id[:8]}",
                daemon=True,
            ).start()
        return job_payload(job)

    public_api_paths = {"/api/auth/status", "/api/auth/login", "/api/auth/logout"}

    @app.middleware("http")
    async def refresh_agent_session_activity(
        request: Request, call_next: Any
    ) -> Response:
        _touch_session_by_path(request.url.path)
        return await call_next(request)

    @app.middleware("http")
    async def require_authenticated_api(request: Request, call_next: Any) -> Response:
        if (
            auth is not None
            and request.url.path.startswith("/api/")
            and request.url.path not in public_api_paths
            and not auth.is_authenticated(request.cookies.get(SESSION_COOKIE))
        ):
            response: Response = JSONResponse(
                status_code=401,
                content={"detail": {"message": "登录状态已失效，请重新登录"}},
                headers={
                    "Cache-Control": "no-store",
                    "WWW-Authenticate": "Cookie",
                },
            )
        else:
            response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    install_request_logging(app, options=logging_options)

    @app.get("/api/auth/status")
    def auth_status(request: Request, response: Response) -> dict[str, bool]:
        response.headers["Cache-Control"] = "no-store"
        return {
            "required": auth is not None,
            "authenticated": auth is None
            or auth.is_authenticated(request.cookies.get(SESSION_COOKIE)),
        }

    @app.post("/api/auth/login")
    def login(payload: LoginRequest, request: Request) -> Response:
        if auth is None:
            return JSONResponse({"authenticated": True, "required": False})
        client_id = request.client.host if request.client else "unknown"
        try:
            token = auth.login(payload.password, client_id)
        except LoginRateLimitError as error:
            raise HTTPException(status_code=429, detail={"message": str(error)}) from error
        if token is None:
            raise HTTPException(
                status_code=401,
                detail={"message": "访问密码不正确"},
            )
        response = JSONResponse({"authenticated": True, "required": True})
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=auth.settings.session_duration_seconds,
            httponly=True,
            secure=auth.settings.secure_cookie,
            samesite="strict",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/auth/logout")
    def logout() -> Response:
        response = JSONResponse(
            {"authenticated": False, "required": auth is not None}
        )
        response.delete_cookie(
            SESSION_COOKIE,
            httponly=True,
            secure=auth.settings.secure_cookie if auth else False,
            samesite="strict",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "taskModes": list(TASK_MODE_CHOICES),
            "defaultTaskMode": DEFAULT_TASK_MODE,
            "extendTaskMode": EXTEND_TASK_MODE,
            "placementHeaders": PLACEMENT_HEADERS,
            "confirmationGroups": list(PREDECISION_GROUPS),
        }

    @app.post("/api/integration/analyze")
    def analyze_integration(archive: UploadFile = File(...)) -> dict[str, Any]:
        archive_path = _save_upload(archive, ALLOWED_ARCHIVE_SUFFIXES)
        try:
            entry, cache_hit = load_or_analyze(archive_path)
            result = integration_result(
                entry,
                archive_path,
                cache_hit=cache_hit,
            )
        except Exception as error:  # noqa: BLE001 - API must return actionable detail
            raise _http_error(error) from error
        LOGGER.info(
            "扩展模式分析完成 archive=%s cacheHit=%s contextId=%s rows=%d status=%s",
            archive_path.name,
            cache_hit,
            result.get("contextId", "-"),
            len(result.get("rows", [])),
            result.get("status", "-"),
        )
        return result

    @app.post("/api/integration/jobs", status_code=202)
    def start_integration_analysis_job(
        archive: UploadFile = File(...),
    ) -> dict[str, Any]:
        try:
            return start_analysis_job("integration", archive)
        except Exception as error:  # noqa: BLE001
            raise _http_error(error) from error

    @app.post("/api/distiller/jobs", status_code=202)
    def start_distiller_analysis_job(
        archive: UploadFile = File(...),
    ) -> dict[str, Any]:
        try:
            return start_analysis_job("distiller", archive)
        except Exception as error:  # noqa: BLE001
            raise _http_error(error) from error

    @app.get("/api/analysis-jobs/{job_id}")
    def get_analysis_job(job_id: str) -> dict[str, Any]:
        with analysis_jobs_lock:
            job = analysis_jobs.get(job_id)
        if job is None:
            LOGGER.warning("查询分析作业不存在 jobId=%s", job_id)
            raise HTTPException(
                status_code=404,
                detail={"message": "分析作业不存在或已失效。"},
            )
        return job_payload(job)

    @app.post("/api/integration/{context_id}/confirm")
    def confirm_integration(
        context_id: str,
        payload: PlacementConfirmation,
    ) -> dict[str, Any]:
        try:
            status, confirmed_id = confirm_integration_placements(
                context_id, payload.rows
            )
        except Exception as error:  # noqa: BLE001
            raise _http_error(error) from error
        return {"contextId": confirmed_id, "status": status, "confirmed": True}

    @app.post("/api/agent/start")
    def start_agent(
        document: UploadFile = File(...),
        task_mode: str = Form(DEFAULT_TASK_MODE),
        integration_context_id: str = Form(""),
    ) -> dict[str, Any]:
        upload_path = _save_upload(document, ALLOWED_DOCUMENT_SUFFIXES)
        document_path = upload_path
        LOGGER.info(
            "Agent 会话创建开始 taskMode=%s document=%s integrationContextId=%s",
            task_mode,
            upload_path.name,
            integration_context_id or "-",
        )
        try:
            source_sha256 = _sha256_file(upload_path)
            if upload_path.suffix.lower() == ".pdf":
                prepared = prepare_pdf_document(upload_path)
                document_path = prepared.document_path
            else:
                document_path = convert_doc_to_docx(upload_path)
            document_sha256 = source_sha256
            load_project_env()
            services = WorkflowServices()
            if task_mode == EXTEND_TASK_MODE:
                services = build_extension_workflow_services(
                    integration_context_id,
                    services,
                )
            elif task_mode != DEFAULT_TASK_MODE:
                raise ValueError(f"未知任务模式：{task_mode}")
            workflow = start_agent_workflow_session(
                document_path,
                RUN_ROOT / uuid4().hex,
                max_extraction_attempts=3,
                max_generation_attempts=3,
                services=services,
            )
            partial_ir, pending = load_confirmation_artifact(
                {
                    "partialIr": workflow.interrupt_payload["partialIr"],
                    "pendingConfirmations": workflow.interrupt_payload.get(
                        "pendingConfirmations", []
                    ),
                }
            )
            pending = reconcile_pending_confirmations(partial_ir, pending)
            released_sessions = _release_sessions_for_document(
                document_sha256, task_mode
            )
        except PdfEntryRejected as error:
            _cleanup_upload_dir(upload_path)
            LOGGER.warning(
                "PDF 入口校验未通过 document=%s errorCode=%s error=%s",
                upload_path.name,
                error.code,
                error,
            )
            raise HTTPException(
                status_code=error.status_code,
                detail={"message": error.message, "errorCode": error.code},
            ) from error
        except Exception as error:  # noqa: BLE001
            LOGGER.exception(
                "Agent 会话创建失败 taskMode=%s document=%s errorType=%s",
                task_mode,
                document_path,
                type(error).__name__,
            )
            raise _http_error(error) from error
        session_id = uuid4().hex
        record = AgentRecord(
            workflow,
            partial_ir,
            pending,
            document_path,
            task_mode,
            document_sha256=document_sha256,
        )
        with _LOCK:
            _AGENT_SESSIONS[session_id] = record
        LOGGER.info(
            "Agent 会话已创建 sessionId=%s taskMode=%s document=%s "
            "pendingConfirmations=%d replacedSessions=%d runDir=%s",
            session_id,
            task_mode,
            document_path.name,
            len(pending),
            len(released_sessions),
            workflow.run_dir,
        )
        return _agent_payload(session_id, record)

    @app.delete("/api/agent/{session_id}")
    def release_agent_session(session_id: str) -> dict[str, Any]:
        with _LOCK:
            released = _AGENT_SESSIONS.pop(session_id, None) is not None
        if released:
            _reclaim_memory()
            LOGGER.info("Agent 会话已释放 sessionId=%s", session_id)
        else:
            LOGGER.info("Agent 会话不存在或已释放 sessionId=%s", session_id)
        return {
            "sessionId": session_id,
            "released": released,
            "alreadyReleased": not released,
        }

    @app.post(
        "/api/agent/{session_id}/confirmations/transactions.entryType/preview"
    )
    def preview_entry_type_confirmation(
        session_id: str,
        payload: EntryTypePreview,
    ) -> dict[str, Any]:
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
            if record is None:
                raise HTTPException(
                    status_code=404,
                    detail={"message": "工作流会话已失效，请重新上传接口文档。"},
                )
            affected = _missing_entry_transactions(record.partial_ir)
            if not affected:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "入口类型已确认，无需重复生成预览。"},
                )
            selected = [
                str(item.get("transactionCode", "")).strip() for item in affected
            ]
            try:
                draft = prepare_group_guidance(
                    "transactions",
                    {
                        "selectedTransactions": selected,
                        "entryType": payload.value,
                    },
                    {},
                    record.partial_ir,
                    record.pending,
                    active_fields=["selectedTransactions", "entryType"],
                )
                # Exercise the same write validator while keeping the preview read-only.
                apply_transaction_form(
                    record.partial_ir,
                    draft["values"]["selectedTransactions"],
                    draft["values"]["entryType"],
                )
                summary = render_group_guidance_summary(draft)
            except (
                GuidedConfirmationError,
                ConfirmationFormError,
                ValueError,
                TypeError,
            ) as error:
                raise _http_error(error, status_code=422) from error
            _remember_confirmation_preview(record, "transactions.entryType", draft)
        return {
            "confirmationId": "transactions.entryType",
            "status": "draft",
            "draft": draft,
            "summary": summary,
        }

    @app.post(
        "/api/agent/{session_id}/confirmations/transactions.entryType/commit"
    )
    def commit_entry_type_confirmation(
        session_id: str,
        payload: ConfirmationCommit,
    ) -> dict[str, Any]:
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
            if record is None:
                raise HTTPException(
                    status_code=404,
                    detail={"message": "工作流会话已失效，请重新上传接口文档。"},
                )
            affected = _missing_entry_transactions(record.partial_ir)
            if not affected:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "入口类型已确认，请刷新当前校对状态。"},
                )
            expected_codes = [
                str(item.get("transactionCode", "")).strip() for item in affected
            ]
            try:
                _require_matching_confirmation_preview(
                    record, "transactions.entryType", payload.draft
                )
                values = validated_group_guidance_values(
                    payload.draft,
                    "transactions",
                    record.partial_ir,
                    record.pending,
                )
                selected = values.get("selectedTransactions")
                if selected != expected_codes:
                    raise GuidedConfirmationError(
                        "确认预览与当前待确认交易不一致，请重新生成预览。"
                    )
                updated = apply_transaction_form(
                    record.partial_ir,
                    selected,
                    values["entryType"],
                )
                errors = validate_group("transactions", updated.get("transactions"))
                if errors:
                    raise GuidedConfirmationError("; ".join(errors))
            except (
                GuidedConfirmationError,
                ConfirmationFormError,
                ValueError,
                TypeError,
            ) as error:
                raise _http_error(error, status_code=422) from error
            record.partial_ir = updated
            record.pending = _clear_entry_type_pending(updated, record.pending)
            record.confirmation_previews.pop("transactions.entryType", None)
            LOGGER.info(
                "入口类型确认已提交 sessionId=%s transactions=%d entryType=%s",
                session_id,
                len(selected),
                values["entryType"],
            )
            return _agent_payload(session_id, record)

    @app.post(
        "/api/agent/{session_id}/confirmations/cryptography.review/preview"
    )
    def preview_crypto_confirmation(
        session_id: str,
        payload: GuidedModulePreview,
    ) -> dict[str, Any]:
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
            if record is None:
                raise HTTPException(
                    status_code=404,
                    detail={"message": "工作流会话已失效，请重新上传接口文档。"},
                )
            if not _pending_group(record, "cryptography"):
                raise HTTPException(
                    status_code=409,
                    detail={"message": "加解密配置已确认，无需重复生成预览。"},
                )
            values = {
                **_crypto_initial_values(record.partial_ir),
                **copy.deepcopy(payload.values),
            }
            values["selectedTransactions"] = transaction_codes(record.partial_ir)
            try:
                draft = prepare_group_guidance(
                    "cryptography",
                    values,
                    {},
                    record.partial_ir,
                    record.pending,
                    active_fields=_crypto_active_fields(values),
                )
                effective_ir = _apply_crypto_values(record.partial_ir, draft["values"])
                errors = validate_group(
                    "cryptography", effective_ir.get("cryptography")
                )
                if errors:
                    raise GuidedConfirmationError("; ".join(errors))
                summary = render_group_guidance_summary(draft)
            except (
                GuidedConfirmationError,
                ConfirmationFormError,
                KeyError,
                ValueError,
                TypeError,
            ) as error:
                raise _http_error(error, status_code=422) from error
            _remember_confirmation_preview(record, "cryptography.review", draft)
            return {
                "confirmationId": "cryptography.review",
                "status": "draft",
                "draft": draft,
                "summary": summary,
                "effectiveGroup": copy.deepcopy(effective_ir["cryptography"]),
            }

    @app.post(
        "/api/agent/{session_id}/confirmations/cryptography.review/commit"
    )
    def commit_crypto_confirmation(
        session_id: str,
        payload: ConfirmationCommit,
    ) -> dict[str, Any]:
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
            if record is None:
                raise HTTPException(
                    status_code=404,
                    detail={"message": "工作流会话已失效，请重新上传接口文档。"},
                )
            if not _pending_group(record, "cryptography"):
                raise HTTPException(
                    status_code=409,
                    detail={"message": "加解密配置已确认，请刷新当前校对状态。"},
                )
            expected_codes = transaction_codes(record.partial_ir)
            try:
                _require_matching_confirmation_preview(
                    record, "cryptography.review", payload.draft
                )
                values = validated_group_guidance_values(
                    payload.draft,
                    "cryptography",
                    record.partial_ir,
                    record.pending,
                )
                if values.get("selectedTransactions") != expected_codes:
                    raise GuidedConfirmationError(
                        "确认预览与当前交易清单不一致，请重新生成预览。"
                    )
                updated = _apply_crypto_values(record.partial_ir, values)
                errors = validate_group(
                    "cryptography", updated.get("cryptography")
                )
                if errors:
                    raise GuidedConfirmationError("; ".join(errors))
            except (
                GuidedConfirmationError,
                ConfirmationFormError,
                KeyError,
                ValueError,
                TypeError,
            ) as error:
                raise _http_error(error, status_code=422) from error
            record.partial_ir = updated
            record.pending = finalize_pending_group(
                updated,
                record.pending,
                "cryptography",
            )
            record.confirmation_previews.pop("cryptography.review", None)
            LOGGER.info(
                "加解密配置确认已提交 sessionId=%s transactions=%d",
                session_id,
                len(expected_codes),
            )
            return _agent_payload(session_id, record)

    @app.post(
        "/api/agent/{session_id}/confirmations/communications.review/preview"
    )
    def preview_communication_confirmation(
        session_id: str,
        payload: GuidedModulePreview,
    ) -> dict[str, Any]:
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
            if record is None:
                raise HTTPException(
                    status_code=404,
                    detail={"message": "工作流会话已失效，请重新上传接口文档。"},
                )
            if _missing_entry_transactions(record.partial_ir):
                raise HTTPException(
                    status_code=409,
                    detail={"message": "请先完成入口交易清单中的 HTTP 或 SOCKET 入口类型确认。"},
                )
            if not _pending_group(record, "communications"):
                raise HTTPException(
                    status_code=409,
                    detail={"message": "通讯入口已确认，无需重复生成预览。"},
                )
            batch_transactions = _communication_batch_transactions(record)
            entry_type = _communication_batch_entry_type(batch_transactions)
            batch_codes = _communication_batch_codes(batch_transactions)
            if entry_type is None or not batch_codes:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "当前没有可确认的通讯交易，请刷新校对状态。"},
                )
            evidence_format = _record_evidence_message_format(record)
            values = {
                **_communication_initial_values(
                    record.partial_ir,
                    batch_codes,
                    entry_type,
                    evidence_format=evidence_format,
                ),
                **copy.deepcopy(payload.values),
            }
            try:
                selected_codes = _validate_communication_batch_selection(
                    record,
                    values.get("selectedTransactions"),
                    batch_transactions,
                )
            except GuidedConfirmationError as error:
                raise _http_error(error, status_code=422) from error
            requested_format = str(values.get("messageFormat", "")).strip().upper()
            resolved_format = evidence_format or requested_format
            values.update(
                {
                    "selectedTransactions": selected_codes,
                    "entryType": entry_type,
                    "messageFormat": resolved_format,
                }
            )
            if entry_type == "HTTP":
                values["contentType"] = _content_type_for_message_format(
                    resolved_format
                )
            if entry_type == "SOCKET":
                values["routingStrategy"] = "TRANSACTION_CODE"
            try:
                draft = prepare_group_guidance(
                    "communications",
                    values,
                    {},
                    record.partial_ir,
                    record.pending,
                    active_fields=_communication_active_fields(values),
                )
                effective_ir = _apply_communication_values(
                    record.partial_ir, draft["values"]
                )
                errors = validate_group(
                    "communications",
                    _selected_communication_bindings(
                        effective_ir, selected_codes
                    ),
                )
                if errors:
                    raise GuidedConfirmationError("; ".join(errors))
                summary = render_group_guidance_summary(draft)
            except (
                GuidedConfirmationError,
                ConfirmationFormError,
                KeyError,
                ValueError,
                TypeError,
            ) as error:
                raise _http_error(error, status_code=422) from error
            _remember_confirmation_preview(record, "communications.review", draft)
            return {
                "confirmationId": "communications.review",
                "status": "draft",
                "draft": draft,
                "summary": summary,
                "effectiveGroup": copy.deepcopy(effective_ir["communications"]),
            }

    @app.post(
        "/api/agent/{session_id}/confirmations/communications.review/commit"
    )
    def commit_communication_confirmation(
        session_id: str,
        payload: ConfirmationCommit,
    ) -> dict[str, Any]:
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
            if record is None:
                raise HTTPException(
                    status_code=404,
                    detail={"message": "工作流会话已失效，请重新上传接口文档。"},
                )
            if _missing_entry_transactions(record.partial_ir):
                raise HTTPException(
                    status_code=409,
                    detail={"message": "请先完成入口交易清单中的 HTTP 或 SOCKET 入口类型确认。"},
                )
            if not _pending_group(record, "communications"):
                raise HTTPException(
                    status_code=409,
                    detail={"message": "通讯入口已确认，请刷新当前校对状态。"},
                )
            batch_transactions = _communication_batch_transactions(record)
            entry_type = _communication_batch_entry_type(batch_transactions)
            if entry_type is None:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "当前通讯批次已变化，请重新生成预览。"},
                )
            evidence_format = _record_evidence_message_format(record)
            try:
                _require_matching_confirmation_preview(
                    record, "communications.review", payload.draft
                )
                values = validated_group_guidance_values(
                    payload.draft,
                    "communications",
                    record.partial_ir,
                    record.pending,
                )
                selected_codes = _validate_communication_batch_selection(
                    record,
                    values.get("selectedTransactions"),
                    batch_transactions,
                )
                if values.get("entryType") != entry_type:
                    raise GuidedConfirmationError(
                        "通讯入口与已确认的交易入口不一致，请重新生成预览。"
                    )
                message_format = str(values.get("messageFormat", "")).strip().upper()
                if evidence_format and message_format != evidence_format:
                    raise GuidedConfirmationError(
                        f"通讯报文格式与文档中已确定的 {evidence_format} 不一致。"
                    )
                if message_format not in {"JSON", "XML"}:
                    raise GuidedConfirmationError(
                        "通讯报文格式必须明确选择 JSON 或 XML。"
                    )
                expected_content_type = _content_type_for_message_format(
                    message_format
                )
                if (
                    entry_type == "HTTP"
                    and values.get("contentType") != expected_content_type
                ):
                    raise GuidedConfirmationError(
                        f"HTTP Content-Type 必须与 {message_format} 报文格式一致。"
                    )
                if (
                    entry_type == "SOCKET"
                    and values.get("routingStrategy") != "TRANSACTION_CODE"
                ):
                    raise GuidedConfirmationError(
                        "Socket 通讯必须按交易码进行路由。"
                    )
                updated = _apply_communication_values(record.partial_ir, values)
                errors = validate_group(
                    "communications",
                    _selected_communication_bindings(updated, selected_codes),
                )
                if errors:
                    raise GuidedConfirmationError("; ".join(errors))
            except (
                GuidedConfirmationError,
                ConfirmationFormError,
                KeyError,
                ValueError,
                TypeError,
            ) as error:
                raise _http_error(error, status_code=422) from error
            record.partial_ir = updated
            record.confirmed_communication_codes.update(selected_codes)
            remaining_codes = _unconfirmed_communication_codes(record)
            if remaining_codes:
                record.pending = _retain_communications_pending(
                    updated,
                    record.pending,
                    remaining_codes,
                )
            else:
                record.pending = finalize_pending_group(
                    updated,
                    record.pending,
                    "communications",
                )
            record.confirmation_previews.pop("communications.review", None)
            LOGGER.info(
                "通讯入口确认已提交 sessionId=%s batchCodes=%d remainingCodes=%d",
                session_id,
                len(selected_codes),
                len(remaining_codes),
            )
            return _agent_payload(session_id, record)

    @app.put("/api/agent/{session_id}/groups/{group_name}")
    def update_group(
        session_id: str,
        group_name: str,
        payload: GroupUpdate,
    ) -> dict[str, Any]:
        if group_name not in PREDECISION_GROUPS:
            raise HTTPException(
                status_code=404,
                detail={"message": f"未知确认分组：{group_name}"},
            )
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
        if record is None:
            raise HTTPException(
                status_code=404,
                detail={"message": "工作流会话已失效，请重新上传接口文档。"},
            )
        if group_name == "transactions" and _missing_entry_transactions(
            record.partial_ir
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "入口类型需要通过引导式确认预览并显式提交。"
                },
            )
        if group_name in {"cryptography", "communications"} and _pending_group(
            record, group_name
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": f"{_MODULE_CONFIRMATION_COPY[group_name][0]}需要通过引导式预览并显式确认。"
                },
            )
        before_codes = transaction_codes(record.partial_ir)
        LOGGER.info(
            "确认分组写入开始 sessionId=%s group=%s transactionCodes=%s entryCount=%d",
            session_id,
            group_name,
            before_codes,
            _group_entry_count(record.partial_ir, group_name),
        )
        errors = validate_group(group_name, payload.value)
        if errors:
            LOGGER.warning(
                "确认分组写入被拒绝 sessionId=%s group=%s reasons=%s",
                session_id,
                group_name,
                errors,
            )
            raise HTTPException(
                status_code=422,
                detail={"message": "分组校验失败", "issues": errors},
            )
        candidate = copy.deepcopy(record.partial_ir)
        candidate[group_name] = copy.deepcopy(payload.value)
        summary: dict[str, Any] = {}
        if group_name == "transactions":
            candidate, summary = reconcile_transaction_code_changes_with_summary(
                record.partial_ir, candidate
            )
            if summary.get("renamed") or summary.get("removed"):
                LOGGER.info(
                    "交易码引用级联 sessionId=%s renamed=%s removed=%s affected=%s",
                    session_id,
                    summary["renamed"],
                    summary["removed"],
                    summary["affected"],
                )
        reference_errors = reference_integrity_errors(candidate)
        if reference_errors:
            LOGGER.warning(
                "确认分组写入被拒绝 sessionId=%s group=%s reasons=%s",
                session_id,
                group_name,
                reference_errors,
            )
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "交易码引用校验失败，请检查其它分组中的旧交易码",
                    "issues": reference_errors,
                },
            )
        record.partial_ir = candidate
        record.pending = finalize_pending_group(
            record.partial_ir,
            record.pending,
            group_name,
        )
        LOGGER.info(
            "确认分组写入完成 sessionId=%s group=%s transactionCodes=%s "
            "entryCount=%d remainingPending=%d",
            session_id,
            group_name,
            transaction_codes(record.partial_ir),
            _group_entry_count(record.partial_ir, group_name),
            len(record.pending),
        )
        payload_result = _agent_payload(session_id, record)
        if summary.get("renamed") or summary.get("removed"):
            payload_result["changeSummary"] = summary
        return payload_result

    @app.post("/api/agent/{session_id}/continue")
    def continue_agent(
        session_id: str,
        payload: WorkflowConfirmation,
    ) -> dict[str, Any]:
        with _LOCK:
            record = _AGENT_SESSIONS.get(session_id)
        if record is None:
            raise HTTPException(
                status_code=404,
                detail={"message": "工作流会话已失效，请重新上传接口文档。"},
            )
        if _missing_entry_transactions(record.partial_ir):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "请先在入口交易清单中预览并确认 HTTP 或 SOCKET 入口类型。"
                },
            )
        LOGGER.info(
            "Agent 工作流继续开始 sessionId=%s taskMode=%s runDir=%s pending=%d",
            session_id,
            record.task_mode,
            record.workflow.run_dir,
            len(record.pending),
        )
        record.pending = reconcile_pending_confirmations(
            record.partial_ir,
            record.pending,
        )
        if actionable_pending(record.pending):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "仍有待确认项，请在对应模块中逐项预览并显式确认后再继续。"
                },
            )
        try:
            confirmed, automatic_defaults = prepare_ir_for_automatic_confirmation(
                record.partial_ir
            )
            updates = list(
                stream_agent_workflow_session(record.workflow, confirmed)
            )
            final = workflow_session_state(record.workflow)
            report = final.get("validationReport", {})
            project_path = Path(final["generatedProjectPath"])
            archive_path = _archive_generated_project(
                project_path,
                record.workflow.run_dir / "java-project.zip",
            )
            generated_files = _generated_files(
                project_path,
                final.get("generationManifest"),
                extension_project=record.task_mode == EXTEND_TASK_MODE,
            )
            task_id = uuid4().hex
            artifacts = [
                artifact
                for artifact in (
                    _task_artifact(
                        "project",
                        archive_path,
                        "java-project.zip",
                        "application/zip",
                    ),
                    _task_artifact(
                        "workflowReport",
                        record.workflow.run_dir / "workflow-report.json",
                        "workflow-report.json",
                        "application/json",
                    ),
                    _task_artifact(
                        "validationReport",
                        final.get("validationReportPath"),
                        "validation-report.json",
                        "application/json",
                    ),
                )
                if artifact is not None
            ]
            response_payload = {
                "stage": "complete"
                if final.get("validationPassed")
                else "validation_error",
                "status": final.get("status", "failed"),
                "validationPassed": bool(final.get("validationPassed")),
                "validationStatus": final.get("validationStatus")
                or ("passed" if final.get("validationPassed") else "failed"),
                "generationAttempts": final.get("generationAttempts", 0),
                "events": final.get("events", []),
                "updates": [next(iter(update), "") for update in updates],
                "validationReport": report,
                "generatedFiles": generated_files,
                "automaticDefaults": automatic_defaults,
            }
            task_store.save_task(
                task_id=task_id,
                session_id=session_id,
                source_filename=record.document_path.name,
                task_mode=record.task_mode,
                status=response_payload["status"],
                validation_passed=response_payload["validationPassed"],
                generation_attempts=response_payload["generationAttempts"],
                metadata=response_payload,
                artifacts=artifacts,
            )
            LOGGER.info(
                "生成任务已落库 taskId=%s sessionId=%s status=%s validationPassed=%s "
                "generationAttempts=%s artifacts=%d",
                task_id,
                session_id,
                response_payload["status"],
                response_payload["validationPassed"],
                response_payload["generationAttempts"],
                len(artifacts),
            )
        except Exception as error:  # noqa: BLE001
            LOGGER.exception("Agent 工作流继续失败 sessionId=%s", session_id)
            raise _http_error(error) from error
        finally:
            # 会话结束（成功或失败）即释放，并把空闲堆页归还给 OS
            with _LOCK:
                released = _AGENT_SESSIONS.pop(session_id, None) is not None
            if released:
                _reclaim_memory()
        result = {
            **response_payload,
            "taskId": task_id,
            "downloads": _persistent_downloads(
                task_id,
                (artifact.kind for artifact in artifacts),
            ),
        }
        LOGGER.info(
            "Agent 工作流完成 sessionId=%s taskId=%s status=%s validationPassed=%s "
            "generationAttempts=%s generatedFiles=%d nodes=%s",
            session_id,
            task_id,
            response_payload["status"],
            response_payload["validationPassed"],
            response_payload["generationAttempts"],
            len(response_payload.get("generatedFiles", [])),
            response_payload.get("updates", []),
        )
        return result

    @app.get("/api/tasks")
    def list_generated_tasks(limit: int = 50, offset: int = 0) -> dict[str, Any]:
        if limit < 1 or limit > 200 or offset < 0:
            raise HTTPException(
                status_code=422,
                detail={"message": "任务列表参数无效：limit 需为 1-200，offset 不能小于 0。"},
            )
        return {"tasks": task_store.list_tasks(limit=limit, offset=offset)}

    @app.get("/api/tasks/{task_id}")
    def get_generated_task(task_id: str) -> dict[str, Any]:
        task = task_store.get_task(task_id)
        if task is None:
            raise HTTPException(
                status_code=404,
                detail={"message": "生成任务不存在。"},
            )
        task["downloads"] = _persistent_downloads(
            task_id,
            (item["kind"] for item in task["artifacts"]),
        )
        return task

    @app.get("/api/tasks/{task_id}/artifacts/{kind}")
    def download_generated_artifact(task_id: str, kind: str) -> Response:
        artifact = task_store.get_artifact(task_id, kind)
        if artifact is None:
            raise HTTPException(
                status_code=404,
                detail={"message": "生成任务附件不存在。"},
            )
        filename = quote(artifact.filename)
        LOGGER.info(
            "任务附件下载 taskId=%s kind=%s filename=%s sizeBytes=%d",
            task_id,
            kind,
            artifact.filename,
            len(artifact.content),
        )
        return Response(
            artifact.content,
            media_type=artifact.media_type,
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
        )

    @app.get("/api/tasks/{task_id}/source")
    def preview_generated_source(task_id: str, path: str) -> dict[str, Any]:
        archive = task_store.get_artifact(task_id, "project")
        if archive is None:
            raise HTTPException(
                status_code=404,
                detail={"message": "生成任务或工程附件不存在。"},
            )
        return _source_preview(archive, path)

    @app.post("/api/distiller/analyze")
    def distill_project(archive: UploadFile = File(...)) -> dict[str, Any]:
        archive_path = _save_upload(archive, ALLOWED_ARCHIVE_SUFFIXES)
        try:
            entry, cache_hit = load_or_analyze(archive_path)
        except DistillationError as error:
            raise _http_error(error) from error
        except Exception as error:  # noqa: BLE001
            raise _http_error(error) from error
        result = distiller_result(entry, cache_hit=cache_hit)
        LOGGER.info(
            "工程骨架分析完成 archive=%s cacheHit=%s project=%s classes=%s",
            archive_path.name,
            cache_hit,
            result.get("projectName", "-"),
            result.get("summary", {}).get("totalClasses")
            if isinstance(result.get("summary"), dict)
            else None,
        )
        return result

    @app.get("/api/downloads/{token}")
    def download(token: str) -> FileResponse:
        with _LOCK:
            record = _DOWNLOADS.get(token)
        if record is None or not record.path.is_file():
            LOGGER.warning("下载令牌不存在或文件已失效 token=%s", token)
            raise HTTPException(
                status_code=404,
                detail={"message": "下载文件不存在或已失效。"},
            )
        LOGGER.info(
            "文件下载 token=%s filename=%s sizeBytes=%d",
            token,
            record.filename,
            record.path.stat().st_size,
        )
        return FileResponse(record.path, filename=record.filename)

    app.mount(
        "/brand-assets",
        StaticFiles(directory=PROJECT_ROOT / "assets"),
        name="brand-assets",
    )
    if FRONTEND_DIST.is_dir():
        app.mount(
            "/",
            StaticFiles(directory=FRONTEND_DIST, html=True),
            name="frontend",
        )
    return app


app = create_app()


if __name__ == "__main__":
    LOGGER.info("以开发模式启动 FastAPI 服务 host=127.0.0.1 port=8000")
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        reload=False,
        access_log=False,
    )
