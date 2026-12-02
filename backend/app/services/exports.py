"""PDF / Excel / original-audio exports honouring combined Recall filters."""
from __future__ import annotations

import csv
import io
import json
import logging
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from sqlalchemy import select

from .. import settings_store
from ..config import config
from ..db import session_scope, utcnow
from ..models import ExportJob, Talkgroup, Transmission
from . import search

log = logging.getLogger("open_p25.exports")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="export")
MAX_ROWS = 50000
KINDS = {"pdf", "xlsx", "audio", "bundle"}


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(settings_store.get("app.timezone") or "UTC")
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def _local(dt: datetime | None, tz: ZoneInfo) -> str:
    if dt is None:
        return ""
    return dt.replace(tzinfo=timezone.utc).astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")


def _dur(ms: int | None) -> str:
    return "" if ms is None else f"{ms / 1000:.1f}s"


def row_dict(tx: Transmission, groups: list[dict], paging: list[dict], tz: ZoneInfo) -> dict[str, Any]:
    orig = tx.original_audio
    return {
        "id": tx.id,
        "timestamp_local": _local(tx.started_at, tz),
        "timestamp_utc": tx.started_at.isoformat() + "Z",
        "system": tx.system.name or tx.system.source_label or tx.system.source_system_id,
        "system_source_id": tx.system.source_system_id,
        "talkgroup_id": tx.source_tgid,
        "talkgroup_name": tx.talkgroup.display_name,
        "category": tx.talkgroup.category.name if tx.talkgroup.category else "",
        "radio_id": tx.source_radio_id if tx.source_radio_id else "",
        "radio_alias": (tx.radio.alias if tx.radio and tx.radio.alias else ""),
        "talker_alias": tx.talker_alias or "",
        "duration_seconds": round(tx.duration_ms / 1000, 2) if tx.duration_ms is not None else "",
        "transcript": tx.transcript.text if tx.transcript else "",
        "transcript_corrected": "yes" if tx.transcript and tx.transcript.corrected_at else "",
        "frequency_hz": tx.frequency_hz or "",
        "patches": tx.patches if tx.patches and tx.patches != "[]" else "",
        "source": tx.source_instance or "",
        "recording_file": Path(orig.path).name if orig else "",
        "recording_original_name": (orig.original_filename or "") if orig else "",
        "recording_sha256": orig.sha256 if orig else "",
        "two_tone": "; ".join(
            f"{p['definition'] or 'Unknown'} ({p['tone_a_hz']}/{p['tone_b_hz']} Hz)" for p in paging
        ),
        "groups": "; ".join(g["title"] for g in groups),
        "addresses": "; ".join(g["address"] for g in groups if g.get("address")),
        "case_numbers": "; ".join(g["case_number"] for g in groups if g.get("case_number")),
        "protected": "yes" if tx.protected else "",
    }


XLSX_COLUMNS = [
    ("id", "Transmission ID"),
    ("timestamp_local", "Timestamp (local)"),
    ("timestamp_utc", "Timestamp (UTC)"),
    ("system", "System"),
    ("system_source_id", "System Source ID"),
    ("talkgroup_id", "Talkgroup ID"),
    ("talkgroup_name", "Talkgroup Name"),
    ("category", "Category"),
    ("radio_id", "Radio ID"),
    ("radio_alias", "Radio Alias"),
    ("talker_alias", "Talker Alias (source)"),
    ("duration_seconds", "Duration (s)"),
    ("transcript", "Transcript"),
    ("transcript_corrected", "Transcript Corrected"),
    ("two_tone", "Two-Tone Detections"),
    ("groups", "Traffic Group"),
    ("addresses", "Address"),
    ("case_numbers", "Case Number"),
    ("frequency_hz", "Frequency (Hz)"),
    ("patches", "Patches"),
    ("source", "Source"),
    ("recording_file", "Recording File"),
    ("recording_original_name", "Original Upload Name"),
    ("recording_sha256", "Recording SHA-256"),
    ("protected", "Protected"),
]


