#!/usr/bin/env python3
"""
sync_pedagogy_drive.py - Google Drive Sync for ILLIMMI LoRA Pedagogy Datasets.

Reuses the exact `gdrive` CLI authentication already configured for ILLIMMI
(`.agents/skills/corpus-illimmi/scripts/drive_corpus_sync.py`):
- Never hardcodes secrets or reads `.env`/OAuth tokens directly.
- Runs a bounded-timeout auth preflight so expired/missing OAuth never hangs.
- Supports `--dry-run`, `--folder-name ILLIMMI_LoRA_Datasets`, and in-place upsert.
- Reports 25% / 50% / 75% / 100% progress milestones (or per-file for < 4 files)
  per `GEMINI.md` and records progress atomically to `.pedagogy_sync_progress.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8")

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE_DIR = ROOT_DIR / "training_data"
DEFAULT_FOLDER_NAME = "ILLIMMI_LoRA_Datasets"
PROGRESS_FILE = DEFAULT_SOURCE_DIR / ".pedagogy_sync_progress.json"
SYNC_STATUS_FILE = DEFAULT_SOURCE_DIR / "pedagogy_drive_sync_status.json"

PEDAGOGY_FILE_PREFIXES = (
    "pedagogy_1000_lora",
    "pedagogy_layer1_planner_lora",
    "certified_hc_exemplars_lora",
    "illimmi_lora_combined",
    "pedagogy_dataset_manifest",
)


def compute_sha256(file_path: Path) -> str:
    """Computes SHA-256 hexadecimal digest for a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def find_gdrive_bin() -> str:
    """
    Locates the configured `gdrive` CLI executable (matching drive_corpus_sync.py).
    Checks `~/.gemini/antigravity/plugin_data/gdrive/bin/gdrive*.exe` first,
    then falls back to `gdrive` on PATH.
    """
    home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or "")
    plugin_bin_dir = home / ".gemini" / "antigravity" / "plugin_data" / "gdrive" / "bin"
    if plugin_bin_dir.exists():
        for exe in sorted(plugin_bin_dir.glob("gdrive*.exe")):
            return str(exe)

    sh_path = shutil.which("gdrive")
    if sh_path:
        return sh_path

    raise FileNotFoundError(
        "Could not find `gdrive` CLI executable in ~/.gemini/antigravity/plugin_data/gdrive/bin or PATH."
    )


