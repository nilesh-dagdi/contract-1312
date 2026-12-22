from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .align import Aligner
from .config import get_settings
from .docmap import build_docmap
from .fields import FIELDS, FIELD_BY_ID, FieldDef
from .fullpass import build_windows, run_pass_f, window_texts
from .ingest import ingest_pdf
from .llm import OllamaClient
from .models import Candidate, CanonicalDocument, ExtractionResult
from .readers import (
    apply_ocr_replacements,
    judge_field,
    ocr_repair,
    read_full_vision,
    read_text,
    read_vision,
    vision_verify,
)
from .retrieve import excerpt_text, rank_pages
from .rules import run_rules
from .storage import get_store
from .targeted import run_followups, run_pass_t
from .verify import merge_field, similar

_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


def executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        with _executor_lock:
            if _executor is None:
                cfg = get_settings()
                _executor = ThreadPoolExecutor(max_workers=max(1, cfg.worker_concurrency), thread_name_prefix="cz-worker")
    return _executor


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def submit(job_id: str) -> None:
    executor().submit(run_job, job_id)


def run_job(job_id: str) -> None:
    store = get_store()
    job = store.get_job(job_id)
    if not job:
        return
    doc = store.get_document(job["doc_id"])
    if not doc:
        store.update_job(job_id, status="failed", stage="error", error="Document missing", message="Document missing")
        return
    try:
        _process(job_id, doc)
    except Exception as exc:
        tb = traceback.format_exc(limit=6)
        store.update_job(job_id, status="failed", stage="error", progress=100, error=str(exc)[:2000],
                         message="Processing failed")
        store.add_event(job_id, "error", str(exc), level="error", data={"traceback": tb})
        store.update_document(doc["id"], status="failed")