def describe_filters(f: search.Filters, tz: ZoneInfo) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    with session_scope() as db:
        if f.start:
            out.append(("From", _local(f.start, tz)))
        if f.end:
            out.append(("To", _local(f.end, tz)))
        if f.talkgroup_ids:
            tgs = db.scalars(select(Talkgroup).where(Talkgroup.id.in_(f.talkgroup_ids))).unique().all()
            out.append(("Talkgroups", ", ".join(f"{t.display_name} ({t.tgid})" for t in tgs)))
        if f.radio:
            out.append(("Radio", f.radio))
        if f.radio_ids:
            out.append(("Radio IDs", ", ".join(map(str, f.radio_ids))))
        if f.q:
            out.append(("Transcript contains", f.q))
        if f.paging:
            out.append(("Two-tone", "Only transmissions with paging events"))
        if f.group_id:
            out.append(("Traffic group", f"#{f.group_id}"))
        if f.case_number:
            out.append(("Case number", f.case_number))
        if f.transmission_ids:
            out.append(("Selected transmissions", str(len(f.transmission_ids))))
    if not out:
        out.append(("Filters", "None (all permitted transmissions)"))
    out.append(("Time zone", str(tz)))
    return out


def _collect(f: search.Filters, allowed: set[int] | None) -> list[dict[str, Any]]:
    tz = _tz()
    rows: list[dict[str, Any]] = []
    with session_scope() as db:
        batch: list[Transmission] = []

        def flush():
            g, p = search.related(db, [t.id for t in batch])
            for t in batch:
                d = row_dict(t, g[t.id], p[t.id], tz)
                d["_path"] = t.original_audio.path if t.original_audio else None
                d["_ctype"] = t.original_audio.content_type if t.original_audio else None
                rows.append(d)
            batch.clear()

        base = search.build_query(f, allowed).order_by(Transmission.started_at.asc(), Transmission.id.asc())
        offset = 0
        while offset < MAX_ROWS:
            chunk = list(db.scalars(base.limit(500).offset(offset)).unique())
            if not chunk:
                break
            batch.extend(chunk)
            flush()
            offset += len(chunk)
    return rows


