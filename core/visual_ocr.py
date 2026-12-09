"""Offline OCR for figure-embedded tables.

Intranet deployments have no public OCR cloud API. This module wraps a fully
local engine (``rapidocr`` with bundled ONNX models + ``onnxruntime``) and adds
the table-structure layer: OCR boxes are clustered into rows by their vertical
centre and into columns by their left edge, then re-emitted as a 2-D matrix.
The matrix is what the visual evidence channel consumes, so a screenshot of a
field table becomes the same rows a native DOCX table would produce.

The callable contract matches ``core.reading_flow``::

    ocr_callable(blob: bytes, meta: dict) -> dict

returning ``text``, ``confidence``, ``rows``, ``engine`` and ``error``. Failures
never raise; the caller degrades to text-only evidence instead.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Iterable, Sequence
from statistics import median
from typing import Any

__all__ = [
    "OfflineTableOCR",
    "boxes_to_matrix",
    "default_table_ocr",
]


def _box_bounds(box: Sequence[Any]) -> tuple[float, float, float, float]:
    """Return ``(x0, y0, x1, y1)`` for a 4-point or 8-number OCR box."""
    points: list[tuple[float, float]] = []
    if len(box) == 4 and all(
        isinstance(point, (list, tuple)) and len(point) >= 2 for point in box
    ):
        points = [(float(point[0]), float(point[1])) for point in box]
    elif len(box) >= 8 and not isinstance(box[0], (list, tuple)):
        values = [float(value) for value in box[:8]]
        points = [(values[index], values[index + 1]) for index in range(0, 8, 2)]
    else:
        # Already flattened pairs, e.g. [(x, y), ...] with numpy scalars.
        points = [(float(point[0]), float(point[1])) for point in box]
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _cluster_rows(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not items:
        return []
    heights = [item["height"] for item in items if item["height"] > 0]
    tolerance = max(6.0, 0.6 * (median(heights) if heights else 12.0))
    ordered = sorted(items, key=lambda item: item["centerY"])
    rows: list[list[dict[str, Any]]] = []
    centers: list[float] = []
    for item in ordered:
        if rows and abs(item["centerY"] - centers[-1]) <= tolerance:
            rows[-1].append(item)
            centers[-1] = sum(entry["centerY"] for entry in rows[-1]) / len(rows[-1])
        else:
            rows.append([item])
            centers.append(item["centerY"])
    return rows


def _cluster_columns(items: list[dict[str, Any]]) -> list[float]:
    widths = [item["x1"] - item["x0"] for item in items if item["x1"] > item["x0"]]
    tolerance = max(10.0, 0.4 * (median(widths) if widths else 20.0))
    anchors: list[float] = []
    for left in sorted(item["x0"] for item in items):
        if anchors and left - anchors[-1] <= tolerance:
            anchors[-1] = (anchors[-1] + left) / 2
        else:
            anchors.append(left)
    return anchors


def boxes_to_matrix(
    boxes: Iterable[Sequence[Any]],
    texts: Iterable[str],
    scores: Iterable[float] | None = None,
) -> tuple[list[list[str]], float]:
    """Rebuild a row/column matrix from OCR boxes and recognised text."""
    score_list = list(scores) if scores is not None else []
    items: list[dict[str, Any]] = []
    for index, (box, text) in enumerate(zip(boxes, texts)):
        value = str(text or "").strip()
        if not value:
            continue
        try:
            x0, y0, x1, y1 = _box_bounds(box)
        except (TypeError, ValueError, IndexError):
            continue
        score = 0.0
        if index < len(score_list):
            try:
                score = float(score_list[index])
            except (TypeError, ValueError):
                score = 0.0
        items.append(
            {
                "text": value,
                "score": score,
                "x0": x0,
                "x1": x1,
                "y0": y0,
                "y1": y1,
                "centerY": (y0 + y1) / 2,
                "height": max(0.0, y1 - y0),
            }
        )
    if not items:
        return [], 0.0
    rows = _cluster_rows(items)
    anchors = _cluster_columns(items)
    matrix: list[list[str]] = []
    for row in rows:
        cells = ["" for _ in anchors]
        for item in sorted(row, key=lambda entry: entry["x0"]):
            column = min(
                range(len(anchors)),
                key=lambda index: abs(anchors[index] - item["x0"]),
            )
            if cells[column]:
                cells[column] = f"{cells[column]} {item['text']}"
            else:
                cells[column] = item["text"]
        matrix.append(cells)
    confidence = (
        sum(item["score"] for item in items) / len(items) if items else 0.0
    )
    return matrix, confidence


def _rows_to_text(rows: Sequence[Sequence[str]]) -> str:
    return "\n".join("\t".join(str(cell) for cell in row) for row in rows)


class OfflineTableOCR:
    """Lazy, thread-safe wrapper around a local RapidOCR engine."""

    def __init__(
        self,
        engine: Any | None = None,
        *,
        min_width: int = 900,
        max_width: int = 2400,
    ) -> None:
        self._engine = engine
        self._engine_error: str | None = None
        self._lock = threading.Lock()
        self._min_width = min_width
        self._max_width = max_width

    def _ensure_engine(self) -> Any | None:
        if self._engine is not None:
            return self._engine
        with self._lock:
            if self._engine is not None:
                return self._engine
            try:
                from rapidocr import RapidOCR  # type: ignore[import-not-found]

                self._engine = RapidOCR()
            except Exception as error:  # noqa: BLE001 - report, never raise
                self._engine_error = (
                    "本地 OCR 引擎不可用（需要 rapidocr + onnxruntime）: "
                    f"{error}"
                )
                return None
        return self._engine

    def _prepare(self, blob: bytes) -> Any:
        import numpy as np
        from PIL import Image

        image = Image.open(io.BytesIO(blob)).convert("RGB")
        width, height = image.size
        scale = 1.0
        if width < self._min_width and width > 0:
            scale = min(3.0, self._min_width / width)
        elif width > self._max_width:
            scale = self._max_width / width
        if scale != 1.0:
            image = image.resize(
                (max(1, int(width * scale)), max(1, int(height * scale))),
                Image.LANCZOS,
            )
        return np.array(image)

    def _normalise_result(
        self, result: Any
    ) -> tuple[list[Any], list[str], list[float]]:
        if result is None:
            return [], [], []
        boxes = getattr(result, "boxes", None)
        texts = getattr(result, "txts", None)
        scores = getattr(result, "scores", None)
        if boxes is None and isinstance(result, dict):
            boxes = result.get("boxes")
            texts = result.get("txts") or result.get("texts")
            scores = result.get("scores")
        if boxes is None and isinstance(result, (list, tuple)):
            boxes = []
            texts = []
            scores = []
            for item in result:
                if not isinstance(item, (list, tuple)) or len(item) < 2:
                    continue
                boxes.append(item[0])
                texts.append(str(item[1]))
                scores.append(float(item[2]) if len(item) > 2 else 0.0)
        box_list = list(boxes) if boxes is not None else []
        text_list = [str(text) for text in texts] if texts is not None else []
        score_list = list(scores) if scores is not None else []
        return box_list, text_list, score_list

    def __call__(self, blob: bytes, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        engine = self._ensure_engine()
        if engine is None:
            return {
                "text": "",
                "confidence": 0.0,
                "rows": [],
                "engine": "unavailable",
                "error": self._engine_error or "本地 OCR 引擎不可用",
            }
        try:
            image = self._prepare(blob)
            result = engine(image)
            boxes, texts, scores = self._normalise_result(result)
            rows, confidence = boxes_to_matrix(boxes, texts, scores)
            text = _rows_to_text(rows) if rows else "\n".join(texts)
            return {
                "text": text,
                "confidence": round(confidence, 6),
                "rows": rows,
                "engine": "rapidocr",
                "error": "",
            }
        except Exception as error:  # noqa: BLE001 - OCR must not break parsing
            return {
                "text": "",
                "confidence": 0.0,
                "rows": [],
                "engine": "rapidocr",
                "error": f"OCR 识别失败: {error}",
            }


_DEFAULT_OCR = OfflineTableOCR()


def default_table_ocr(
    blob: bytes, meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Module-level singleton callable for ``load_document_evidence``."""
    return _DEFAULT_OCR(blob, meta)
