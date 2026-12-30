"""Vercel Blob storage bridge for stateless hosted Custom Studies."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from .custom_inputs import validate
from .custom_map import build_map
from .db import ROOT, connect, migrate
from .radar.profile import InvalidScene, limits

CUSTOM_ID_RE = re.compile(r"^custom-[a-f0-9]{16,32}$")
_BUILD_LOCK = Lock()
_EXTRACT_LOCKS_GUARD = Lock()
_EXTRACT_LOCKS: dict[str, Lock] = {}


class BlobFileRef(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    pathname: str = Field(min_length=1, max_length=512)
    name: str = Field(min_length=1, max_length=256)


class BlobStudyRequest(BaseModel):
    radar: BlobFileRef
    reference: BlobFileRef
    mask: BlobFileRef | None = None


def blob_access() -> Literal["private", "public"]:
    return "public" if os.environ.get("BLOB_ACCESS") == "public" else "private"


def blob_configured() -> bool:
    return bool(os.environ.get("BLOB_READ_WRITE_TOKEN") or os.environ.get("BLOB_STORE_ID"))


def hosted_custom_root() -> Path:
    default = Path(os.environ.get("FLOODLENS_DB", "/tmp/floodlens/floodlens.sqlite3")).parent
    return Path(os.environ.get("FLOODLENS_HOSTED_CUSTOM_ROOT", str(default / "custom")))


def _extract_lock(custom_id: str) -> Lock:
    with _EXTRACT_LOCKS_GUARD:
        lock = _EXTRACT_LOCKS.get(custom_id)
        if lock is None:
            lock = Lock()
            _EXTRACT_LOCKS[custom_id] = lock
        return lock


def _validate_ref(ref: BlobFileRef, role: str) -> None:
    parsed = urlparse(ref.url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host.endswith(".blob.vercel-storage.com"):
        raise InvalidScene("invalid_url", f"Invalid storage URL for {role}.", role)
    if (
        not ref.pathname.startswith("custom-uploads/")
        or ".." in ref.pathname
        or Path(ref.name).suffix.lower() not in (".tif", ".tiff")
    ):
        raise InvalidScene("format", f"Choose a .tif or .tiff file for {role}.", role)


def _rewrite_profile_dict(profile: dict[str, Any], folder: Path) -> dict[str, Any]:
    if isinstance(profile.get("radar"), dict) and profile["radar"].get("path"):
        profile["radar"]["path"] = (folder / Path(str(profile["radar"]["path"])).name).as_posix()
    for mask in profile.get("masks", []):
        if isinstance(mask, dict) and mask.get("path"):
            mask["path"] = (folder / Path(str(mask["path"])).name).as_posix()
    return profile


def _rewrite_profile_paths(folder: Path) -> dict[str, Any]:
    profile_path = folder / "profile.json"
    profile: dict[str, Any] = json.loads(profile_path.read_text(encoding="utf8"))
    profile = _rewrite_profile_dict(profile, folder)
    profile_path.write_text(json.dumps(profile), encoding="utf8")
    return profile


def _seed_baseline(custom_id: str, custom_root: Path) -> None:
    env = {
        **os.environ,
        "FLOODLENS_CUSTOM": custom_id,
        "FLOODLENS_CUSTOM_ROOT": str(custom_root),
        "FLOODLENS_EVENT": "custom",
        "FLOODLENS_INLINE_WORKER": "1",
        "PYTHONUTF8": "1",
    }
    proc = subprocess.run(
        [sys.executable, "-m", "floodlens.custom_seed"],
        cwd=ROOT / "backend" if (ROOT / "backend").is_dir() else ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or [
            "Unable to initialize the custom radar scene."
        ]
        raise RuntimeError(detail[0])


def _archive_folder_to(folder: Path, target: Path) -> int:
    skip = {"reference.tif", "mask.tif", "map.osm.gz", "place.json"}
    with tarfile.open(target, mode="w:gz", compresslevel=3) as tar:
        for root, _, files in os.walk(folder):
            for fname in files:
                fpath = Path(root) / fname
                rel = fpath.relative_to(folder)
                if len(rel.parts) == 1 and fname in skip:
                    continue
                tar.add(fpath, arcname=rel.as_posix(), recursive=False)
    return target.stat().st_size


def _archive_folder(folder: Path) -> bytes:
    with TemporaryDirectory(prefix="floodlens-archive-") as tmp_dir:
        target = Path(tmp_dir) / "state.tar.gz"
        _archive_folder_to(folder, target)
        return target.read_bytes()


def _safe_extract(archive_bytes: bytes, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tar:
        for member in tar.getmembers():
            rel = PurePosixPath(member.name)
            if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                raise ValueError("Unsafe archive path.")
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError("Unsupported archive entry.")
            target = (dest / Path(*rel.parts)).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise ValueError("Archive entry escapes target directory.")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tar.extractfile(member)
                if extracted is None:
                    continue
                with extracted, target.open("wb") as out:
                    shutil.copyfileobj(extracted, out)


def _session_archive_key(custom_id: str) -> str:
    return f"custom-sessions/{custom_id}/state.tar.gz"


def _session_meta_key(custom_id: str) -> str:
    return f"custom-sessions/{custom_id}/meta.json"


def _cleanup_uploads(urls: list[str]) -> None:
    from vercel.blob import sync as blob

    for url in urls:
        try:
            blob.delete_blob(url)
        except Exception as exc:
            logging.warning("Failed to delete temporary upload blob %s: %s", url, exc)


def blob_status(request_headers: Mapping[str, str] | None = None) -> dict[str, bool]:
    lower = {k.lower(): v for k, v in (request_headers or {}).items()}
    return {
        "configured": blob_configured(),
        "has_store_id": bool(os.environ.get("BLOB_STORE_ID")),
        "has_token": bool(
            os.environ.get("BLOB_READ_WRITE_TOKEN")
            or os.environ.get("VERCEL_BLOB_READ_WRITE_TOKEN")
        ),
        "has_oidc_header": bool(lower.get("x-vercel-oidc-token")),
        "has_oidc_env": bool(os.environ.get("VERCEL_OIDC_TOKEN")),
        "has_oidc_file": bool(os.environ.get("VERCEL_OIDC_TOKEN_FILE")),
    }


def _download_with_retry(url: str, access: Literal["private", "public"]) -> bytes:
    from vercel.blob import sync as blob

    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            return bytes(blob.get_blob(url, access=access).body)
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(0.5)
    assert last_exc is not None
    raise last_exc


def build_hosted_custom(
    request: BlobStudyRequest,
    request_headers: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    from vercel.headers import HeadersContext

    with HeadersContext(dict(request_headers) if request_headers is not None else None).use():
        return _build_hosted_custom_inner(request)


def _build_hosted_custom_inner(request: BlobStudyRequest) -> dict[str, Any]:
    if not blob_configured():
        raise InvalidScene(
            "storage_unavailable",
            "Vercel Blob is not connected yet. Add a Blob store in Vercel Dashboard → Storage and redeploy.",
            "storage",
            503,
        )
    refs: list[tuple[str, BlobFileRef]] = [
        ("radar", request.radar),
        ("reference", request.reference),
    ]
    if request.mask is not None:
        refs.append(("mask", request.mask))
    for role, ref in refs:
        _validate_ref(ref, role)

    from vercel.blob import sync as blob

    access = blob_access()
    uploaded_urls = [ref.url for _, ref in refs]
    custom_root = hosted_custom_root()
    custom_root.mkdir(parents=True, exist_ok=True)
    cap = limits().max_bytes

    try:
        with TemporaryDirectory(prefix="floodlens-blob-", dir=custom_root) as tmp_dir:
            stage = Path(tmp_dir) / "stage"
            stage.mkdir()
            names: dict[str, str] = {}
            hashes: list[str] = []
            for role, ref in refs:
                try:
                    data = _download_with_retry(ref.url, access)
                except Exception as exc:
                    logging.exception("Failed to read uploaded %s blob (%s)", role, ref.pathname)
                    raise InvalidScene(
                        "upload_missing",
                        f"Could not read the uploaded {role} file ({exc}).",
                        role,
                        422,
                    ) from exc
                if not data or len(data) > cap:
                    raise InvalidScene(
                        "size", f"The {role} file exceeds the 64 MiB limit.", role, 413
                    )
                (stage / (role + ".tif")).write_bytes(data)
                names[role] = Path(ref.name).name
                hashes.append(hashlib.sha256(data).hexdigest())

            try:
                profile = validate(stage, names)
            except ValueError as exc:
                raise InvalidScene("invalid_upload", str(exc), "files", 422) from exc

            custom_id = "custom-" + hashlib.sha256("|".join(hashes).encode()).hexdigest()[:24]
            archive_key = _session_archive_key(custom_id)
            meta_key = _session_meta_key(custom_id)

            # Reuse an identical previously built hosted study if still stored in Blob.
            try:
                existing_meta = json.loads(blob.get_blob(meta_key, access=access).body)
                return {
                    "id": custom_id,
                    "name": existing_meta["name"],
                    "date": existing_meta["date"],
                    "url": f"/?event={custom_id}#overview",
                }
            except Exception:
                pass

            final_dir = custom_root / custom_id
            with _BUILD_LOCK:
                if final_dir.exists():
                    shutil.rmtree(final_dir, ignore_errors=True)
                stage.rename(final_dir)
                try:
                    profile = _rewrite_profile_dict(profile, final_dir)
                    db = final_dir / "floodlens.sqlite3"
                    migrate(db)
                    with connect(db, write=True) as conn:
                        conn.execute("DROP VIEW india_studies")
                        conn.execute(
                            "CREATE VIEW india_studies AS SELECT * FROM studies WHERE id LIKE 'custom-%' AND seeded_demo=0"
                        )
                    build_map(final_dir, profile, db)
                    (final_dir / "profile.json").write_text(json.dumps(profile), encoding="utf8")

                    # Archive pre-seed state to disk so Blob stores one copy of radar.tif
                    # and avoids holding the archive in RAM during baseline seeding.
                    archive_path = Path(tmp_dir) / "state.tar.gz"
                    _archive_folder_to(final_dir, archive_path)
                    _seed_baseline(custom_id, custom_root)

                    archive_bytes = archive_path.read_bytes()
                    archive_path.unlink(missing_ok=True)
                    blob.put_blob(
                        archive_key,
                        archive_bytes,
                        access=access,
                        content_type="application/gzip",
                        allow_overwrite=True,
                    )
                    del archive_bytes
                    meta = {
                        "id": custom_id,
                        "name": profile["name"],
                        "date": profile["date"],
                    }
                    blob.put_blob(
                        meta_key,
                        json.dumps(meta).encode("utf8"),
                        access=access,
                        content_type="application/json",
                        allow_overwrite=True,
                    )
                except BaseException:
                    shutil.rmtree(final_dir, ignore_errors=True)
                    raise

            return {
                "id": custom_id,
                "name": profile["name"],
                "date": profile["date"],
                "url": f"/?event={custom_id}#overview",
            }
    except InvalidScene:
        raise
    except ValueError as exc:
        raise InvalidScene("invalid_upload", str(exc), "files", 422) from exc
    except Exception as exc:
        raise InvalidScene(
            "custom_failed",
            str(exc) or "Study preparation failed. Please retry.",
            "study",
            502,
        ) from exc
    finally:
        _cleanup_uploads(uploaded_urls)


def ensure_local_custom(
    custom_id: str,
    custom_root: Path,
    request_headers: Mapping[str, str] | None = None,
) -> Path:
    if not CUSTOM_ID_RE.fullmatch(custom_id):
        raise InvalidScene("invalid_study", "Invalid custom study ID.", "study_id", 404)
    target = custom_root / custom_id
    if (target / "floodlens.sqlite3").is_file() and (target / "profile.json").is_file():
        return target
    if not blob_configured():
        raise InvalidScene(
            "unavailable", "This custom study is unavailable on this server.", "study_id", 404
        )
    with _extract_lock(custom_id):
        if (target / "floodlens.sqlite3").is_file() and (target / "profile.json").is_file():
            return target
        from vercel.headers import HeadersContext

        custom_root.mkdir(parents=True, exist_ok=True)
        try:
            with HeadersContext(
                dict(request_headers) if request_headers is not None else None
            ).use():
                archive = _download_with_retry(_session_archive_key(custom_id), blob_access())
        except Exception as exc:
            logging.exception("Failed to restore custom study %s from Blob", custom_id)
            raise InvalidScene(
                "unavailable",
                f"Custom study session could not be loaded ({exc}).",
                "study_id",
                404,
            ) from exc
        with TemporaryDirectory(prefix="extract-", dir=custom_root) as tmp_dir:
            staged = Path(tmp_dir) / custom_id
            _safe_extract(archive, staged)
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            staged.rename(target)
        try:
            _rewrite_profile_paths(target)
            with connect(target / "floodlens.sqlite3") as conn:
                has_scene = conn.execute("SELECT 1 FROM scenes LIMIT 1").fetchone() is not None
            if not has_scene:
                _seed_baseline(custom_id, custom_root)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return target