# ------------------------------------------------------------------ writers
def write_xlsx(rows: list[dict], meta: list[tuple[str, str]], title: str, out: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook(write_only=True)
    info = wb.create_sheet("Report Info")
    info.append(["Report", title])
    info.append(["Generated", datetime.now(_tz()).strftime("%Y-%m-%d %H:%M:%S %Z")])
    info.append(["Rows", len(rows)])
    for k, v in meta:
        info.append([k, v])
    info.append([])
    info.append(["Note", "Blank cells mean the value was not provided by the source."])
    ws = wb.create_sheet("Transmissions")
    from openpyxl.cell import WriteOnlyCell

    header = []
    for _k, label in XLSX_COLUMNS:
        c = WriteOnlyCell(ws, value=label)
        c.font = Font(bold=True)
        header.append(c)
    ws.append(header)
    for r in rows:
        ws.append([_xlsx_safe(r[k]) for k, _ in XLSX_COLUMNS])
    wb.save(out)


def _xlsx_safe(v: Any) -> Any:
    # prevent spreadsheet formula injection from transcripts/aliases
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
        return "'" + v
    return v


def write_pdf(rows: list[dict], meta: list[tuple[str, str]], title: str, app_name: str, out: Path) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    generated = datetime.now(_tz()).strftime("%Y-%m-%d %H:%M %Z")

    class NumberedCanvas(rl_canvas.Canvas):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._states: list[dict] = []

        def showPage(self):  # noqa: N802
            self._states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._states)
            for st in self._states:
                self.__dict__.update(st)
                w, h = self._pagesize
                self.setFont("Helvetica", 8)
                self.setFillColor(colors.HexColor("#444444"))
                self.drawString(0.5 * inch, h - 0.4 * inch, f"{app_name} — {title}")
                self.drawRightString(w - 0.5 * inch, h - 0.4 * inch, f"Generated {generated}")
                self.drawRightString(w - 0.5 * inch, 0.35 * inch, f"Page {self._pageNumber} of {total}")
                self.setStrokeColor(colors.HexColor("#999999"))
                self.line(0.5 * inch, h - 0.45 * inch, w - 0.5 * inch, h - 0.45 * inch)
                super().showPage()
            super().save()

    small = ParagraphStyle("small", fontName="Helvetica", fontSize=7.2, leading=8.6)
    bold = ParagraphStyle("bold", parent=small, fontName="Helvetica-Bold")
    h1 = ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=13, leading=16, spaceAfter=4)
    doc = SimpleDocTemplate(
        str(out), pagesize=landscape(letter), leftMargin=0.5 * inch, rightMargin=0.5 * inch,
        topMargin=0.6 * inch, bottomMargin=0.55 * inch, title=title, author=app_name,
    )
    story: list[Any] = [Paragraph(escape(title), h1)]
    mt = Table(
        [[Paragraph(f"<b>{escape(k)}</b>", small), Paragraph(escape(v), small)] for k, v in meta]
        + [[Paragraph("<b>Transmissions</b>", small), Paragraph(str(len(rows)), small)]],
        colWidths=[1.6 * inch, 8.2 * inch],
        hAlign="LEFT",
    )
    mt.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    story += [mt, Spacer(1, 8)]
    headers = ["Time", "System", "Talkgroup", "Radio", "Dur.", "Transcript", "Two-tone", "Group / Address / Case"]
    data = [[Paragraph(h, bold) for h in headers]]
    for r in rows:
        radio = str(r["radio_id"]) if r["radio_id"] != "" else ""
        if r["radio_alias"]:
            radio = f"{r['radio_alias']} ({radio})"
        grp = " / ".join(x for x in [r["groups"], r["addresses"], r["case_numbers"]] if x)
        data.append(
            [
                Paragraph(escape(r["timestamp_local"]), small),
                Paragraph(escape(str(r["system"])), small),
                Paragraph(escape(f"{r['talkgroup_name']} ({r['talkgroup_id']})"), small),
                Paragraph(escape(radio), small),
                Paragraph(escape(str(r["duration_seconds"])), small),
                Paragraph(escape(r["transcript"]) + (" <i>(corrected)</i>" if r["transcript_corrected"] else ""), small),
                Paragraph(escape(r["two_tone"]), small),
                Paragraph(escape(grp), small),
            ]
        )
    widths = [1.05, 0.8, 1.25, 1.15, 0.45, 3.2, 1.0, 1.1]
    t = LongTable(data, colWidths=[w * inch for w in widths], repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e4e7eb")),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#9aa1a9")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f7f8")]),
            ]
        )
    )
    story.append(t)
    if not rows:
        story.append(Paragraph("No transmissions matched the selected criteria.", small))
    doc.build(story, canvasmaker=NumberedCanvas)


def _audio_name(r: dict) -> str:
    ext = Path(r["_path"]).suffix if r.get("_path") else ""
    ts = r["timestamp_utc"].replace(":", "").replace("-", "")[:15]
    return f"audio/{ts}_TG{r['talkgroup_id']}_R{r['radio_id'] or 'unknown'}_{r['id']}{ext}"


def write_audio_zip(zf: zipfile.ZipFile, rows: list[dict]) -> list[str]:
    missing = []
    manifest_rows = []
    for r in rows:
        if not r.get("_path"):
            missing.append(str(r["id"]))
            continue
        name = _audio_name(r)
        try:
            # stored without recompression: byte-identical to the original
            zf.write(r["_path"], name, compress_type=zipfile.ZIP_STORED)
        except OSError:
            missing.append(str(r["id"]))
            continue
        manifest_rows.append({**{k: v for k, v in r.items() if not k.startswith("_")}, "zip_path": name})
    buf = io.StringIO()
    cols = [k for k, _ in XLSX_COLUMNS] + ["zip_path"]
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(manifest_rows)
    zf.writestr("manifest.csv", buf.getvalue())
    zf.writestr("manifest.json", json.dumps(manifest_rows, indent=1, default=str))
    if missing:
        zf.writestr("MISSING_AUDIO.txt", "Original audio unavailable for transmission IDs:\n" + "\n".join(missing))
    return missing