def _process(job_id: str, doc: dict) -> None:
    cfg = get_settings()
    store = get_store()
    doc_id = doc["id"]
    doc_dir = cfg.doc_dir(doc_id)
    doc_dir.mkdir(parents=True, exist_ok=True)
    original = Path(doc["original_path"])
    if not original.exists():
        raise FileNotFoundError(f"Original file missing: {original}")
    filename = doc["filename"]
    image_exts = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}

    def progress(pct: float, stage: str, message: str, event: bool = False) -> None:
        store.update_job(job_id, status="running", stage=stage, progress=round(pct, 1), message=message)
        if event:
            store.add_event(job_id, stage, message)

    progress(2, "ingesting", "Opening document")
    store.add_event(job_id, "ingesting", f"Started {filename}")

    if original.suffix.lower() in image_exts:
        progress(5, "ingesting", "Converting image to PDF")
        try:
            from PIL import Image

            img = Image.open(original)
            if img.width * img.height > cfg.max_image_pixels:
                raise ValueError("Image exceeds MAX_IMAGE_PIXELS")
            pdf_path = doc_dir / "original.pdf"
            img.convert("RGB").save(pdf_path, "PDF", resolution=150.0)
            original = pdf_path
            store.update_document(doc_id, original_path=str(pdf_path))
        except Exception as exc:
            raise ValueError(f"Could not convert image to PDF: {exc}") from exc
    elif original.suffix.lower() != ".pdf":
        raise ValueError("Only PDF and image uploads are supported for extraction")

    last_event = {"page": 0}

    def page_progress(pno: int, total: int, msg: str) -> None:
        pct = 2 + 13 * (pno / max(1, total))
        store.update_job(job_id, status="running", stage="ingesting", progress=round(pct, 1), message=msg)
        if pno - last_event["page"] >= 10 or pno == total:
            last_event["page"] = pno
            store.add_event(job_id, "ingesting", msg)

    sha = doc.get("sha256") or sha256_file(original)
    canonical = ingest_pdf(doc_id, original, filename, sha256=sha,
                           size_bytes=original.stat().st_size, progress=page_progress)
    store.update_document(
        doc_id,
        page_count=canonical.meta.page_count,
        kind=canonical.meta.kind,
        sha256=sha,
        size_bytes=original.stat().st_size,
        meta=canonical.meta.model_dump(),
    )
    if cfg.keep_canonical:
        (doc_dir / "canonical.json").write_text(canonical.model_dump_json(), encoding="utf-8")
    store.add_event(
        job_id, "ingesting",
        f"Parsed {canonical.meta.page_count} pages ({canonical.meta.kind})"
        + (f", {len(canonical.meta.warnings)} warnings" if canonical.meta.warnings else ""),
        data={"warnings": canonical.meta.warnings[:20]},
    )

    pages = canonical.pages
    pages_by_no = {p.number: p for p in pages}
    structure = build_docmap(pages)
    (doc_dir / "docmap.json").write_text(
        json.dumps(structure.to_dict(), ensure_ascii=False), encoding="utf-8"
    )
    store.add_event(
        job_id, "structure",
        f"Mapped {len(structure.sections)} sections, {len(structure.definitions)} definitions, "
        f"{len(structure.overrides)} precedence clauses",
    )

    progress(17, "rules", "Applying deterministic rules")
    rule_cands = run_rules(pages)
    rule_cands.pop("_errors", None)  # type: ignore[arg-type]
    store.add_event(job_id, "rules", f"Rules produced candidates for {sum(1 for v in rule_cands.values() if v)} attributes")

    client = OllamaClient()
    health = client.health()
    llm_available = bool(health.get("reachable"))
    model_info: dict[str, str] = {"llm": cfg.llm_model, "vlm": cfg.vlm_model}
    if llm_available:
        model_info["llm_digest"] = client.model_digest(cfg.llm_model)
        model_info["vlm_digest"] = client.model_digest(cfg.vlm_model)
        if not client.has_model(cfg.llm_model):
            llm_available = False
            store.add_event(job_id, "reading", f"Text model {cfg.llm_model} is not available in Ollama", level="warning")
        if not client.has_model(cfg.vlm_model):
            store.add_event(job_id, "reading", f"Vision model {cfg.vlm_model} is not available in Ollama", level="warning")
    else:
        store.add_event(job_id, "reading", f"Ollama unreachable at {cfg.ollama_base_url}; rules-only result", level="warning")

    text_cands: dict[str, Candidate] = {}
    vision_cands: dict[str, Candidate] = {}
    aligner = Aligner(pages)
    pages_by_no = {p.number: p for p in pages}
    doc_languages = canonical.meta.languages or []
    window_text_by_id: dict[str, str] = {}
    v3_logs: dict[str, Any] = {}

    if llm_available and cfg.v3_hybrid_enabled:
        progress(20, "repair", "Checking low-confidence OCR regions with the vision model")
        if cfg.vision_verify_enabled and client.has_model(cfg.vlm_model) and any(p.low_conf_units for p in pages):
            rep_warnings, replacements = ocr_repair(client, doc_dir, original, pages, cfg)
            if replacements:
                repaired = apply_ocr_replacements(pages, replacements)
                structure = build_docmap(pages)
                (doc_dir / "docmap.json").write_text(
                    json.dumps(structure.to_dict(), ensure_ascii=False), encoding="utf-8"
                )
                aligner = Aligner(pages)
                pages_by_no = {p.number: p for p in pages}
                v3_logs["ocr_repair"] = {"replacements": repaired, "warnings": rep_warnings[:10]}
                store.add_event(job_id, "repair", f"Repaired {repaired} low-confidence OCR regions")

        progress(28, "reading", "Pass F: full-coverage windowed read")
        windows = build_windows(pages, structure, cfg)
        window_text_by_id = window_texts(windows)
        pass_f, f_logs = run_pass_f(client, pages, structure, list(FIELDS), doc_languages, cfg)
        v3_logs["pass_f"] = f_logs
        store.add_event(job_id, "reading", f"Pass F ran {len(windows)} window(s)",
                        data={"windows": [w.id for w in windows]})

        progress(55, "reading", "Pass T: targeted clause-level read")
        pass_t, t_logs = run_pass_t(client, pages, structure, list(FIELDS), doc_languages, cfg)
        v3_logs["pass_t"] = t_logs
        full_vision: dict[str, Candidate] = {}
        if cfg.full_vision_pass:
            progress(62, "vision", "Independent full-vision read for scan quality")
            full_vision = read_full_vision(client, doc_dir, original, pages, list(FIELDS), cfg)
    elif llm_available:
        progress(22, "reading", "Reading contract text with the local LLM")
        store.add_event(job_id, "reading", f"R3 text pass over {len(FIELDS)} attributes")
        text_cands = read_text(client, pages, list(FIELDS), batch_size=4, docmap=structure)
        progress(52, "vision", "Cross-checking principal terms with the vision model")
        vision_fields = list(FIELDS)
        if not client.has_model(cfg.vlm_model):
            vision_cands = {}
        else:
            for i in range(0, len(vision_fields), 5):
                batch = vision_fields[i : i + 5]
                vision_cands.update(read_vision(client, doc_dir, original, pages, batch, max_pages=2, docmap=structure))
                pct = 52 + 22 * ((i + 5) / max(1, len(vision_fields)))
                store.update_job(job_id, status="running", stage="vision", progress=round(min(pct, 74), 1),
                                 message=f"Vision cross-check {min(i + 5, len(vision_fields))}/{len(vision_fields)}")
        store.add_event(job_id, "reading", "Readers finished")
    else:
        progress(74, "reading", "Skipping LLM readers (model unavailable)")

    progress(76, "verifying", "Grounding quotes, reconciling conflicts and verifying values")
    field_results = []

    if cfg.v3_hybrid_enabled and llm_available:
        cands_by_field = {f.id: (list(rule_cands.get(f.id, [])) + pass_f.get(f.id, []) + pass_t.get(f.id, [])
                                 + ([full_vision[f.id]] if f.id in full_vision else [])) for f in FIELDS}
        follow_extra, follow_chains = run_followups(
            client, pages, structure, cands_by_field, list(FIELDS), doc_languages, cfg
        )
        v3_logs["crossref"] = follow_chains
        if follow_chains:
            store.add_event(job_id, "verifying", f"Cross-reference follow-up on {len(follow_chains)} chain(s)")
        for f in FIELDS:
            cands_by_field[f.id] = cands_by_field.get(f.id, []) + follow_extra.get(f.id, [])

    for f in FIELDS:
        if cfg.v3_hybrid_enabled and llm_available:
            cands = list(cands_by_field.get(f.id, []))
            fr = merge_field(
                f, cands, aligner, pages_by_no,
                window_text_by_id=window_text_by_id,
                reconcile_client=client if cfg.reconcile_enabled else None,
                languages=doc_languages,
            )
            if cfg.vision_verify_enabled and fr.status == "present" and fr.value:
                best = next((c for c in cands if c.source in ("pass_f", "pass_t", "rule") and c.quotes), None)
                vv = vision_verify(client, doc_dir, original, f, best, pages, cfg) if best else None
                if vv is not None:
                    tag = (vv.note or "").split(" ", 1)[0]
                    tag = tag.split("=", 1)[1] if "=" in tag else tag
                    fr.checks["vision_verify"] = tag or "confirm"
                    if tag == "contradiction":
                        fr.status = "needs_review"
                        fr.note = "Vision verification contradicted the extracted value; review."
                field_results.append(fr)
            else:
                field_results.append(fr)
            continue
        cands = []
        cands.extend(rule_cands.get(f.id, []))
        if f.id in text_cands:
            cands.append(text_cands[f.id])
        if f.id in vision_cands:
            cands.append(vision_cands[f.id])
        field_results.append(merge_field(f, cands, aligner, pages_by_no))

    if llm_available and cfg.judge_enabled:
        to_judge = [
            r for r in field_results
            if r.status == "needs_review" and sum(1 for c in r.candidates if c.value and c.status == "present") >= 2
        ][:6]
        if to_judge:
            store.add_event(job_id, "verifying", f"Adjudicating {len(to_judge)} ambiguous attributes")
        for idx, fr in enumerate(to_judge):
            f = FIELD_BY_ID[fr.field_id]
            ranked = rank_pages(pages, f, top_k=3)
            excerpt = excerpt_text(pages, sorted(h.page.number for h in ranked), char_budget=9000)
            jc = judge_field(client, f, fr.candidates, excerpt, docmap=structure)
            pct = 80 + 14 * ((idx + 1) / max(1, len(to_judge)))
            store.update_job(job_id, status="running", stage="verifying", progress=round(min(pct, 94), 1),
                             message=f"Adjudicating {idx + 1}/{len(to_judge)}")
            if not jc:
                continue
            all_c = fr.candidates + [jc]
            new_fr = merge_field(
                f, all_c, aligner, pages_by_no,
                window_text_by_id=window_text_by_id or None,
                languages=doc_languages if cfg.v3_hybrid_enabled else None,
            )
            idx2 = next(i for i, x in enumerate(field_results) if x.field_id == f.id)
            field_results[idx2] = new_fr

    if v3_logs:
        try:
            (doc_dir / "passlog.json").write_text(json.dumps(v3_logs, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    summary = {
        "present": sum(1 for r in field_results if r.status == "present"),
        "needs_review": sum(1 for r in field_results if r.status == "needs_review"),
        "not_found": sum(1 for r in field_results if r.status == "not_found"),
        "error": sum(1 for r in field_results if r.status == "error"),
    }
    result = ExtractionResult(
        doc_id=doc_id,
        filename=filename,
        page_count=canonical.meta.page_count,
        pipeline_version=cfg.pipeline_version,
        prompt_version=cfg.prompt_version,
        model_info=model_info,
        fields=field_results,
        summary=summary,
        warnings=canonical.meta.warnings,
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    store.save_result(doc_id, result.model_dump())
    progress(100, "done", "Extraction complete")
    store.update_job(job_id, status="done", stage="done", progress=100, message="Extraction complete", error="")
    store.add_event(job_id, "done", f"Completed: {summary}", data=summary)
    store.update_document(doc_id, status="done")


def remerge_after_edit(doc_id: str, field_id: str) -> None:
    """Re-run grounding/verification for one field after a human edit."""
    cfg = get_settings()
    store = get_store()
    result = store.get_result(doc_id)
    doc = store.get_document(doc_id)
    if not result or not doc:
        return
    canon_path = cfg.doc_dir(doc_id) / "canonical.json"
    if not canon_path.exists():
        return
    canonical = CanonicalDocument.model_validate_json(canon_path.read_text(encoding="utf-8"))
    pages = canonical.pages
    aligner = Aligner(pages)
    f = FIELD_BY_ID.get(field_id)
    if not f:
        return
    for i, fr in enumerate(result.get("fields", [])):
        if fr.get("field_id") != field_id:
            continue
        cands = [Candidate.model_validate(c) for c in fr.get("candidates", [])]
        human = [c for c in cands if c.source == "human"]
        if human:
            cands = human + [c for c in cands if c.source != "human"]
        new_fr = merge_field(f, cands, aligner, {p.number: p for p in pages})
        if human:
            last = human[-1]
            new_fr.value = last.value or None
            new_fr.normalized_value = (
                re.sub(r"\s+", " ", last.value).strip().lower() if last.value else None
            )
            new_fr.status = "present" if last.value else "not_found"
            new_fr.confidence = 1.0 if last.value else new_fr.confidence
            new_fr.evidence = list(last.quotes)
        result["fields"][i] = new_fr.model_dump()
        break
    result["summary"] = {
        "present": sum(1 for r in result["fields"] if r.get("status") == "present"),
        "needs_review": sum(1 for r in result["fields"] if r.get("status") == "needs_review"),
        "not_found": sum(1 for r in result["fields"] if r.get("status") == "not_found"),
        "error": sum(1 for r in result["fields"] if r.get("status") == "error"),
    }
    store.save_result(doc_id, result)
