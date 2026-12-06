"""Batch driver for baked label strips (``glyphwerk.gfx.stripfont``).

A single label is one command; a real graphics pass is dozens of them, and
doing those by hand is where the mistakes creep in. This module reads a small
manifest, harvests every strip, validates all of them, and only then writes the
patched PNGs. A missing glyph or an over-wide replacement aborts the whole
batch, so a half-updated sheet set cannot happen.

The manifest is deliberately plain JSON and contains no ROM offsets: paths,
boxes, the known text and the replacement text. That keeps it usable for any
indexed sheet, public-safe in tests, and reviewable in a diff.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from glyphwerk.gfx.png import IndexedImage, read_png, write_png
from glyphwerk.gfx.stripfont import Strip, build_font, render


@dataclass(frozen=True)
class LabelJob:
    """One strip to repaint."""

    png: Path
    box: tuple[int, int, int, int]
    text: str
    new_text: str
    out: Path
    rows: tuple[int, int] | None = None
    positions: tuple[int, ...] | None = None
    background: int = 0
    keep_background: bool = False


@dataclass(frozen=True)
class LabelResult:
    """What the harvester inferred for one job."""

    job: LabelJob
    image: IndexedImage
    patch: tuple[tuple[int, ...], ...]
    glyphs: int
    top: int
    height: int
    shades: tuple[int, ...]
    space: int
    start: int
    advance_px: int

    @property
    def fits(self) -> bool:
        return self.start + self.advance_px <= self.job.box[2]


def _box(value: object, where: str) -> tuple[int, int, int, int]:
    if isinstance(value, str):
        parts = [int(part) for part in value.split(",")]
    elif isinstance(value, list):
        parts = [int(part) for part in value]
    else:
        raise ValueError(f"{where}: box must be 'x,y,w,h' or a list of four integers")
    if len(parts) != 4:
        raise ValueError(f"{where}: box needs four integers")
    return parts[0], parts[1], parts[2], parts[3]


def _pair(value: object, where: str, name: str) -> tuple[int, int] | None:
    if value is None:
        return None
    parts = [int(part) for part in (value.split(":") if isinstance(value, str) else value)]
    if len(parts) != 2:
        raise ValueError(f"{where}: {name} must be 'y0:y1' or a pair")
    return parts[0], parts[1]


def _positions(value: object, where: str) -> tuple[int, ...] | None:
    if value is None:
        return None
    parts = [int(part) for part in (value.split(",") if isinstance(value, str) else value)]
    if not parts:
        raise ValueError(f"{where}: positions is empty")
    return tuple(parts)


def load_manifest(path: str | Path) -> list[LabelJob]:
    """Read ``{"jobs": [...]}``; relative paths resolve against the manifest."""
    source = Path(path)
    data = json.loads(source.read_text(encoding="utf-8"))
    jobs: list[LabelJob] = []
    for index, raw in enumerate(data.get("jobs", [])):
        where = f"{source.name}: job {index + 1}"
        if not isinstance(raw, dict):
            raise ValueError(f"{where}: expected an object")
        for key in ("png", "text"):
            if not raw.get(key):
                raise ValueError(f"{where}: missing {key!r}")
        png = (source.parent / raw["png"]).resolve()
        out_raw = raw.get("out")
        out = (source.parent / out_raw).resolve() if out_raw else png.with_name(
            f"{png.stem}_de{png.suffix}"
        )
        jobs.append(
            LabelJob(
                png=png,
                box=_box(raw.get("box"), where),
                text=str(raw["text"]),
                new_text=str(raw.get("new_text", raw["text"])),
                out=out,
                rows=_pair(raw.get("rows"), where, "rows"),
                positions=_positions(raw.get("positions"), where),
                background=int(raw.get("background", 0)),
                keep_background=bool(raw.get("keep_background", False)),
            )
        )
    if not jobs:
        raise ValueError(f"{source.name}: no jobs")
    return jobs


def plan(jobs: list[LabelJob]) -> list[LabelResult]:
    """Harvest and render every job without writing anything."""
    results: list[LabelResult] = []
    for job in jobs:
        image = read_png(job.png.read_bytes())
        x, y, width, height = job.box
        strip = Strip.from_image(image, x, y, width, height, background=job.background)
        font = build_font(strip, job.text, rows=job.rows, positions=job.positions)
        missing = font.missing(job.new_text)
        if missing:
            raise ValueError(f"{job.png.name}: no glyph for {''.join(missing)!r} in {job.text!r}")
        patch = render(font, job.new_text, width=width, height=height)
        results.append(
            LabelResult(
                job=job,
                image=image,
                patch=patch,
                glyphs=len(font.glyphs),
                top=font.top,
                height=font.height,
                shades=font.shades,
                space=font.space,
                start=font.start,
                advance_px=font.measure(job.new_text),
            )
        )
    too_wide = [r for r in results if not r.fits]
    if too_wide:
        detail = ", ".join(
            f"{r.job.png.name} ({r.start + r.advance_px} > {r.job.box[2]} px)" for r in too_wide
        )
        raise ValueError(f"replacement does not fit: {detail}")
    return results


def apply(result: LabelResult) -> None:
    """Write one planned result to its output PNG."""
    job = result.job
    image = result.image
    x, y, width, height = job.box
    pixels = bytearray(image.pixels)
    for dx, column in enumerate(result.patch):
        for dy, value in enumerate(column):
            if job.keep_background and value == job.background:
                continue
            pixels[(y + dy) * image.width + x + dx] = value
    out = IndexedImage(image.width, image.height, bytes(pixels), image.palette)
    job.out.parent.mkdir(parents=True, exist_ok=True)
    job.out.write_bytes(write_png(out))


def run(jobs: list[LabelJob], *, dry_run: bool = False) -> list[LabelResult]:
    """Validate the whole batch first, then write it."""
    results = plan(jobs)
    if not dry_run:
        for result in results:
            apply(result)
    return results


def report(results: list[LabelResult]) -> dict:
    """JSON-serialisable summary, one row per strip."""
    return {
        "ok": True,
        "jobs": len(results),
        "labels": [
            {
                "png": str(r.job.png),
                "out": str(r.job.out),
                "text": r.job.text,
                "new_text": r.job.new_text,
                "glyphs": r.glyphs,
                "top": r.top,
                "height": r.height,
                "shades": list(r.shades),
                "space": r.space,
                "start": r.start,
                "advance_px": r.advance_px,
                "strip_px": r.job.box[2],
                "fits": r.fits,
            }
            for r in results
        ],
    }
