from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse

from .align import Aligner
from .config import get_settings, settings_are_env_only
from .fields import FIELD_BY_ID, FIELDS
from .layout import structure_available
from .llm import OllamaClient
from .models import CanonicalDocument, EditRequest
from .ocr import paddle_available
from .pipeline import sha256_file, submit
from .render import ensure_page_webp, ensure_thumb, expire_renders
from .security import validate_upload
from .storage import get_store, utcnow

router = APIRouter(prefix="/api")


def _doc_or_404(doc_id: str) -> dict:
    doc = get_store().get_document(doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


def _safe_filename(name: str) -> str:
    base = Path(name or "upload.pdf").name
    base = re.sub(r"[^A-Za-z0-9._ ()\-]", "_", base).strip() or "upload.pdf"
    return base[:180]


def _save_upload(upload: UploadFile, dest: Path) -> int:
    cfg = get_settings()
    limit = cfg.max_upload_mb * 1024 * 1024
    size = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as out:
        while True:
            chunk = upload.file.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"File exceeds {cfg.max_upload_mb} MB")
            out.write(chunk)
    return size


@router.get("/health")
def health() -> dict:
    cfg = get_settings()
    client = OllamaClient()
    oh = client.health()
    store = get_store()
    try:
        usage = shutil.disk_usage(cfg.data_dir)
        free_gb = round(usage.free / (1024 ** 3), 1)
    except Exception:
        free_gb = -1
    return {
        "status": "ok" if oh.get("reachable") and settings_are_env_only() else "degraded",
        "version": cfg.pipeline_version,
        "env_only_models": settings_are_env_only(),
        "data_dir": str(cfg.data_dir),
        "disk_free_gb": free_gb,
        "ollama": {"reachable": oh.get("reachable", False), "base_url": cfg.ollama_base_url,
                   "llm": cfg.llm_model, "vlm": cfg.vlm_model,
                   "llm_present": client.has_model(cfg.llm_model) if oh.get("reachable") else False,
                   "vlm_present": client.has_model(cfg.vlm_model) if oh.get("reachable") else False},
        "ocr": {"engine": cfg.ocr_engine, "available": paddle_available(),
                "det": cfg.ocr_det_model, "rec": cfg.ocr_rec_model, "rec_hi": cfg.ocr_rec_model_hi,
                "layout": cfg.layout_engine, "layout_available": structure_available()},
        "retrieval": {"mode": cfg.retrieval_mode, "embedding_provider": cfg.embedding_provider,
                      "rerank": cfg.rerank_enabled, "top_k": cfg.top_k_chunks},
        "context": {"llm": cfg.llm_num_ctx, "vlm": cfg.vlm_num_ctx},
        "stats": store.stats(),
        "time": utcnow(),
    }


@router.get("/fields")
def fields() -> list[dict]:
    return [
        {"id": f.id, "label": f.label, "group": f.group, "description": f.description}
        for f in FIELDS
    ]


@router.get("/stats")
def stats() -> dict:
    return get_store().stats()


@router.post("/documents")
def upload_documents(files: list[UploadFile] = File(...)) -> dict:
    cfg = get_settings()
    store = get_store()
    created = []
    duplicates = []
    errors = []
    for upload in files:
        name = _safe_filename(upload.filename or "upload.pdf")
        suffix = Path(name).suffix.lower()
        if suffix not in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}:
            errors.append({"filename": name, "error": "Unsupported file type (PDF or image required)"})
            continue
        tmp_dir = Path(tempfile.mkdtemp(prefix="cz-upload-"))
        tmp = tmp_dir / name
        try:
            size = _save_upload(upload, tmp)
            invalid = validate_upload(tmp, suffix)
            if invalid:
                errors.append({"filename": name, "error": invalid})
                shutil.rmtree(tmp_dir, ignore_errors=True)
                continue
            sha = sha256_file(tmp)
            existing = store.find_by_sha(sha)
            if existing:
                duplicates.append({"filename": name, "document_id": existing["id"],
                                   "job": store.latest_job_for_doc(existing["id"])})
                shutil.rmtree(tmp_dir, ignore_errors=True)
                continue
            doc_id = store.create_document(name, tmp, size, sha)
            final_dir = cfg.doc_dir(doc_id)
            final_dir.mkdir(parents=True, exist_ok=True)
            final = final_dir / f"original{suffix}"
            shutil.move(str(tmp), str(final))
            store.update_document(doc_id, original_path=str(final))
            job_id = store.create_job(doc_id)
            submit(job_id)
            created.append({"document_id": doc_id, "job_id": job_id, "filename": name})
        except HTTPException as exc:
            errors.append({"filename": name, "error": exc.detail})
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception as exc:
            errors.append({"filename": name, "error": str(exc)})
            shutil.rmtree(tmp_dir, ignore_errors=True)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return {"created": created, "duplicates": duplicates, "errors": errors}


