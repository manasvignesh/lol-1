"""Stream-pack, verify, & restore project SQLite databases into GitHub-safe (<75 MB) gzip chunks."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import shutil
from pathlib import Path

ARCHIVE_DIR = Path("data_archive")
DATA_DIR = Path("data")
CHUNK_SIZE = 75 * 1024 * 1024  # 75 MB (<100 MB GitHub blob limit)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(4 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


class _ChunkWriter(io.RawIOBase):
    """Streaming file-like writer that splits gzip output directly into <=75 MB part files."""

    def __init__(self, out_dir: Path, prefix: str, chunk_size: int = CHUNK_SIZE) -> None:
        self.out_dir = out_dir
        self.prefix = prefix
        self.chunk_size = chunk_size
        self.idx = 0
        self.cur_written = 0
        self.total_written = 0
        self.parts: list[dict] = []
        self._fh = None
        self._hash = hashlib.sha256()
        self._cur_path: Path | None = None
        self._open_next()

    def _open_next(self) -> None:
        if self._fh is not None:
            self._fh.close()
            assert self._cur_path is not None
            self.parts.append(
                {"name": self._cur_path.name, "size_bytes": self.cur_written, "sha256": self._hash.hexdigest()}
            )
            self.idx += 1
        name = f"{self.prefix}.gz.part{self.idx:02d}"
        self._cur_path = self.out_dir / name
        self._fh = self._cur_path.open("wb")
        self.cur_written = 0
        self._hash = hashlib.sha256()

    def writable(self) -> bool:
        return True

    def write(self, b: bytes | bytearray | memoryview) -> int:
        mv = memoryview(b)
        offset = 0
        while offset < len(mv):
            avail = self.chunk_size - self.cur_written
            if avail == 0:
                self._open_next()
                avail = self.chunk_size
            take = mv[offset : offset + avail]
            assert self._fh is not None
            self._fh.write(take)
            self._hash.update(take)
            n = len(take)
            self.cur_written += n
            self.total_written += n
            offset += n
        return len(mv)

    def close(self) -> None:
        if not self.closed:
            if self._fh is not None:
                self._fh.close()
                assert self._cur_path is not None
                if self.cur_written > 0 or not self.parts:
                    self.parts.append(
                        {
                            "name": self._cur_path.name,
                            "size_bytes": self.cur_written,
                            "sha256": self._hash.hexdigest(),
                        }
                    )
                self._fh = None
            super().close()


class _PartReader(io.RawIOBase):
    """Streaming reader concatenating chunk files in memory with zero extra temp disk."""

    def __init__(self, paths: list[Path]) -> None:
        self._paths = list(paths)
        self._pos = 0
        self._fh = self._paths[0].open("rb") if self._paths else None

    def readable(self) -> bool:
        return True

    def readinto(self, b: bytearray | memoryview) -> int:
        mv = memoryview(b)
        total = 0
        while total < len(mv) and self._fh is not None:
            chunk = self._fh.read(len(mv) - total)
            if chunk:
                mv[total : total + len(chunk)] = chunk
                total += len(chunk)
            else:
                self._fh.close()
                self._pos += 1
                if self._pos < len(self._paths):
                    self._fh = self._paths[self._pos].open("rb")
                else:
                    self._fh = None
        return total

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        super().close()


def _verify_archive_entry(rel: str, info: dict) -> None:
    if info["mode"] == "copy":
        got = _sha256(ARCHIVE_DIR / rel)
        assert got == info["sha256"], f"Copy checksum mismatch for {rel}"
        return
    part_paths = []
    for p in info["parts"]:
        pp = ARCHIVE_DIR / p["name"]
        assert _sha256(pp) == p["sha256"], f"Part checksum mismatch for {p['name']}"
        part_paths.append(pp)
    h = hashlib.sha256()
    raw = _PartReader(part_paths)
    with gzip.GzipFile(fileobj=io.BufferedReader(raw, buffer_size=1024 * 1024), mode="rb") as gz:
        while buf := gz.read(4 * 1024 * 1024):
            h.update(buf)
    assert h.hexdigest() == info["sha256"], f"Decompressed stream SHA256 mismatch for {rel}"


def pack_selected(targets: list[str]) -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = ARCHIVE_DIR / "manifest.json"
    manifest: dict[str, dict] = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    )

    for rel in targets:
        src = DATA_DIR / rel
        if not src.exists():
            continue
        if rel.endswith(".json"):
            dst = ARCHIVE_DIR / rel
            shutil.copy2(src, dst)
            manifest[rel] = {"mode": "copy", "size_bytes": src.stat().st_size, "sha256": _sha256(src)}
            print(f"[PACK] copied {rel} ({src.stat().st_size / 1e6:.2f} MB)", flush=True)
            continue

        orig_sha = _sha256(src)
        cw = _ChunkWriter(ARCHIVE_DIR, rel)
        with src.open("rb") as fin, gzip.GzipFile(fileobj=cw, mode="wb", compresslevel=6) as gz:
            shutil.copyfileobj(fin, gz, length=4 * 1024 * 1024)
        cw.close()
        entry = {
            "mode": "gzip_chunks",
            "size_bytes": src.stat().st_size,
            "sha256": orig_sha,
            "compressed_bytes": cw.total_written,
            "parts": cw.parts,
        }
        _verify_archive_entry(rel, entry)
        manifest[rel] = entry
        print(
            f"[PACK+VERIFIED] {rel}: {src.stat().st_size/1e6:.1f} MB -> "
            f"{cw.total_written/1e6:.1f} MB ({len(cw.parts)} parts)",
            flush=True,
        )

    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("[PACK] Updated data_archive/manifest.json", flush=True)


def restore_all() -> None:
    manifest_path = ARCHIVE_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    for rel, info in manifest.items():
        dst = DATA_DIR / rel
        if info["mode"] == "copy":
            shutil.copy2(ARCHIVE_DIR / rel, dst)
        else:
            part_paths = [ARCHIVE_DIR / p["name"] for p in info["parts"]]
            for p, pp in zip(info["parts"], part_paths):
                assert _sha256(pp) == p["sha256"], f"Part checksum mismatch on {p['name']}"
            raw = _PartReader(part_paths)
            with (
                gzip.GzipFile(fileobj=io.BufferedReader(raw, buffer_size=1024 * 1024), mode="rb") as gz,
                dst.open("wb") as fout,
            ):
                shutil.copyfileobj(gz, fout, length=4 * 1024 * 1024)
        got_sha = _sha256(dst)
        assert got_sha == info["sha256"], f"Restored checksum mismatch for {rel}: {got_sha} != {info['sha256']}"
        print(f"[RESTORE OK] {dst} ({dst.stat().st_size/1e6:.1f} MB, sha256 verified)", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["pack", "restore", "verify"])
    ap.add_argument(
        "--targets",
        nargs="*",
        default=[
            "nifty50_universe.json",
            "nse_assistant.db",
            "phase5_1_verify.db",
            "phase6_1_tg_verify.db",
            "nse_historical_12m.db",
            "nse_historical_50_12m.db",
        ],
    )
    args = ap.parse_args()
    if args.action == "pack":
        pack_selected(args.targets)
    elif args.action == "verify":
        manifest = json.loads((ARCHIVE_DIR / "manifest.json").read_text(encoding="utf-8"))
        for rel, info in manifest.items():
            _verify_archive_entry(rel, info)
            print(f"[VERIFY OK] {rel}", flush=True)
    else:
        restore_all()


if __name__ == "__main__":
    main()
