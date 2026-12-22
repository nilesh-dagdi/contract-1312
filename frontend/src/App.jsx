import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, statusLabel } from "./api.js";

const GROUP_LABELS = {
  core: "Core terms",
  deal: "Commercial terms",
  rights: "Rights",
  restrictions: "Restrictions",
};

const GROUP_ORDER = ["core", "deal", "rights", "restrictions"];

function statusClass(status) {
  if (status === "present" || status === "done") return "ok";
  if (status === "needs_review" || status === "running" || status === "queued") return "warn";
  if (status === "error" || status === "failed") return "bad";
  return "muted";
}

function pct(v) {
  return `${Math.round((Number(v) || 0) * 100)}%`;
}

function timeAgo(iso) {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const s = Math.max(1, Math.round((Date.now() - t) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

function StatusChip({ status }) {
  return <span className={`chip ${statusClass(status)}`}>{statusLabel(status)}</span>;
}

function PageViewer({ doc, page, setPage, evidence, zoom, setZoom, loading }) {
  const boxes = useMemo(() => {
    return (evidence || [])
      .filter((e) => e.page === page && Array.isArray(e.bbox) && e.bbox[2] > e.bbox[0] && e.bbox[3] > e.bbox[1])
      .slice(0, 6);
  }, [evidence, page]);
  const total = doc?.page_count || 0;
  return (
    <div className="viewer">
      <div className="viewer-toolbar">
        <button className="ghost" onClick={() => setPage(Math.max(1, page - 1))} disabled={page <= 1}>
          Prev
        </button>
        <span className="pagecount">
          Page <input
            className="pageinput"
            type="number"
            min="1"
            max={total || 1}
            value={page}
            onChange={(e) => setPage(Math.min(total || 1, Math.max(1, Number(e.target.value) || 1)))}
          />{" "}
          / {total || "?"}
        </span>
        <button className="ghost" onClick={() => setPage(Math.min(total || 1, page + 1))} disabled={page >= total}>
          Next
        </button>
        <div className="spacer" />
        <button className="ghost" onClick={() => setZoom(Math.max(0.6, zoom - 0.15))}>-</button>
        <span className="zoom">{Math.round(zoom * 100)}%</span>
        <button className="ghost" onClick={() => setZoom(Math.min(2.4, zoom + 0.15))}>+</button>
        {doc && (
          <a className="ghost link" href={api.exportUrl(doc.id, "json")} target="_blank" rel="noreferrer">
            JSON
          </a>
        )}
      </div>
      <div className="page-scroll">
        {!doc ? (
          <div className="empty">Select a document.</div>
        ) : (
          <div className="page-stage" style={{ width: `${zoom * 100}%` }}>
            <img
              key={`${doc.id}-${page}`}
              src={api.pageUrl(doc.id, page)}
              alt={`Page ${page}`}
              className="pageimg"
              draggable="false"
            />
            {boxes.map((e, i) => (
              <div
                key={i}
                className="evbox"
                title={e.quote || ""}
                style={{
                  left: `${e.bbox[0] * 100}%`,
                  top: `${e.bbox[1] * 100}%`,
                  width: `${(e.bbox[2] - e.bbox[0]) * 100}%`,
                  height: `${(e.bbox[3] - e.bbox[1]) * 100}%`,
                }}
              />
            ))}
            {loading && <div className="loadingbar" />}
          </div>
        )}
      </div>
    </div>
  );
}

function FieldCard({ field, selected, onSelect, onSave, busy }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(field.value || "");
  useEffect(() => {
    setDraft(field.value || "");
    setEditing(false);
  }, [field.field_id, field.value]);

  const save = async (accept) => {
    setEditing(false);
    await onSave(field.field_id, draft, accept);
  };

  return (
    <div
      className={`card ${selected ? "selected" : ""} ${statusClass(field.status)}`}
      onClick={() => onSelect(field)}
    >
      <div className="card-head">
        <div className="card-title">{field.label}</div>
        <StatusChip status={field.status} />
      </div>
      {editing ? (
        <div className="editarea" onClick={(e) => e.stopPropagation()}>
          <textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={3} />
          <div className="row gap">
            <button className="primary" disabled={busy || !draft.trim()} onClick={() => save(true)}>Accept</button>
            <button className="ghost" disabled={busy} onClick={() => save(false)}>Save</button>
            <button className="ghost" onClick={() => setEditing(false)}>Cancel</button>
            <div className="spacer" />
            <span className="conf">{pct(field.confidence)}</span>
          </div>
        </div>
      ) : (
        <>
          <div className={`value ${field.value ? "" : "emptyvalue"}`} onClick={(e) => { e.stopPropagation(); setEditing(true); }}>
            {field.value || <span className="dim">No value</span>}
          </div>
          <div className="row gap small">
            <span className="conf">Confidence {pct(field.confidence)}</span>
            {(field.evidence || []).slice(0, 3).map((e, i) => (
              <button
                key={i}
                className="evchip"
                onClick={(ev) => {
                  ev.stopPropagation();
                  onSelect(field, e.page);
                }}
                title={e.quote}
              >
                p.{e.page}
              </button>
            ))}
            <div className="spacer" />
            <button className="ghost tiny" onClick={(e) => { e.stopPropagation(); setEditing(true); }}>
              Edit
            </button>
          </div>
          {field.note && <div className="note">{field.note}</div>}
          <FieldDetails field={field} />
        </>
      )}
    </div>
  );
}

function CheckBadges({ checks }) {
  if (!checks) return null;
  const chips = [];
  const reads = checks.independent_reads;
  if (reads !== undefined && reads !== null) chips.push([`reads ${reads}`, reads < 2 ? "warn" : ""]);
  if (checks.out_of_window) chips.push(["quote out of window", "bad"]);
  if (checks.conflict) chips.push(["conflict", "bad"]);
  if (checks.rules_consistent === false) chips.push(["rules disagree", "warn"]);
  if (checks.keyword_audit && checks.keyword_audit.found) chips.push([`keyword audit p.${(checks.keyword_audit.pages || []).join(",")}`, "warn"]);
  if (checks.vision_verify) chips.push([`vision: ${checks.vision_verify}`, checks.vision_verify === "contradiction" ? "bad" : ""]);
  if (checks.judge_used) chips.push(["judge", ""]);
  if (!chips.length) return null;
  return (
    <div className="check-badges">
      {chips.map(([label, cls], i) => (
        <span key={i} className={cls}>{label}</span>
      ))}
    </div>
  );
}

function FieldDetails({ field }) {
  const cands = (field.candidates || []).filter((c) => c.value || c.status !== "present");
  if (!cands.length && !(field.evidence || []).length) return null;
  return (
    <details className="details" onClick={(e) => e.stopPropagation()}>
      <summary>Sources ({cands.length})</summary>
      <CheckBadges checks={field.checks} />
      {(field.evidence || []).slice(0, 2).map((e, i) => (
        <blockquote key={`ev${i}`}>
          <span className="src">p.{e.page}</span> {e.quote}
        </blockquote>
      ))}
      {cands.map((c, i) => (
        <div key={i} className="cand">
          <span className={`src src-${c.source}`}>{c.source}</span>
          {c.role && c.role !== "base" && c.role !== "value" && <span className="role-badge">{c.role}</span>}
          <span className="cand-value">{c.value || <em>{c.status}</em>}</span>
          <span className="conf">{pct(c.confidence)}</span>
          {c.note && <div className="cand-note">{c.note}</div>}
        </div>
      ))}
    </details>
  );
}

function DocList({ docs, selectedId, onSelect, job }) {
  return (
    <aside className="sidebar">
      <div className="sidebar-head">Documents</div>
      <div className="doclist">
        {docs.length === 0 && <div className="empty smallpad">No documents yet. Upload PDFs to begin.</div>}
        {docs.map((d) => {
          const j = d.id === selectedId ? job || d.job : d.job;
          return (
            <button
              key={d.id}
              className={`docitem ${selectedId === d.id ? "active" : ""}`}
              onClick={() => onSelect(d.id)}
            >
              <div className="docname" title={d.filename}>{d.filename}</div>
              <div className="docmeta">
                <StatusChip status={(j && j.status) || d.status} />
                <span className="dim">{d.page_count ? `${d.page_count}p` : "new"}</span>
                <span className="dim">{timeAgo(d.created_at)}</span>
              </div>
              {j && j.status === "running" && (
                <div className="progress">
                  <div style={{ width: `${Math.max(2, j.progress || 0)}%` }} />
                </div>
              )}
            </button>
          );
        })}
      </div>
    </aside>
  );
}

export default function App() {
  const [docs, setDocs] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [doc, setDoc] = useState(null);
  const [job, setJob] = useState(null);
  const [result, setResult] = useState(null);
  const [health, setHealth] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [selectedField, setSelectedField] = useState(null);
  const [filter, setFilter] = useState("all");
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef(null);
  const jobRef = useRef(null);

  const refreshDocs = useCallback(async () => {
    try {
      const list = await api.listDocuments();
      setDocs(list);
      return list;
    } catch (e) {
      setError(e.message);
      return [];
    }
  }, []);

  const loadHealth = useCallback(async () => {
    try {
      setHealth(await api.health());
    } catch {
      setHealth(null);
    }
  }, []);

  useEffect(() => {
    refreshDocs();
    loadHealth();
    const t = setInterval(loadHealth, 30000);
    return () => clearInterval(t);
  }, [refreshDocs, loadHealth]);

  const selectDoc = useCallback(async (id) => {
    setSelectedId(id);
    setSelectedField(null);
    setPage(1);
    setResult(null);
    setJob(null);
    setError("");
    try {
      let d = await api.getDocument(id);
      setDoc(d);
      setJob(d.job || null);
      if (d.job && (d.job.status === "running" || d.job.status === "queued")) {
        jobRef.current = d.job;
      }
      if (d.has_result) {
        const r = await api.getResult(id);
        setResult(r);
        const first = r.fields.find((f) => f.status === "needs_review") || r.fields.find((f) => f.status === "present") || r.fields[0];
        setSelectedField(first?.field_id || null);
        setPage(first?.evidence?.[0]?.page || 1);
      }
    } catch (e) {
      setError(e.message);
    }
  }, []);

  const pollJob = useCallback(async (jobId) => {
    try {
      const j = await api.getJob(jobId);
      setJob(j);
      if (j.status === "done" || j.status === "failed") {
        jobRef.current = null;
        const d = await api.getDocument(selectedId);
        setDoc(d);
        if (j.status === "done") {
          const r = await api.getResult(selectedId);
          setResult(r);
          const first = r.fields.find((f) => f.status === "needs_review") || r.fields.find((f) => f.status === "present") || r.fields[0];
          setSelectedField((prev) => prev || first?.field_id || null);
        }
        refreshDocs();
      }
    } catch (e) {
      setError(e.message);
    }
  }, [selectedId, refreshDocs]);

  useEffect(() => {
    if (!jobRef.current || !selectedId) return undefined;
    const id = jobRef.current.id;
    if (job?.status === "done" || job?.status === "failed") return undefined;
    const t = setInterval(() => pollJob(id), 1600);
    return () => clearInterval(t);
  }, [selectedId, job?.status, pollJob]);

  // re-arm polling when a new job appears on the selected doc
  useEffect(() => {
    if (job && (job.status === "running" || job.status === "queued")) {
      jobRef.current = job;
    }
  }, [job]);

  useEffect(() => {
    if (!selectedId || !job || typeof window === "undefined" || typeof window.EventSource === "undefined") {
      return undefined;
    }
    if (job.status !== "running" && job.status !== "queued") return undefined;
    const es = new EventSource(api.eventsUrl(job.id));
    es.onmessage = (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        if (payload.job) setJob(payload.job);
        if (payload.job && (payload.job.status === "done" || payload.job.status === "failed")) {
          es.close();
          pollJob(job.id);
        }
      } catch {
        return;
      }
    };
    es.onerror = () => es.close();
    return () => es.close();
  }, [selectedId, job?.id, job?.status, pollJob]);

  const upload = async (files) => {
    if (!files || files.length === 0) return;
    setUploading(true);
    setError("");
    setNotice("");
    try {
      const res = await api.upload(files);
      const parts = [];
      if (res.created?.length) parts.push(`${res.created.length} queued`);
      if (res.duplicates?.length) parts.push(`${res.duplicates.length} duplicate`);
      if (res.errors?.length) parts.push(`${res.errors.length} rejected`);
      setNotice(parts.join(", ") || "Nothing uploaded");
      if (res.errors?.length) setError(res.errors.map((e) => `${e.filename}: ${e.error}`).join("; "));
      const list = await refreshDocs();
      const next = res.created?.[0]?.document_id || res.duplicates?.[0]?.document_id;
      if (next) {
        const d = list.find((x) => x.id === next);
        if (d?.job) jobRef.current = d.job;
        await selectDoc(next);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const onSaveField = async (fieldId, value, accept) => {
    if (!result) return;
    setBusy(true);
    try {
      const res = await api.editField(result.doc_id, fieldId, {
        value,
        accept,
        status: accept ? "present" : value ? "present" : "not_found",
        note: accept ? "Accepted by reviewer" : "Edited by reviewer",
      });
      setResult((prev) => ({
        ...prev,
        fields: prev.fields.map((f) => (f.field_id === fieldId ? res.field : f)),
        summary: res.summary,
      }));
      setNotice(accept ? "Accepted" : "Saved");
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const currentField = result?.fields.find((f) => f.field_id === selectedField) || null;

  const groups = useMemo(() => {
    if (!result) return [];
    return GROUP_ORDER.map((g) => ({
      group: g,
      fields: result.fields.filter((f) => f.group === g),
    })).filter((g) => g.fields.length);
  }, [result]);

  const visibleFields = (fields) => {
    if (filter === "review") return fields.filter((f) => f.status === "needs_review");
    if (filter === "found") return fields.filter((f) => f.status === "present");
    if (filter === "missing") return fields.filter((f) => f.status === "not_found" || f.status === "error");
    return fields;
  };

  const counts = result?.summary || {};
  const pending = !!(job && (job.status === "running" || job.status === "queued"));

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">CZ</span>
          <div>
            <div className="brandname">Contractzee 1308</div>
            <div className="brandsub">On-prem contract attribute extraction</div>
          </div>
        </div>
        <div className="health">
          {health ? (
            <>
              <span className={`dot ${health.ollama?.reachable ? "ok" : "bad"}`} />
              <span className="dim">Ollama {health.ollama?.reachable ? "ready" : "offline"}</span>
              <span className="dim">{health.ollama?.llm}</span>
              <span className="dim">{health.ollama?.vlm}</span>
              <span className={`dot ${health.ocr?.available ? "ok" : "warn"}`} />
              <span className="dim">OCR {health.ocr?.available ? "ready" : "missing"}</span>
            </>
          ) : (
            <span className="dim">health unavailable</span>
          )}
        </div>
      </header>

      {(error || notice) && (
        <div className={`banner ${error ? "bad" : ""}`}>
          <span>{error || notice}</span>
          <button className="ghost tiny" onClick={() => { setError(""); setNotice(""); }}>Dismiss</button>
        </div>
      )}

      <div className="layout">
        <div className="left">
          <div
            className={`upload ${dragging ? "drag" : ""}`}
            onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => { e.preventDefault(); setDragging(false); upload(Array.from(e.dataTransfer.files)); }}
            onClick={() => fileRef.current?.click()}
          >
            <input
              ref={fileRef}
              type="file"
              multiple
              accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp"
              hidden
              onChange={(e) => upload(Array.from(e.target.files || []))}
            />
            <div className="upload-title">{uploading ? "Uploading..." : "Drop contracts here"}</div>
            <div className="dim">PDFs or page images, up to 100 MB each</div>
          </div>
          <DocList docs={docs} selectedId={selectedId} onSelect={selectDoc} job={job} />
        </div>

        <main className="main">
          {!doc ? (
            <div className="empty">
              <div className="empty-title">Upload a contract to begin</div>
              <div className="dim">Evidence-grounded extraction of the 14 required attributes.</div>
            </div>
          ) : (
            <>
              <div className="docbar">
                <div>
                  <div className="doctitle" title={doc.filename}>{doc.filename}</div>
                  <div className="docsub">
                    {doc.page_count || "?"} pages · {doc.kind} · {doc.size_bytes ? `${Math.round(doc.size_bytes / 1024)} KB` : ""}
                    {doc.meta?.languages?.length ? ` · ${doc.meta.languages.join("/")}` : ""}
                  </div>
                </div>
                <div className="row gap">
                  <StatusChip status={job?.status || doc.status} />
                  {result && (
                    <>
                      <span className="chip ok">{counts.present || 0} extracted</span>
                      <span className="chip warn">{counts.needs_review || 0} review</span>
                      <span className="chip muted">{counts.not_found || 0} missing</span>
                    </>
                  )}
                  <button className="ghost" onClick={() => window.open(api.exportUrl(doc.id, "csv"), "_blank")}>CSV</button>
                  <button className="ghost" onClick={() => window.open(api.exportUrl(doc.id, "json"), "_blank")}>JSON</button>
                  <button
                    className="ghost"
                    onClick={async () => {
                      if (!confirm("Delete this document and its result?")) return;
                      await api.remove(doc.id);
                      setDoc(null); setResult(null); setSelectedId(null); setJob(null);
                      refreshDocs();
                    }}
                  >
                    Delete
                  </button>
                </div>
              </div>

              {pending && (
                <div className="jobbar">
                  <div className="progress big"><div style={{ width: `${Math.max(2, job.progress || 0)}%` }} /></div>
                  <span className="dim">{job.stage}: {job.message}</span>
                  <div className="spacer" />
                  <span className="dim">{Math.round(job.progress || 0)}%</span>
                </div>
              )}
              {job?.status === "failed" && (
                <div className="banner bad">
                  <span>{job.error || "Processing failed"}</span>
                  <button className="ghost tiny" onClick={async () => { const r = await api.retry(doc.id); jobRef.current = { id: r.job_id, status: "queued" }; setJob({ ...r, id: r.job_id }); }}>
                    Retry
                  </button>
                </div>
              )}

              <div className="workspace">
                <PageViewer
                  doc={doc}
                  page={page}
                  setPage={setPage}
                  evidence={currentField?.evidence}
                  zoom={zoom}
                  setZoom={setZoom}
                  loading={pending}
                />
                <section className="results">
                  {!result ? (
                    <div className="empty smallpad">{pending ? "Extracting attributes..." : "No result yet."}</div>
                  ) : (
                    <>
                      <div className="filters">
                        {[
                          ["all", `All ${result.fields.length}`],
                          ["review", `Review ${counts.needs_review || 0}`],
                          ["found", `Extracted ${counts.present || 0}`],
                          ["missing", `Missing ${(counts.not_found || 0) + (counts.error || 0)}`],
                        ].map(([k, label]) => (
                          <button key={k} className={`tab ${filter === k ? "active" : ""}`} onClick={() => setFilter(k)}>
                            {label}
                          </button>
                        ))}
                      </div>
                      {groups.map(({ group, fields }) => {
                        const vis = visibleFields(fields);
                        if (!vis.length) return null;
                        return (
                          <div key={group} className="group">
                            <div className="grouphead">{GROUP_LABELS[group]}</div>
                            {vis.map((f) => (
                              <FieldCard
                                key={f.field_id}
                                field={f}
                                selected={f.field_id === selectedField}
                                busy={busy}
                                onSelect={(field, pageHint) => {
                                  setSelectedField(field.field_id);
                                  const target = pageHint || field.evidence?.[0]?.page;
                                  if (target) setPage(target);
                                }}
                                onSave={onSaveField}
                              />
                            ))}
                          </div>
                        );
                      })}
                    </>
                  )}
                </section>
              </div>
            </>
          )}
        </main>
      </div>
    </div>
  );
}