@router.get("/documents")
def list_documents(limit: int = Query(200, ge=1, le=1000)) -> list[dict]:
    store = get_store()
    out = []
    for d in store.list_documents(limit):
        out.append({
            "id": d["id"], "filename": d["filename"], "page_count": d["page_count"],
            "kind": d["kind"], "status": d["status"], "created_at": d["created_at"],
            "size_bytes": d["size_bytes"], "job": d.get("job"),
        })
    return out


@router.get("/documents/{doc_id}")
def get_document(doc_id: str) -> dict:
    doc = _doc_or_404(doc_id)
    result = get_store().get_result(doc_id)
    doc.pop("original_path", None)
    doc["has_result"] = bool(result)
    doc["job"] = get_store().latest_job_for_doc(doc_id)
    doc["summary"] = (result or {}).get("summary")
    return doc


@router.get("/documents/{doc_id}/result")
def get_result(doc_id: str) -> dict:
    _doc_or_404(doc_id)
    result = get_store().get_result(doc_id)
    if not result:
        raise HTTPException(404, "Result not ready")
    return result


@router.get("/documents/{doc_id}/audits")
def get_audits(doc_id: str) -> list[dict]:
    _doc_or_404(doc_id)
    return get_store().list_audits(doc_id)


@router.get("/documents/{doc_id}/pages/{page_no}")
def get_page_image(doc_id: str, page_no: int, thumb: bool = False):
    cfg = get_settings()
    doc = _doc_or_404(doc_id)
    if page_no < 1 or page_no > (doc.get("page_count") or 1):
        raise HTTPException(404, "Page out of range")
    pdf = Path(doc["original_path"])
    if not pdf.exists():
        raise HTTPException(404, "Original file is no longer available")
    try:
        path = ensure_thumb(cfg.doc_dir(doc_id), pdf, page_no) if thumb else ensure_page_webp(cfg.doc_dir(doc_id), pdf, page_no)
    except Exception as exc:
        raise HTTPException(500, f"Could not render page: {exc}") from exc
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/documents/{doc_id}/pages/{page_no}/info")
def get_page_info(doc_id: str, page_no: int) -> dict:
    cfg = get_settings()
    doc = _doc_or_404(doc_id)
    canon = cfg.doc_dir(doc_id) / "canonical.json"
    if not canon.exists():
        raise HTTPException(404, "Canonical document not available")
    c = CanonicalDocument.model_validate_json(canon.read_text(encoding="utf-8"))
    pg = next((p for p in c.pages if p.number == page_no), None)
    if not pg:
        raise HTTPException(404, "Page not found")
    return {"number": pg.number, "width": pg.width, "height": pg.height,
            "has_text": pg.has_text, "ocr_used": pg.ocr_used, "tables": len(pg.tables)}


@router.get("/documents/{doc_id}/docmap")
def get_docmap(doc_id: str) -> dict:
    cfg = get_settings()
    _doc_or_404(doc_id)
    path = cfg.doc_dir(doc_id) / "docmap.json"
    if not path.exists():
        raise HTTPException(404, "Document map not available")
    return json.loads(path.read_text(encoding="utf-8"))