def run_gdrive_cmd(
    gdrive_bin: str,
    cmd_args: List[str],
    timeout: int = 30,
    disable_http2: bool = False,
) -> Tuple[int, str, str]:
    """Runs a gdrive CLI command non-interactively with a strict timeout."""
    env = dict(os.environ)
    if disable_http2:
        env["GODEBUG"] = "http2client=0"
    proc = subprocess.run(
        [gdrive_bin] + cmd_args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def check_gdrive_auth(gdrive_bin: str, timeout: int = 20) -> Tuple[bool, str]:
    """
    Non-hanging OAuth preflight check.
    Returns (is_authenticated, diagnostic_message).
    """
    try:
        rc, out, err = run_gdrive_cmd(
            gdrive_bin,
            ["readonly", "ls", "--max", "1", "--json"],
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "gdrive auth preflight timed out (may require interactive OAuth login)."
    except Exception as exc:
        return False, f"gdrive invocation error: {exc}"

    if rc == 0:
        return True, "OK"

    combined = f"{err} {out}".strip()
    if any(k in combined.lower() for k in ("oauth", "token", "login", "auth", "expired", "401", "unauthorized")):
        return False, f"Google Drive OAuth token missing or expired — reconnect the gdrive plugin. Details: {combined[:300]}"
    if "ratelimitexceeded" in combined.lower() or "quota exceeded" in combined.lower():
        return False, f"Google Drive API rate limit exceeded (try again in ~60s). Details: {combined[:300]}"
    return False, f"gdrive readonly check failed (rc={rc}): {combined[:300]}"


def list_drive_folder(gdrive_bin: str, folder_id: Optional[str] = None) -> Dict[str, str]:
    """Lists non-trashed items in a Drive folder and returns {name: id}."""
    args = ["readonly", "ls"]
    if folder_id:
        args.append(folder_id)
    args.extend(["--max", "0", "--json"])

    rc, out, _ = run_gdrive_cmd(gdrive_bin, args, timeout=45)
    if rc != 0 or not out:
        return {}
    try:
        items = json.loads(out)
    except Exception:
        return {}
    if not isinstance(items, list):
        return {}

    mapping: Dict[str, str] = {}
    for item in items:
        name = item.get("name")
        fid = item.get("id")
        if name and fid and name not in mapping:
            mapping[name] = fid
    return mapping


def find_or_create_drive_folder(
    gdrive_bin: str,
    name: str,
    parent_id: Optional[str] = None,
) -> str:
    """Finds an existing Drive folder by exact name or creates it (never lists full Drive root)."""
    if parent_id is not None:
        existing = list_drive_folder(gdrive_bin, parent_id)
        if name in existing:
            return existing[name]
    else:
        rc, out, _ = run_gdrive_cmd(
            gdrive_bin,
            ["readonly", "search", "--name-exact", name, "--type", "folder", "--max", "20", "--json"],
            timeout=30,
        )
        if rc == 0 and out:
            try:
                matches = json.loads(out)
                if isinstance(matches, list) and matches:
                    return str(matches[0]["id"])
            except Exception:
                pass

    args = ["mutate", "mkdir", name]
    if parent_id:
        args.extend(["--parent", parent_id])

    rc, out, err = run_gdrive_cmd(gdrive_bin, args, timeout=30)
    if rc != 0:
        raise RuntimeError(f"Failed to create Google Drive folder '{name}': {err or out}")

    if "(ID: " in out:
        return out.split("(ID: ")[1].rstrip(")")

    if parent_id is not None:
        existing = list_drive_folder(gdrive_bin, parent_id)
        if name in existing:
            return existing[name]
    else:
        rc2, out2, _ = run_gdrive_cmd(
            gdrive_bin,
            ["readonly", "search", "--name-exact", name, "--type", "folder", "--max", "20", "--json"],
            timeout=30,
        )
        if rc2 == 0 and out2:
            try:
                matches = json.loads(out2)
                if isinstance(matches, list) and matches:
                    return str(matches[0]["id"])
            except Exception:
                pass

    raise RuntimeError(f"Could not resolve Drive folder ID for '{name}'. Output: {out}")


def upsert_to_drive(
    gdrive_bin: str,
    file_path: Path,
    parent_id: str,
    existing_remote: Dict[str, str],
    max_retries: int = 5,
    timeout: int = 180,
) -> Tuple[str, str]:
    """
    Updates an existing Drive file in-place or uploads a new one with retry/backoff.
    Handles Google Drive API per-minute rate limits (`403 rateLimitExceeded`) with
    generous cooldowns, and falls back to fresh `upload` + `trash` only if `mutate update`
    fails on an HTTP/2 transport error.
    """
    is_update = file_path.name in existing_remote
    old_fid = existing_remote.get(file_path.name, "")
    use_replace_fallback = False

    for attempt in range(1, max_retries + 1):
        try:
            if is_update and not use_replace_fallback:
                rc, out, err = run_gdrive_cmd(
                    gdrive_bin,
                    ["mutate", "update", old_fid, str(file_path)],
                    timeout=timeout,
                    disable_http2=True,
                )
                if rc != 0:
                    raise RuntimeError(err or out or f"rc={rc}")
                return old_fid, "updated"

            rc, out, err = run_gdrive_cmd(
                gdrive_bin,
                ["mutate", "upload", str(file_path), "--parent", parent_id],
                timeout=timeout,
                disable_http2=True,
            )
            if rc != 0:
                raise RuntimeError(err or out or f"rc={rc}")
            fid = ""
            if "(ID: " in out:
                fid = out.split("(ID: ")[1].rstrip(")")
            if is_update and old_fid and fid and fid != old_fid:
                try:
                    run_gdrive_cmd(gdrive_bin, ["mutate", "trash", old_fid], timeout=25, disable_http2=True)
                except Exception:
                    pass
                existing_remote[file_path.name] = fid
                return fid, "replaced"
            existing_remote[file_path.name] = fid
            return fid, "uploaded"
        except Exception as exc:
            err_lower = str(exc).lower()
            is_rate_limit = any(k in err_lower for k in ("ratelimit", "rate_limit", "quota exceeded", "403"))
            is_http2 = "http2" in err_lower or "connection lost" in err_lower
            if is_update and is_http2 and not is_rate_limit:
                use_replace_fallback = True

            if attempt < max_retries:
                wait_sec = 25 * attempt if is_rate_limit else 5 * attempt
                mode_label = "Update" if (is_update and not use_replace_fallback) else "Upload"
                fallback_note = " (falling back to fresh upload + trash)" if (is_update and is_http2 and not is_rate_limit) else ""
                short_err = str(exc).splitlines()[0][:200]
                print(
                    f"  [WARN] {mode_label} {file_path.name} failed "
                    f"(attempt {attempt}/{max_retries}): {short_err}{fallback_note}. Retrying in {wait_sec}s...",
                    flush=True,
                )
                time.sleep(wait_sec)
            else:
                raise
    return "", "failed"


def discover_training_files(
    source_dir: Path,
    only_pedagogy: bool = False,
) -> List[Path]:
    """
    Collects generated JSONL files and `pedagogy_dataset_manifest.json` from `source_dir`.
    Skips hidden/temp/status files.
    """
    if not source_dir.exists():
        return []

    files: List[Path] = []
    for p in sorted(source_dir.iterdir()):
        if not p.is_file() or p.name.startswith(".") or p.name.endswith(".tmp"):
            continue
        is_jsonl = p.suffix == ".jsonl"
        is_manifest = p.name == "pedagogy_dataset_manifest.json"
        if not (is_jsonl or is_manifest):
            continue
        if only_pedagogy and not p.name.startswith(PEDAGOGY_FILE_PREFIXES):
            continue
        files.append(p)
    return files


def write_progress(
    progress_file: Path,
    *,
    active: bool,
    dry_run: bool,
    folder_name: str,
    total_files: int,
    synced_files: int,
    transferred_mb: float,
    last_file: str,
    last_milestone: Optional[int],
    completed: bool,
    error: Optional[str] = None,
) -> None:
    """Atomically writes Drive sync progress JSON."""
    ratio = (synced_files / total_files) if total_files > 0 else (1.0 if completed else 0.0)
    payload = {
        "active": active,
        "dry_run": dry_run,
        "folder_name": folder_name,
        "total_files": total_files,
        "synced_files": synced_files,
        "progress_pct": round(ratio * 100.0, 1),
        "transferred_mb": round(transferred_mb, 3),
        "last_file": last_file,
        "last_milestone": last_milestone,
        "completed": completed,
        "error": error,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        progress_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = progress_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(progress_file)
    except Exception:
        pass


def emit_milestone_banner(
    milestone_label: str,
    synced_files: int,
    total_files: int,
    progress_pct: float,
    transferred_mb: float,
    last_file: str,
    last_file_mb: float,
) -> None:
    """Prints standardized GEMINI.md milestone banner."""
    print(
        f"\n"
        f"===========================================================\n"
        f"Synchro Google Drive : Palier {milestone_label} atteint !\n"
        f"  - Progression       : {synced_files} / {total_files} fichiers ({progress_pct}%)\n"
        f"  - Volume transféré  : {transferred_mb:.2f} Mo\n"
        f"  - Dernier fichier   : {last_file} ({last_file_mb:.2f} Mo)\n"
        f"===========================================================\n"
    )


def sync_datasets(
    source_dir: Path = DEFAULT_SOURCE_DIR,
    folder_name: str = DEFAULT_FOLDER_NAME,
    parent_folder_id: Optional[str] = None,
    dry_run: bool = False,
    only_pedagogy: bool = False,
    progress_file: Optional[Path] = None,
    status_file: Optional[Path] = None,
    delay_seconds: float = 0.0,
) -> Dict[str, Any]:
    """
    Uploads/updates all generated LoRA JSONL + manifest files to Google Drive.
    In `--dry-run` mode, prints full plan & checks auth availability without mutating Drive.
    """
    progress_path = progress_file or (source_dir / ".pedagogy_sync_progress.json")
    status_path = status_file or (source_dir / "pedagogy_drive_sync_status.json")

    files = discover_training_files(source_dir, only_pedagogy=only_pedagogy)
    total_files = len(files)
    total_bytes = sum(f.stat().st_size for f in files)
    total_mb = round(total_bytes / (1024 * 1024), 3)

    print("\n============================================================")
    print(f"ILLIMMI LoRA Datasets — Google Drive Sync ({'DRY-RUN' if dry_run else 'LIVE'})")
    print("============================================================")
    print(f"Source directory : {source_dir}")
    print(f"Target folder    : {folder_name}")
    print(f"Files discovered : {total_files} ({total_mb:.2f} Mo)")

    if total_files == 0:
        print("[WARN] No JSONL or manifest files found to sync.")
        return {
            "ok": False,
            "dry_run": dry_run,
            "error": "no_files_found",
            "folder_name": folder_name,
            "files": [],
        }

    # Locate gdrive binary
    gdrive_bin: Optional[str] = None
    auth_ok = False
    auth_msg = ""
    try:
        gdrive_bin = find_gdrive_bin()
        auth_ok, auth_msg = check_gdrive_auth(gdrive_bin)
    except FileNotFoundError as exc:
        auth_ok = False
        auth_msg = str(exc)

    if dry_run:
        print(f"gdrive CLI       : {gdrive_bin or 'NOT FOUND'}")
        print(f"Auth preflight   : {'VALID' if auth_ok else f'UNAVAILABLE ({auth_msg})'}")
        planned: List[Dict[str, Any]] = []
        for idx, fpath in enumerate(files, 1):
            size_mb = round(fpath.stat().st_size / (1024 * 1024), 3)
            sha = compute_sha256(fpath)
            print(f"  [DRY-RUN {idx}/{total_files}] {fpath.name} ({size_mb:.3f} Mo, sha256={sha[:12]}...) -> {folder_name}/{fpath.name}")
            planned.append(
                {
                    "filename": fpath.name,
                    "size_bytes": fpath.stat().st_size,
                    "size_mb": size_mb,
                    "sha256": sha,
                    "action": "dry_run",
                }
            )
        print("============================================================\n")
        return {
            "ok": True,
            "dry_run": True,
            "auth_ready": auth_ok,
            "auth_message": auth_msg,
            "folder_name": folder_name,
            "total_files": total_files,
            "total_mb": total_mb,
            "files": planned,
        }

    if not gdrive_bin or not auth_ok:
        write_progress(
            progress_path,
            active=False,
            dry_run=False,
            folder_name=folder_name,
            total_files=total_files,
            synced_files=0,
            transferred_mb=0.0,
            last_file="",
            last_milestone=None,
            completed=False,
            error=auth_msg,
        )
        print(f"[BLOCKED] Google Drive sync skipped: {auth_msg}")
        return {
            "ok": False,
            "dry_run": False,
            "auth_ready": False,
            "error": auth_msg,
            "folder_name": folder_name,
            "total_files": total_files,
            "total_mb": total_mb,
            "files": [],
        }

    # Resolve target Drive folder & existing contents for idempotent upsert
    print(f"Resolving Google Drive folder '{folder_name}'...", flush=True)
    folder_id = find_or_create_drive_folder(gdrive_bin, folder_name, parent_id=parent_folder_id)
    folder_url = f"https://drive.google.com/drive/folders/{folder_id}"
    existing_remote = list_drive_folder(gdrive_bin, folder_id)
    print(f"Folder resolved  : {folder_url} ({len(existing_remote)} existing files)", flush=True)

    write_progress(
        progress_path,
        active=True,
        dry_run=False,
        folder_name=folder_name,
        total_files=total_files,
        synced_files=0,
        transferred_mb=0.0,
        last_file="",
        last_milestone=None,
        completed=False,
    )

    synced_results: List[Dict[str, Any]] = []
    transferred_mb = 0.0
    milestones_reached: set[int] = set()

    for idx, fpath in enumerate(files, 1):
        size_bytes = fpath.stat().st_size
        size_mb = round(size_bytes / (1024 * 1024), 3)
        sha = compute_sha256(fpath)

        print(f"  [{idx}/{total_files}] Syncing {fpath.name} ({size_mb:.3f} Mo)...", flush=True)
        fid, action = upsert_to_drive(gdrive_bin, fpath, folder_id, existing_remote)
        transferred_mb += size_mb

        synced_results.append(
            {
                "filename": fpath.name,
                "size_bytes": size_bytes,
                "size_mb": size_mb,
                "sha256": sha,
                "action": action,
                "gdrive_file_id": fid,
                "gdrive_download_url": f"https://drive.google.com/uc?id={fid}&export=download" if fid else "",
            }
        )
        print(f"    -> [{action}] GDrive ID: {fid}", flush=True)

        progress_pct = round((idx / total_files) * 100.0, 1)
        new_milestone: Optional[int] = None
        if total_files >= 4:
            for threshold in (25, 50, 75, 100):
                if progress_pct >= threshold and threshold not in milestones_reached:
                    milestones_reached.add(threshold)
                    new_milestone = threshold
                    emit_milestone_banner(
                        f"{threshold}%",
                        idx,
                        total_files,
                        progress_pct,
                        transferred_mb,
                        fpath.name,
                        size_mb,
                    )
        else:
            new_milestone = int(progress_pct)
            emit_milestone_banner(
                f"{progress_pct}%",
                idx,
                total_files,
                progress_pct,
                transferred_mb,
                fpath.name,
                size_mb,
            )

        write_progress(
            progress_path,
            active=(idx < total_files),
            dry_run=False,
            folder_name=folder_name,
            total_files=total_files,
            synced_files=idx,
            transferred_mb=transferred_mb,
            last_file=fpath.name,
            last_milestone=new_milestone or (max(milestones_reached) if milestones_reached else None),
            completed=(idx == total_files),
        )
        if delay_seconds > 0 and idx < total_files:
            time.sleep(delay_seconds)

    result = {
        "ok": True,
        "dry_run": False,
        "auth_ready": True,
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "folder_name": folder_name,
        "folder_id": folder_id,
        "folder_url": folder_url,
        "total_files": total_files,
        "total_mb": round(transferred_mb, 3),
        "files": synced_results,
    }

    tmp_status = status_path.with_suffix(".tmp")
    tmp_status.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_status.replace(status_path)

    print("============================================================")
    print(f"GOOGLE DRIVE SYNC COMPLETED: {total_files} files ({transferred_mb:.2f} Mo)")
    print(f"Drive Folder URL: {folder_url}")
    print("============================================================\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync ILLIMMI Etape 1 LoRA JSONL datasets and manifest to Google Drive."
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=DEFAULT_SOURCE_DIR,
        help="Directory containing generated JSONL files and manifest.",
    )
    parser.add_argument(
        "--folder-name",
        type=str,
        default=DEFAULT_FOLDER_NAME,
        help="Target Google Drive folder name (default: ILLIMMI_LoRA_Datasets).",
    )
    parser.add_argument(
        "--parent-folder-id",
        type=str,
        default=None,
        help="Optional parent Google Drive folder ID.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview files, checksums, and auth readiness without uploading to Drive.",
    )
    parser.add_argument(
        "--only-pedagogy",
        action="store_true",
        help="Upload only the Etape 1 pedagogy/LoRA files (skip legacy certified_gemma_*.jsonl).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.0,
        help="Seconds to pause between Drive file uploads to respect per-minute API quotas (default: 1.0).",
    )
    args = parser.parse_args()

    res = sync_datasets(
        source_dir=args.source_dir,
        folder_name=args.folder_name,
        parent_folder_id=args.parent_folder_id,
        dry_run=args.dry_run,
        only_pedagogy=args.only_pedagogy,
        delay_seconds=max(0.0, args.delay),
    )
    if not res.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
