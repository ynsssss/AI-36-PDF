"""Native PDF extraction and an optional OCR adapter boundary."""

from __future__ import annotations

import hashlib
import json
import math
import os
import uuid
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from .contracts import build_extracted_document
from .ocr_runtime import GuardedPaddleOCRAdapter
from .page_classifier import classify_page
from .tables import reconstruct_table


class OCRAdapter(Protocol):
    """Small adapter interface used by the page extractor."""

    def recognize(
        self, image_path: Path, *, page: int, config: Mapping[str, Any]
    ) -> Sequence[Mapping[str, Any]]: ...


@dataclass(frozen=True)
class PDFExtractConfig:
    render_dpi: int = 150
    min_native_chars: int = 20
    ocr_config: Mapping[str, Any] = field(default_factory=dict)
    ocr_pages: tuple[int, ...] | None = None
    max_pages: int = 4
    max_pixels: int = 20_000_000
    checkpoint_dir: str | Path | None = None
    tile_oversize: bool = False
    render_native: bool = True
    # Explicit per-page OCR grids. A grid is never inferred: without one a
    # page keeps `tables: []` and reports that reconstruction needs OCR.
    table_layouts: Mapping[int, Sequence[Mapping[str, Any]]] = field(default_factory=dict)


# Backward-compatible import, now safe to construct in the parent process.
PaddleOCRAdapter = GuardedPaddleOCRAdapter


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _round_box(values: Sequence[float]) -> list[float]:
    return [round(float(value), 2) for value in values[:4]]


def _native_status(text: str, *, min_chars: int) -> str:
    stripped = text.strip()
    if not stripped:
        return "empty"
    # These are common PDF text-layer corruption markers observed in the
    # supplied Chulpanovo pages. They trigger OCR rather than being accepted.
    if any(marker in stripped for marker in ("\ufffd", "€", "^")):
        return "suspect"
    if len(stripped) < min_chars:
        return "suspect"
    controls = [
        char
        for char in stripped
        if unicodedata.category(char).startswith("C") and char not in "\n\r\t"
    ]
    if controls:
        return "suspect"
    return "usable"


def _canonical_frame_line(value: str) -> str:
    """Normalize one candidate line for exact title-block label comparison."""
    return " ".join(value.casefold().split()).replace("№", "n°")


FRAME_LABEL_LINES = frozenset({
    "инв. n° подл.", "подп. и дата", "взам. инв. n°",
    "изм. кол.уч. лист n°док. подпись дата",
    "изм. кол. уч лист n док. подпись дата", "лист", "формат",
    "формат а4", "формат a4", "копировал", "а4", "a4",
})


def _is_frame_label_block(text: str) -> bool:
    """Exclude exact frame labels, never a paragraph merely mentioning one."""
    lines = [_canonical_frame_line(line) for line in str(text).splitlines() if line.strip()]
    return bool(lines) and all(line in FRAME_LABEL_LINES for line in lines)


def _has_native_body_text(page: Any) -> bool:
    """Sparse margin/footer text is not evidence that an outlined body was read."""
    width, height = float(page.rect.width), float(page.rect.height)
    for block in page.get_text("blocks"):
        if len(block) < 5 or not str(block[4]).strip() or (len(block) > 6 and block[6] != 0):
            continue
        if _is_frame_label_block(str(block[4])):
            continue
        x = (float(block[0]) + float(block[2])) / 2
        y = (float(block[1]) + float(block[3])) / 2
        if .10 * width <= x <= .95 * width and .05 * height <= y <= .93 * height:
            return True
    return False


def _native_blocks(page: Any) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for block in page.get_text("blocks"):
        if len(block) < 5 or not str(block[4]).strip():
            continue
        blocks.append(
            {
                "text": str(block[4]),
                "bbox_pt": _round_box(block[:4]),
                "block_type": int(block[5]) if len(block) > 5 else 0,
            }
        )
    return blocks


