"""Manifestos de extração: contagem de linhas, sha256 e watermark de origem por batch.

Todo arquivo que chega do Teradata (TPT, unload certificado ou o seed sintético) vem com um
``_manifest.json`` escrito pelo extrator. O ingest só aceita o batch depois de conferir
arquivo a arquivo (existência, bytes, sha256, linhas). Arquivo truncado, adulterado ou
faltando falha o batch antes de qualquer escrita no Bronze.
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

MANIFEST_NAME = "_manifest.json"
BatchKind = Literal["snapshot", "cdc"]


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class FileEntry:
    path: str
    rows: int
    bytes: int
    sha256: str


@dataclass(frozen=True)
class CsvFormat:
    delimiter: str = ","
    header: bool = True
    encoding: str = "utf-8"
    null: str = ""


@dataclass(frozen=True)
class Manifest:
    stream: str
    batch_id: str
    kind: BatchKind
    files: tuple[FileEntry, ...]
    source_watermark: int | None = None
    seq_start: int | None = None
    seq_end: int | None = None
    format: CsvFormat = field(default_factory=CsvFormat)
    extracted_at: str = ""
    extractor: str = "unknown"
    partition: str | None = None
    manifest_version: int = 1
    location: Path | None = None

    @property
    def total_rows(self) -> int:
        return sum(f.rows for f in self.files)

    @property
    def data_paths(self) -> list[Path]:
        base = self.location.parent if self.location else Path(".")
        return [base / f.path for f in self.files]

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("location")
        return data


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_digest(path: Path) -> str:
    return sha256_file(path)


def count_records(path: Path, fmt: CsvFormat) -> int:
    with path.open(newline="", encoding=fmt.encoding) as handle:
        rows = sum(1 for _ in csv.reader(handle, delimiter=fmt.delimiter))
    return rows - 1 if fmt.header and rows else rows


def write_manifest(directory: Path, *, stream: str, batch_id: str, kind: BatchKind,
                   files: list[Path], source_watermark: int | None = None,
                   seq_start: int | None = None, seq_end: int | None = None,
                   fmt: CsvFormat | None = None, extractor: str = "seed",
                   partition: str | None = None) -> Path:
    fmt = fmt or CsvFormat()
    if kind == "snapshot" and source_watermark is None:
        raise ManifestError("Snapshot exige source_watermark (posição de commit consistente)")
    entries = tuple(
        FileEntry(path=str(p.relative_to(directory)).replace("\\", "/"),
                  rows=count_records(p, fmt), bytes=p.stat().st_size, sha256=sha256_file(p))
        for p in files
    )
    manifest = Manifest(stream=stream, batch_id=batch_id, kind=kind, files=entries,
                        source_watermark=source_watermark, seq_start=seq_start,
                        seq_end=seq_end, format=fmt, extractor=extractor, partition=partition,
                        extracted_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    target = directory / MANIFEST_NAME
    target.write_text(json.dumps(manifest.to_json(), indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    return target


def read_manifest(path: Path) -> Manifest:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return Manifest(
            stream=data["stream"], batch_id=data["batch_id"], kind=data["kind"],
            files=tuple(FileEntry(**f) for f in data["files"]),
            source_watermark=data.get("source_watermark"),
            seq_start=data.get("seq_start"), seq_end=data.get("seq_end"),
            format=CsvFormat(**data.get("format", {})),
            extracted_at=data.get("extracted_at", ""), extractor=data.get("extractor", "unknown"),
            partition=data.get("partition"), manifest_version=data.get("manifest_version", 1),
            location=path,
        )
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"Manifesto inválido {path}: {exc}") from exc


def verify_manifest(path: Path) -> Manifest:
    """Lê e confere o manifesto; levanta ManifestError na primeira divergência."""
    manifest = read_manifest(path)
    if manifest.kind not in ("snapshot", "cdc"):
        raise ManifestError(f"kind inválido: {manifest.kind}")
    if manifest.kind == "snapshot" and manifest.source_watermark is None:
        raise ManifestError("Snapshot sem source_watermark")
    if not manifest.files:
        raise ManifestError("Manifesto sem arquivos")
    for entry, data_path in zip(manifest.files, manifest.data_paths):
        if not data_path.exists():
            raise ManifestError(f"Arquivo do manifesto ausente: {entry.path}")
        if data_path.stat().st_size != entry.bytes:
            raise ManifestError(f"Tamanho divergente em {entry.path}")
        if sha256_file(data_path) != entry.sha256:
            raise ManifestError(f"sha256 divergente em {entry.path} (arquivo alterado após extração)")
        if count_records(data_path, manifest.format) != entry.rows:
            raise ManifestError(f"Contagem de linhas divergente em {entry.path}")
    return manifest


def discover_manifests(root: Path) -> list[Path]:
    """Manifestos em ordem de ingestão: snapshot primeiro, depois CDC por batch_id."""
    found = [read_manifest(p) for p in sorted(root.rglob(MANIFEST_NAME))]
    found.sort(key=lambda m: (m.kind != "snapshot", m.batch_id))
    return [m.location for m in found if m.location is not None]