@router.patch("/documents/{doc_id}/fields/{field_id}")
def edit_field(doc_id: str, field_id: str, body: EditRequest) -> dict:
    cfg = get_settings()
    store = get_store()
    _doc_or_404(doc_id)
    if field_id not in FIELD_BY_ID:
        raise HTTPException(404, "Unknown field")
    result = store.get_result(doc_id)
    if not result:
        raise HTTPException(409, "Result not ready")
    idx = next((i for i, f in enumerate(result.get("fields", [])) if f.get("field_id") == field_id), None)
    if idx is None:
        raise HTTPException(404, "Field not in result")
    fr = result["fields"][idx]
    old_value, old_status = fr.get("value"), fr.get("status")
    new_value = body.value if body.value is not None else fr.get("value")
    new_status = body.status or ("present" if body.accept else fr.get("status"))
    if body.accept:
        new_status = "present"
    fr["value"] = new_value
    fr["status"] = new_status
    fr["confidence"] = 1.0 if body.accept else fr.get("confidence", 0.5)
    fr["note"] = body.note or ("Accepted by reviewer" if body.accept else "Edited by reviewer")
    if new_value:
        fr["normalized_value"] = re.sub(r"\s+", " ", str(new_value)).strip().lower()
        ev = None
        canon = cfg.doc_dir(doc_id) / "canonical.json"
        if canon.exists():
            try:
                c = CanonicalDocument.model_validate_json(canon.read_text(encoding="utf-8"))
                ev = Aligner(c.pages).locate(str(new_value), None, min_score=88)
            except Exception:
                ev = None
        if ev:
            fr["evidence"] = [ev.model_dump()]
        elif not fr.get("evidence"):
            fr["evidence"] = []
    fr.setdefault("candidates", []).append({
        "source": "human", "value": new_value or "", "quotes": fr.get("evidence", []),
        "confidence": 1.0, "status": "present" if new_value else "not_found",
        "note": body.note or "reviewer edit",
    })
    try:
        from .pipeline import remerge_after_edit

        remerge_after_edit(doc_id, field_id)
        refreshed = store.get_result(doc_id)
        if refreshed:
            result = refreshed
            fr = next((f for f in result.get("fields", []) if f.get("field_id") == field_id), fr)
    except Exception:
        pass
    result["summary"] = {
        "present": sum(1 for r in result["fields"] if r.get("status") == "present"),
        "needs_review": sum(1 for r in result["fields"] if r.get("status") == "needs_review"),
        "not_found": sum(1 for r in result["fields"] if r.get("status") == "not_found"),
        "error": sum(1 for r in result["fields"] if r.get("status") == "error"),
    }
    store.save_result(doc_id, result)
    store.add_audit(doc_id, field_id, old_value, new_value, old_status, new_status, body.actor, body.note)
    return {"field": fr, "summary": result["summary"], "audits": store.list_audits(doc_id)[:10]}


@router.get("/documents/{doc_id}/export")
def export_result(doc_id: str, format: str = Query("json", pattern="^(json|csv)$")):
    doc = _doc_or_404(doc_id)
    result = get_store().get_result(doc_id)
    if not result:
        raise HTTPException(404, "Result not ready")
    if format == "json":
        import json as _json

        data = _json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")
        return Response(data, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{doc_id}.json"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["document", "document_id", "field_id", "label", "group", "value", "status",
                "confidence", "page", "quote", "note"])
    for f in result.get("fields", []):
        ev = (f.get("evidence") or [{}])[0]
        w.writerow([doc["filename"], doc_id, f.get("field_id"), f.get("label"), f.get("group"),
                    f.get("value") or "", f.get("status"), f.get("confidence"),
                    ev.get("page", ""), ev.get("quote", ""), f.get("note", "")])
    data = buf.getvalue().encode("utf-8-sig")
    return StreamingResponse(io.BytesIO(data), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{doc_id}.csv"'})


@router.post("/documents/{doc_id}/retry")
def retry_document(doc_id: str) -> dict:
    _doc_or_404(doc_id)
    job_id = get_store().create_job(doc_id)
    submit(job_id)
    return {"job_id": job_id, "status": "queued"}


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str) -> dict:
    cfg = get_settings()
    _doc_or_404(doc_id)
    store = get_store()
    store.delete_document(doc_id)
    target = cfg.doc_dir(doc_id).resolve()
    root = cfg.docs_dir.resolve()
    if root in target.parents:
        shutil.rmtree(target, ignore_errors=True)
    return {"deleted": doc_id}


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = get_store().get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@router.get("/jobs")
def list_jobs(limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    return get_store().list_jobs(limit)


@router.get("/jobs/{job_id}/events")
def job_events(job_id: str, after: int = 0) -> dict:
    if not get_store().get_job(job_id):
        raise HTTPException(404, "Job not found")
    return {"events": get_store().list_events(job_id, after_id=after)}


@router.get("/jobs/{job_id}/events/stream")
async def job_events_stream(job_id: str, request: Request, after: int = 0):
    store = get_store()
    if not store.get_job(job_id):
        raise HTTPException(404, "Job not found")

    async def events():
        last = after
        while True:
            if await request.is_disconnected():
                break
            job = store.get_job(job_id)
            rows = store.list_events(job_id, after_id=last)
            for row in rows:
                last = int(row["id"])
                payload = {"event": row, "job": job}
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            if not rows:
                yield ": keepalive\n\n"
            if job and job.get("status") in ("done", "failed") and not rows:
                break
            await asyncio.sleep(1)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/retention/sweep")
def retention_sweep() -> dict:
    cfg = get_settings()
    store = get_store()
    removed = 0
    for d in store.list_documents(1000):
        removed += expire_renders(cfg.doc_dir(d["id"]), cfg.render_cache_ttl_hours)
    return {"removed_renders": removed}