def run_job(job_id: int, allowed: set[int] | None) -> None:
    with session_scope() as db:
        job = db.get(ExportJob, job_id)
        job.status = "running"
        kind, filters = job.kind, dict(job.filters or {})
    try:
        f = search.Filters.from_dict(filters)
        tz = _tz()
        app_name = settings_store.get("app.display_name")
        title = filters.get("title") or "Transmission Log"
        rows = _collect(f, allowed)
        meta = describe_filters(f, tz)
        config.exports_dir.mkdir(parents=True, exist_ok=True)
        stamp = utcnow().strftime("%Y%m%d-%H%M%S")
        base = f"open-p25-export-{job_id}-{stamp}"
        if kind == "pdf":
            out = config.exports_dir / f"{base}.pdf"
            write_pdf(rows, meta, title, app_name, out)
        elif kind == "xlsx":
            out = config.exports_dir / f"{base}.xlsx"
            write_xlsx(rows, meta, title, out)
        else:
            out = config.exports_dir / f"{base}.zip"
            with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
                if kind == "bundle":
                    pdf_tmp = config.exports_dir / f"{base}.tmp.pdf"
                    xlsx_tmp = config.exports_dir / f"{base}.tmp.xlsx"
                    write_pdf(rows, meta, title, app_name, pdf_tmp)
                    write_xlsx(rows, meta, title, xlsx_tmp)
                    zf.write(pdf_tmp, "report.pdf")
                    zf.write(xlsx_tmp, "report.xlsx")
                    pdf_tmp.unlink(missing_ok=True)
                    xlsx_tmp.unlink(missing_ok=True)
                write_audio_zip(zf, rows)
                zf.writestr(
                    "README.txt",
                    "Audio files in audio/ are byte-identical copies of the original recordings received from "
                    "SDRTrunk (stored without recompression). manifest.csv/json map each file to its metadata.\n",
                )
        with session_scope() as db:
            job = db.get(ExportJob, job_id)
            job.status = "done"
            job.file_path = str(out)
            job.file_name = out.name
            job.size_bytes = out.stat().st_size
            job.row_count = len(rows)
            job.completed_at = utcnow()
    except Exception as exc:  # noqa: BLE001
        log.exception("export %s failed", job_id)
        with session_scope() as db:
            job = db.get(ExportJob, job_id)
            job.status = "failed"
            job.error = str(exc)[:500]
            job.completed_at = utcnow()


def submit(kind: str, filters: dict[str, Any], requested_by: str, owner_user_id: int | None,
           allowed: set[int] | None) -> int:
    if kind not in KINDS:
        raise ValueError("unknown export type")
    search.Filters.from_dict(filters)  # validate early
    with session_scope() as db:
        job = ExportJob(kind=kind, filters=filters, requested_by=requested_by, owner_user_id=owner_user_id)
        db.add(job)
        db.flush()
        job_id = job.id
    _pool.submit(run_job, job_id, allowed)
    return job_id


def job_dict(job: ExportJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "filters": job.filters,
        "file_name": job.file_name,
        "size_bytes": job.size_bytes,
        "row_count": job.row_count,
        "error": job.error,
        "requested_by": job.requested_by,
        "created_at": job.created_at.isoformat() + "Z",
        "completed_at": job.completed_at.isoformat() + "Z" if job.completed_at else None,
        "download_url": f"/api/exports/{job.id}/download" if job.status == "done" else None,
    }
