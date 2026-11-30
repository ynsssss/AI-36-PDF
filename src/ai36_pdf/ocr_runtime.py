"""Bounded OCR subprocess supervision. No Paddle imports in the parent."""
from __future__ import annotations

import os
import json
import sys
import tempfile
from importlib import metadata
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping, Sequence


class OCRResourceError(RuntimeError):
    def __init__(self, reason: str, *, pid: int | None = None):
        super().__init__(reason)
        self.pid = pid


def run_guarded(
    command: Sequence[str], *, work_dir: Path, timeout_seconds: float = 90,
    memory_limit_bytes: int = 3_758_096_384,
    min_free_disk_bytes: int = 1_073_741_824,
) -> dict:
    """Run an isolated process group, killing it on the wall-clock deadline."""
    import psutil

    if shutil.disk_usage(work_dir).free < min_free_disk_bytes:
        raise OCRResourceError("disk limit: insufficient free space")
    started = time.monotonic()
    peak_rss = 0
    process = subprocess.Popen(command, cwd=work_dir, start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while process.poll() is None:
            if time.monotonic() - started >= timeout_seconds:
                raise OCRResourceError("timeout", pid=process.pid)
            try:
                leader = psutil.Process(process.pid)
                rss = 0
                for child in [leader, *leader.children(recursive=True)]:
                    try:
                        rss += child.memory_info().rss
                    except psutil.NoSuchProcess:
                        pass
                peak_rss = max(peak_rss, rss)
            except psutil.NoSuchProcess:
                rss = 0
            if rss > memory_limit_bytes:
                raise OCRResourceError("memory limit exceeded", pid=process.pid)
            if shutil.disk_usage(work_dir).free < min_free_disk_bytes:
                raise OCRResourceError("disk limit: insufficient free space", pid=process.pid)
            time.sleep(min(0.05, timeout_seconds))
        if process.returncode:
            raise RuntimeError(f"OCR worker exited with code {process.returncode}")
        return {"pid": process.pid, "elapsed_seconds": time.monotonic() - started,
                "peak_rss_bytes": peak_rss}
    finally:
        # Always kill the group, including descendants left by an exited leader.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


class GuardedPaddleOCRAdapter:
    """Lazy PaddleOCR 3.x, one killable worker per page (including model init)."""

    def __init__(self, *, config: Mapping[str, Any] | None = None,
                 timeout_seconds: float = 90, memory_limit_bytes: int = 3_758_096_384,
                 min_free_disk_bytes: int = 1_073_741_824):
        self._config = {
            "lang": "ru", "ocr_version": "PP-OCRv5",
            "use_doc_orientation_classify": False, "use_doc_unwarping": False,
            "use_textline_orientation": False, "text_det_limit_side_len": 640,
            "text_det_limit_type": "max", "device": "cpu",
            **dict(config or {}),
        }
        self.limits = {"timeout_seconds": timeout_seconds,
                       "memory_limit_bytes": memory_limit_bytes,
                       "min_free_disk_bytes": min_free_disk_bytes}
        self.last_metadata: dict[str, Any] = {}

    @property
    def config(self) -> dict[str, Any]:
        return dict(self._config)

    def recognize(self, image_path: Path, *, page: int,
                  config: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]:
        self.last_metadata = {}
        with tempfile.TemporaryDirectory(prefix=".ocr-worker-", dir=image_path.parent) as tmp:
            work = Path(tmp)
            request, response = work / "request.json", work / "response.json"
            request.write_text(json.dumps({"image": str(image_path.resolve()), "page": page,
                                          "config": {**self.config, **dict(config)}}), encoding="utf-8")
            runtime = run_guarded([sys.executable, str(Path(__file__).resolve()),
                                   str(request), str(response)], work_dir=work, **self.limits)
            payload = json.loads(response.read_text(encoding="utf-8"))
            if "error" in payload:
                raise RuntimeError(payload["error"])
            self.last_metadata = {**payload["metadata"], "runtime": runtime}
            return payload["blocks"]


def _package_versions() -> dict[str, str | None]:
    versions = {}
    for name in ("paddleocr", "paddlepaddle", "paddlex"):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def _worker(request_path: str, response_path: str) -> None:
    """Only this subprocess entry point imports or constructs Paddle."""
    try:
        import paddleocr

        request = json.loads(Path(request_path).read_text(encoding="utf-8"))
        engine = paddleocr.PaddleOCR(**request["config"])
        results = list(engine.predict(request["image"]))
        if len(results) != 1:
            raise RuntimeError(f"PaddleOCR expected one result, got {len(results)}")
        raw = results[0].json["res"]
        blocks = [{"text": str(text), "score": float(score),
                   "bbox_px": [float(value) for value in box]}
                  for text, score, box in zip(raw.get("rec_texts", []),
                                               raw.get("rec_scores", []),
                                               raw.get("rec_boxes", []), strict=True)]
        versions = _package_versions()
        versions["paddleocr"] = getattr(paddleocr, "__version__", versions["paddleocr"])
        models = {key: value for key, value in getattr(engine, "_params", {}).items()
                  if key.endswith(("_model_name", "_model_dir"))}
        payload = {"blocks": blocks, "metadata": {"versions": versions, "models": models,
                                                  "effective_config": request["config"]}}
    except Exception as exc:
        payload = {"error": f"{type(exc).__name__}: {exc}"}
    Path(response_path).write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    _worker(*sys.argv[1:])