def _normalize_ocr_blocks(
    blocks: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for index, block in enumerate(blocks):
        text = str(block.get("text", "")).strip()
        if not text:
            continue
        bbox = block.get("bbox_px", block.get("box"))
        if not isinstance(bbox, Sequence) or isinstance(bbox, (str, bytes)) or len(bbox) != 4:
            raise ValueError(f"OCR block {index} must contain a four-value bbox_px")
        score = block.get("score")
        score_value = float(score) if score is not None else None
        normalized.append(
            {
                "text": text,
                "bbox_px": _round_box(bbox),
                "score": score_value,
            }
        )
    return normalized


def _save_checkpoint(path: Path, manifest: Mapping[str, Any]) -> None:
    """Atomically publish each completed page, with file and directory fsync."""
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    directory_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


CHECKPOINT_SCHEMA_VERSION = 2


def _json_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _reconstruct_tables(
    page_record: dict[str, Any],
    layouts: Mapping[int, Sequence[Mapping[str, Any]]],
) -> list[dict[str, Any]]:
    """Apply the explicit grids to one page's already-extracted OCR blocks.

    Table rows are derived rather than extracted, so they are rebuilt on every
    run and never stored in the OCR checkpoint. Correcting a grid therefore
    costs nothing instead of re-running OCR.
    """
    page_number = int(page_record["page"])
    ocr = page_record.get("ocr", {})
    issues: list[dict[str, Any]] = []
    page_record["tables"] = []
    for layout in layouts.get(page_number, ()):
        if ocr.get("status") != "success":
            issues.append({
                "code": "TABLE_OCR_REQUIRED", "severity": "warning", "status": "open",
                "page": page_number, "table_id": layout["table_id"],
                "message": "table reconstruction needs OCR blocks for this page",
            })
            continue
        page_record["tables"].append(reconstruct_table(ocr["blocks"], layout))
        issues.append({
            "code": "TABLE_REVIEW_REQUIRED", "severity": "warning", "status": "open",
            "page": page_number, "table_id": layout["table_id"],
            "message": "reconstructed cells keep raw tokens and require visual review",
        })
    return issues


def _classify_extracted_page(page_record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Derive page labels from the already-retained native/OCR evidence."""
    native = page_record.get("native_text", {})
    ocr = page_record.get("ocr", {})
    return classify_page(
        int(page_record["page"]),
        ocr.get("blocks", ()) if isinstance(ocr, Mapping) else (),
        native_text=native,
        ocr_engine=ocr.get("engine") if isinstance(ocr, Mapping) else None,
    )


def extract_pdf(
    path: str | Path,
    *,
    render_dir: str | Path | None = None,
    ocr_adapter: OCRAdapter | None = None,
    config: PDFExtractConfig | None = None,
) -> dict[str, Any]:
    """Extract page metadata/native text and optionally OCR non-usable pages."""

    import pymupdf

    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    settings = config or PDFExtractConfig()
    for name in ("render_dpi", "max_pages", "max_pixels", "min_native_chars"):
        value = getattr(settings, name)
        if type(value) is not int or value < (0 if name == "min_native_chars" else 1):
            raise ValueError(f"{name} must be a valid positive integer (min_native_chars may be zero)")
    layouts = {int(page): tuple(items) for page, items in settings.table_layouts.items()}
    for page_number, items in layouts.items():
        if page_number < 1:
            raise ValueError("table_layouts keys must be positive page numbers")
        # Validating here keeps a bad grid from failing only after rendering.
        for layout in items:
            reconstruct_table([], layout)
    with pymupdf.open(source) as probe:
        if settings.ocr_pages is not None and any(
            type(number) is not int or not 1 <= number <= len(probe)
            for number in settings.ocr_pages
        ):
            raise ValueError("ocr_pages must contain 1-based page numbers within the document")
        if any(page > len(probe) for page in layouts):
            raise ValueError("table_layouts must reference existing document pages")
    digest = sha256_file(source)

    output_render_dir: Path | None
    if render_dir is not None:
        output_render_dir = Path(render_dir).expanduser().resolve()
    elif ocr_adapter is not None:
        # OCR needs a stable image reference. Keep generated renders beside the
        # input, but never modify the source PDF itself.
        output_render_dir = source.parent / f".{source.stem}.ai36-renders-{digest[:12]}"
    else:
        output_render_dir = None
    if output_render_dir is not None:
        output_render_dir.mkdir(parents=True, exist_ok=True)

    checkpoint_path = None
    effective_config = {**dict(getattr(ocr_adapter, "config", {})), **dict(settings.ocr_config)}
    identity = {"source_sha256": digest, "render_dpi": settings.render_dpi,
                "min_native_chars": settings.min_native_chars,
                "native_body_policy": "marginal-text.v2",
                "ocr_pages": sorted(set(settings.ocr_pages)) if settings.ocr_pages is not None else None,
                "max_pages": settings.max_pages, "max_pixels": settings.max_pixels,
                "ocr_config": effective_config,
                "adapter": f"{type(ocr_adapter).__module__}.{type(ocr_adapter).__qualname__}"}
    if settings.tile_oversize or not settings.render_native:
        identity.update(tile_oversize=settings.tile_oversize, render_native=settings.render_native)
    manifest: dict[str, Any] = {"schema_version": CHECKPOINT_SCHEMA_VERSION,
                                "identity": identity,
                                "key": _json_digest(identity), "pages": {}}
    if ocr_adapter is not None and output_render_dir is not None:
        checkpoint_dir = (Path(settings.checkpoint_dir).expanduser().resolve()
                          if settings.checkpoint_dir is not None else output_render_dir / "checkpoint")
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        checkpoint_path = checkpoint_dir / "manifest.json"
        if checkpoint_path.exists():
            existing = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            if existing.get("schema_version") != CHECKPOINT_SCHEMA_VERSION:
                raise ValueError(
                    f"checkpoint format v{existing.get('schema_version')} is not supported; "
                    "use a new checkpoint directory"
                )
            if (existing.get("identity") != identity
                    or existing.get("key") != manifest["key"]):
                raise ValueError("checkpoint identity mismatch; use a new checkpoint directory")
            for record in existing.get("pages", {}).values():
                if record.get("status") == "success" and (
                    record.get("evidence_sha256") != _json_digest(record.get("evidence"))
                ):
                    raise ValueError("checkpoint evidence integrity failure")
            manifest = existing

    pages: list[dict[str, Any]] = []
    review_issues: list[dict[str, Any]] = []
    ocr_count = 0
    with pymupdf.open(source) as document:
        for page_number, page in enumerate(document, start=1):
            text = str(page.get_text("text"))
            native_status = _native_status(text, min_chars=settings.min_native_chars)
            if native_status == "usable" and len(text.strip()) < 256 and not _has_native_body_text(page):
                native_status = "suspect"
            page_render: dict[str, Any] = {"dpi": settings.render_dpi, "path": None}
            image_path: Path | None = None
            selected = settings.ocr_pages is None or page_number in settings.ocr_pages
            cached = manifest["pages"].get(str(page_number))
            if cached and cached["status"] == "success":
                cached_page = dict(cached["evidence"])
                review_issues.extend(_reconstruct_tables(cached_page, layouts))
                cached_page.pop("classification", None)
                cached_page["classification"] = _classify_extracted_page(cached_page)
                pages.append(cached_page)
                ocr_count += 1
                continue
            skip_reason = None
            pixels = math.ceil(page.rect.width * settings.render_dpi / 72) * math.ceil(page.rect.height * settings.render_dpi / 72)
            tiled = False
            if selected and native_status != "usable" and ocr_adapter is not None:
                if ocr_count >= settings.max_pages:
                    skip_reason = "max_pages limit reached; OCR is still required"
                elif pixels > settings.max_pixels and not settings.tile_oversize:
                    skip_reason = "max_pixels limit exceeded; OCR is still required"
                else:
                    ocr_count += 1
                    tiled = pixels > settings.max_pixels
            if output_render_dir is not None and skip_reason is None and pixels <= settings.max_pixels and (
                (settings.ocr_pages is None and (settings.render_native or native_status != "usable"))
                or (selected and native_status != "usable" and ocr_adapter is not None)
            ):
                if checkpoint_path is not None and selected and native_status != "usable":
                    manifest["pages"][str(page_number)] = {"status": "running"}
                    _save_checkpoint(checkpoint_path, manifest)
                image_path = output_render_dir / f"page_{page_number:04d}_{settings.render_dpi}dpi.png"
                page.get_pixmap(dpi=settings.render_dpi, alpha=False).save(image_path)
                page_render["path"] = str(image_path)

            ocr: dict[str, Any] = {
                "status": "not_needed" if native_status == "usable" else "error",
                "engine": None,
                "config": effective_config,
                "blocks": [],
            }
            if native_status != "usable":
                if skip_reason or not selected or ocr_adapter is None:
                    message = skip_reason or ("Page is outside the explicit OCR selection; OCR is still required"
                               if not selected else "OCR adapter is not configured for a non-usable native page")
                    if not selected or skip_reason:
                        ocr["status"] = "skipped"
                    ocr["error"] = message
                    review_issues.append(
                        {
                            "code": "OCR_REQUIRED",
                            "severity": "warning",
                            "status": "open",
                            "page": page_number,
                            "message": message,
                        }
                    )
                elif image_path is None and not tiled:
                    # The branch is normally avoided by the stable render-dir
                    # default above; retain the explicit error for custom
                    # adapters that require a persisted image.
                    message = "render_dir is required when OCR is enabled"
                    ocr["error"] = message
                    review_issues.append(
                        {
                            "code": "RENDER_REQUIRED_FOR_OCR",
                            "severity": "blocker",
                            "status": "open",
                            "page": page_number,
                            "message": message,
                        }
                    )
                else:
                    try:
                        if tiled:
                            from .project_ocr import recognize_tiles
                            blocks = recognize_tiles(page, page_number, output_render_dir, settings.render_dpi,
                                                     settings.max_pixels, ocr_adapter, effective_config)
                        else:
                            blocks = ocr_adapter.recognize(image_path, page=page_number, config=effective_config)
                        ocr_blocks = _normalize_ocr_blocks(blocks)
                        if not ocr_blocks:
                            raise RuntimeError("OCR returned no text blocks")
                        ocr.update(
                            {
                                "status": "success",
                                "engine": type(ocr_adapter).__name__,
                                "blocks": ocr_blocks,
                            }
                        )
                    except Exception as exc:  # adapter errors belong in the audit
                        message = f"{type(exc).__name__}: {exc}"
                        ocr["error"] = message
                        review_issues.append(
                            {
                                "code": "OCR_ERROR",
                                "severity": "warning",
                                "status": "open",
                                "page": page_number,
                                "message": message,
                            }
                        )

            page_record = {
                "page": page_number,
                "size_pt": [round(float(page.rect.width), 2), round(float(page.rect.height), 2)],
                "rotation": int(page.rotation),
                "native_text": {
                    "status": native_status,
                    "text": text,
                    "blocks": _native_blocks(page),
                },
                "render": page_render,
                "ocr": ocr,
            }
            review_issues.extend(_reconstruct_tables(page_record, layouts))
            page_record["classification"] = _classify_extracted_page(page_record)
            pages.append(page_record)
            if checkpoint_path is not None:
                # The checkpoint stores OCR evidence only; derived table rows
                # are rebuilt on every run so a corrected grid stays cheap.
                checkpoint_evidence = {key: value for key, value in page_record.items()
                                       if key not in {"tables", "classification"}}
                manifest["pages"][str(page_number)] = {
                    "status": ocr["status"], "evidence": checkpoint_evidence,
                    "evidence_sha256": _json_digest(checkpoint_evidence),
                }
                _save_checkpoint(checkpoint_path, manifest)

    return build_extracted_document(
        path=str(source),
        sha256=digest,
        page_count=len(pages),
        pages=pages,
        review_issues=review_issues,
    )
