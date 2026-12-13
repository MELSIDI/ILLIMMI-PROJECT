#!/usr/bin/env python3
"""
ILLIMMI Étape 1 — Fast Decoupled Pedagogy-Only Pipeline (Mode « Pédagogie seule »)
===================================================================================
Produces 1,000 clean, authentic teacher pedagogical narrations in:
    corpus_illimmi_1000/pedagogy/<COURSE_ID>.json
and tracks resumable state in:
    corpus_illimmi_1000/pedagogy/progress.json

Zero heavy media steps (NO .hc DSL compilation, NO Piper TTS, NO Whisper, NO PNG renders).
Harvests already-acquired local data first:
  1. Certified course narrations: corpus_illimmi_1000/courses/<ID>/narration.txt
  2. Cached transcripts: transcripts/processed/<ID>_transcript.json,
     courses/<ID>/raw_transcript.txt, transcripts/raw/<ID>_*.txt
  3. Live YouTube fetch (yt-dlp + youtube_transcript_api) with polite rate limiting,
     video-ID deduplication, and exponential backoff.
"""

import argparse
import io
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Windows console UTF-8 safety
if sys.platform == "win32":
    if isinstance(sys.stdout, io.TextIOWrapper):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if isinstance(sys.stderr, io.TextIOWrapper):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from transcript_sanitizer import TranscriptSanitizer

CORPUS_ROOT = TOOLS_DIR.parent
DEFAULT_CATALOG_PATH = CORPUS_ROOT / "catalog" / "corpus_1000_full.json"
COURSES_DIR = CORPUS_ROOT / "courses"
TRANSCRIPTS_RAW_DIR = CORPUS_ROOT / "transcripts" / "raw"
TRANSCRIPTS_PROCESSED_DIR = CORPUS_ROOT / "transcripts" / "processed"
DEFAULT_PEDAGOGY_DIR = CORPUS_ROOT / "pedagogy"

MAX_VIDEO_DURATION_SECONDS = 3600  # <= 1 hour
MIN_VIDEO_DURATION_SECONDS = 60    # skip Shorts
MIN_CLEAN_WORD_COUNT = 80

STOP_WORDS_QUERY = {
    "cours", "fondamental", "definitions", "définitions", "methode", "méthode",
    "pas", "comment", "resoudre", "résoudre", "un", "une", "probleme", "problème",
    "de", "du", "des", "la", "le", "les", "exemple", "guide", "guidé", "calcul",
    "detaille", "détaillé", "en", "pratique", "correction", "exercice", "classique",
    "entrainement", "entraînement", "lycee", "lycée", "type", "bac", "raisonnement",
    "plusieurs", "etapes", "étapes", "revision", "révision", "express", "fiche",
    "synthese", "synthèse", "tout", "retenir", "sur", "et", "dans", "pour", "avec",
    "notions", "clés", "regles", "règles", "fondamentales", "lois", "comprehensive",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def detect_language(course: Dict[str, Any]) -> str:
    subject = str(course.get("subject", "")).strip().lower()
    domain = str(course.get("domain", "")).strip().lower()
    if subject == "anglais" or "anglais" in domain or course.get("id", "").startswith("LANG_EN_"):
        return "en"
    return "fr"


def default_pedagogical_target(course: Dict[str, Any], language: str) -> str:
    title = course.get("title", "")
    domain = course.get("domain", "")
    level = course.get("level", "")
    if language == "en":
        return f"Understand and apply the key concepts and methods of {title} ({domain}, {level})."
    return f"Comprendre et maîtriser les notions clés et méthodes de : {title} ({domain}, {level})."


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{threading.get_ident()}")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def load_catalog(catalog_path: Path = DEFAULT_CATALOG_PATH) -> List[Dict[str, Any]]:
    if not catalog_path.exists():
        raise FileNotFoundError(f"Catalogue introuvable : {catalog_path}")
    with open(catalog_path, "r", encoding="utf-8") as f:
        return json.load(f)


def is_valid_pedagogy_file(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 100:
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        qc = data.get("quality_checks", {})
        return bool(
            data.get("id")
            and data.get("narration_pedagogique")
            and qc.get("passed") is True
        )
    except Exception:
        return False


def collect_used_video_ids(
    catalog: List[Dict[str, Any]],
    pedagogy_dir: Path,
    courses_dir: Path = COURSES_DIR,
    raw_dir: Path = TRANSCRIPTS_RAW_DIR,
) -> Dict[str, str]:
    """Return mapping {youtube_video_id: course_id} across all existing corpus sources."""
    used: Dict[str, str] = {}

    for item in catalog:
        vid = item.get("youtube_video_id")
        if vid and len(vid) == 11:
            used.setdefault(vid, item["id"])

    if pedagogy_dir.exists():
        for jf in pedagogy_dir.glob("*.json"):
            if jf.name == "progress.json":
                continue
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                vid = data.get("youtube_video_id")
                cid = data.get("id", jf.stem)
                if vid and len(vid) == 11:
                    used[vid] = cid
            except Exception:
                pass

    if courses_dir.exists():
        for cdir in courses_dir.iterdir():
            if not cdir.is_dir():
                continue
            for meta_name in ("raw_source.json", "metadata.json"):
                mp = cdir / meta_name
                if mp.exists():
                    try:
                        data = json.loads(mp.read_text(encoding="utf-8"))
                        vid = data.get("video_id") or data.get("source_video", {}).get("video_id")
                        if vid and len(vid) == 11:
                            used.setdefault(vid, cdir.name)
                    except Exception:
                        pass

    if raw_dir.exists():
        for tf in raw_dir.glob("*.txt"):
            parts = tf.stem.rsplit("_", 1)
            if len(parts) == 2 and len(parts[1]) == 11:
                used.setdefault(parts[1], parts[0])

    return used


def harvest_certified_course(
    course: Dict[str, Any],
    courses_dir: Path = COURSES_DIR,
) -> Optional[Dict[str, Any]]:
    """Priority 1: Harvest already-certified course narration from courses/<ID>/narration.txt."""
    course_id = course["id"]
    cdir = courses_dir / course_id
    narration_path = cdir / "narration.txt"
    if not narration_path.exists():
        return None

    narration_text = narration_path.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
    if len(narration_text.split()) < MIN_CLEAN_WORD_COUNT:
        return None

    lang = detect_language(course)
    meta: Dict[str, Any] = {}
    raw_src: Dict[str, Any] = {}

    if (cdir / "metadata.json").exists():
        try:
            meta = json.loads((cdir / "metadata.json").read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    if (cdir / "raw_source.json").exists():
        try:
            raw_src = json.loads((cdir / "raw_source.json").read_text(encoding="utf-8"))
        except Exception:
            raw_src = {}

    src_video = meta.get("source_video", {}) if isinstance(meta.get("source_video"), dict) else {}
    video_id = (
        raw_src.get("video_id")
        or src_video.get("video_id")
        or course.get("youtube_video_id")
        or ""
    )
    youtube_url = (
        raw_src.get("youtube_url")
        or src_video.get("youtube_url")
        or (f"https://www.youtube.com/watch?v={video_id}" if video_id else course.get("youtube_url", ""))
    )
    youtube_channel = (
        raw_src.get("channel")
        or src_video.get("channel")
        or course.get("youtube_channel")
        or course.get("author")
        or ""
    )
    youtube_video_title = (
        raw_src.get("title")
        or src_video.get("title")
        or course.get("youtube_video_title")
        or ""
    )

    raw_word_count = int(raw_src.get("raw_word_count") or 0)
    if raw_word_count == 0 and (cdir / "raw_transcript.txt").exists():
        raw_word_count = len((cdir / "raw_transcript.txt").read_text(encoding="utf-8").split())
    if raw_word_count == 0:
        raw_word_count = len(narration_text.split())

    # Verify quality; only re-sanitize if any check fails
    qc = TranscriptSanitizer.quality_audit(narration_text, language=lang, min_words=MIN_CLEAN_WORD_COUNT)
    if not qc["passed"]:
        narration_text = TranscriptSanitizer.sanitize(
            narration_text,
            course_title=course.get("title", ""),
            level=course.get("level", "Lycée"),
            language=lang,
            max_words=None,
            add_framing=False,
        )
        qc = TranscriptSanitizer.quality_audit(narration_text, language=lang, min_words=MIN_CLEAN_WORD_COUNT)

    ped_target = meta.get("pedagogical_target") or default_pedagogical_target(course, lang)

    return {
        "id": course_id,
        "title": course.get("title", ""),
        "subject": course.get("subject", ""),
        "level": course.get("level", ""),
        "domain": course.get("domain", ""),
        "pedagogical_target": ped_target,
        "language": lang,
        "source_type": "certified_course",
        "youtube_video_id": video_id,
        "youtube_url": youtube_url,
        "youtube_channel": youtube_channel,
        "youtube_video_title": youtube_video_title,
        "raw_word_count": raw_word_count,
        "clean_word_count": len(narration_text.split()),
        "narration_pedagogique": narration_text,
        "quality_checks": qc,
        "created_at": utc_now_iso(),
    }


def harvest_cached_transcript(
    course: Dict[str, Any],
    courses_dir: Path = COURSES_DIR,
    raw_dir: Path = TRANSCRIPTS_RAW_DIR,
    processed_dir: Path = TRANSCRIPTS_PROCESSED_DIR,
) -> Optional[Dict[str, Any]]:
    """Priority 2: Harvest locally cached raw/processed transcripts without network access."""
    course_id = course["id"]
    raw_text = ""
    video_id = course.get("youtube_video_id", "")
    youtube_url = course.get("youtube_url", "")
    youtube_channel = course.get("youtube_channel") or course.get("author", "")
    youtube_video_title = course.get("youtube_video_title", "")

    # 2a. transcripts/processed/<ID>_transcript.json
    proc_json = processed_dir / f"{course_id}_transcript.json"
    if proc_json.exists():
        try:
            pdata = json.loads(proc_json.read_text(encoding="utf-8"))
            cand_text = (pdata.get("full_text") or "").strip()
            if len(cand_text.split()) >= 60:
                raw_text = cand_text
                video_id = pdata.get("youtube_video_id") or video_id
                youtube_url = pdata.get("youtube_url") or youtube_url
                youtube_channel = pdata.get("youtube_channel") or youtube_channel
                youtube_video_title = pdata.get("youtube_video_title") or youtube_video_title
        except Exception:
            pass

    # 2b. courses/<ID>/raw_transcript.txt
    if not raw_text:
        course_raw = courses_dir / course_id / "raw_transcript.txt"
        if course_raw.exists():
            cand_text = course_raw.read_text(encoding="utf-8").strip()
            if len(cand_text.split()) >= 60:
                raw_text = cand_text
                src_file = courses_dir / course_id / "raw_source.json"
                if src_file.exists():
                    try:
                        sdata = json.loads(src_file.read_text(encoding="utf-8"))
                        video_id = sdata.get("video_id") or video_id
                        youtube_url = sdata.get("youtube_url") or youtube_url
                        youtube_channel = sdata.get("channel") or youtube_channel
                        youtube_video_title = sdata.get("title") or youtube_video_title
                    except Exception:
                        pass

    # 2c. transcripts/raw/<ID>_*.txt
    if not raw_text and raw_dir.exists():
        matches = sorted(raw_dir.glob(f"{course_id}_*.txt"))
        for m in matches:
            cand_text = m.read_text(encoding="utf-8").strip()
            if len(cand_text.split()) >= 60:
                raw_text = cand_text
                suffix = m.stem[len(course_id) + 1 :]
                if len(suffix) == 11:
                    video_id = suffix
                break

    if not raw_text:
        return None

    if video_id and not youtube_url:
        youtube_url = f"https://www.youtube.com/watch?v={video_id}"

    return build_pedagogy_record_from_raw(
        course=course,
        raw_text=raw_text,
        source_type="cached_transcript",
        youtube_video_id=video_id,
        youtube_url=youtube_url,
        youtube_channel=youtube_channel,
        youtube_video_title=youtube_video_title,
    )


def build_pedagogy_record_from_raw(
    course: Dict[str, Any],
    raw_text: str,
    source_type: str,
    youtube_video_id: str,
    youtube_url: str,
    youtube_channel: str,
    youtube_video_title: str,
) -> Dict[str, Any]:
    lang = detect_language(course)
    raw_wc = len(raw_text.split())
    cleaned = TranscriptSanitizer.sanitize(
        raw_text,
        course_title=course.get("title", ""),
        level=course.get("level", "Lycée"),
        language=lang,
        max_words=None,
        add_framing=False,
    )
    qc = TranscriptSanitizer.quality_audit(cleaned, language=lang, min_words=MIN_CLEAN_WORD_COUNT)

    return {
        "id": course["id"],
        "title": course.get("title", ""),
        "subject": course.get("subject", ""),
        "level": course.get("level", ""),
        "domain": course.get("domain", ""),
        "pedagogical_target": default_pedagogical_target(course, lang),
        "language": lang,
        "source_type": source_type,
        "youtube_video_id": youtube_video_id,
        "youtube_url": youtube_url or (f"https://www.youtube.com/watch?v={youtube_video_id}" if youtube_video_id else ""),
        "youtube_channel": youtube_channel,
        "youtube_video_title": youtube_video_title,
        "raw_word_count": raw_wc,
        "clean_word_count": len(cleaned.split()),
        "narration_pedagogique": cleaned,
        "quality_checks": qc,
        "created_at": utc_now_iso(),
    }


# ---------------------------------------------------------------------------
# Live YouTube Fetching (yt-dlp in-process + youtube_transcript_api v1.x/0.6)
# ---------------------------------------------------------------------------
def build_search_queries(course: Dict[str, Any]) -> List[str]:
    author = (course.get("author") or "").strip()
    level = (course.get("level") or "").strip()
    domain = (course.get("domain") or "").strip()
    subject = (course.get("subject") or "").strip()
    title = (course.get("title") or "").strip()

    clean_title = re.sub(r"[:\-–—()&]", " ", title)
    core_words = [w for w in clean_title.split() if w.lower() not in STOP_WORDS_QUERY and len(w) > 1]

    queries: List[str] = []
    raw_sq = (course.get("search_query") or "").strip()
    if raw_sq:
        queries.append(raw_sq)

    q_author = f"{author} {level} {' '.join(core_words[:5])}".strip()
    if q_author and q_author not in queries:
        queries.append(q_author)

    q_broad = f"cours {subject} {level} {' '.join(core_words[:5])}".strip()
    if q_broad and q_broad not in queries:
        queries.append(q_broad)

    q_domain = f"{domain} {' '.join(core_words[:5])}".strip()
    if q_domain and q_domain not in queries:
        queries.append(q_domain)

    return queries


def search_youtube_candidates(query: str, max_results: int = 6) -> List[Dict[str, Any]]:
    import yt_dlp

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "default_search": f"ytsearch{max_results}",
        "noplaylist": True,
        "socket_timeout": 20,
    }
    candidates: List[Dict[str, Any]] = []
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(f"ytsearch{max_results}:{query}", download=False)
        entries = (info or {}).get("entries") or []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid = entry.get("id")
            if not vid or len(vid) != 11:
                continue
            dur = entry.get("duration")
            dur_val = float(dur) if isinstance(dur, (int, float)) else 0.0
            if dur_val > MAX_VIDEO_DURATION_SECONDS:
                continue
            if 0.0 < dur_val < MIN_VIDEO_DURATION_SECONDS:
                continue
            candidates.append({
                "video_id": vid,
                "title": entry.get("title") or "",
                "channel": entry.get("channel") or entry.get("uploader") or "",
                "url": f"https://www.youtube.com/watch?v={vid}",
                "duration": dur_val,
            })
    return candidates


def fetch_transcript_text(video_id: str, languages: List[str], max_retries: int = 2) -> Tuple[Optional[str], float, bool]:
    """
    Fetch transcript text for `video_id`.
    Returns (text_or_None, span_end_seconds, rate_limited_flag).
    Compatible with youtube_transcript_api >= 1.0 (.fetch / .list) and 0.6.x (.get_transcript).
    """
    from youtube_transcript_api import YouTubeTranscriptApi

    rate_limited = False
    for attempt in range(max_retries + 1):
        try:
            api = YouTubeTranscriptApi()
            if hasattr(api, "fetch"):
                # Fast path: 1 HTTP call for preferred language
                try:
                    fetched = list(api.fetch(video_id, languages=languages))
                except Exception as first_err:
                    err_name = type(first_err).__name__.lower()
                    err_str = str(first_err).lower()
                    if any(k in err_name or k in err_str for k in ("blocked", "too many requests", "429", "ipblocked", "requestblocked")):
                        raise first_err
                    # Fallback: inspect list() for any regional variant (e.g. fr-FR, en-GB)
                    tlist = api.list(video_id)
                    chosen = None
                    for pref in languages:
                        for t in tlist:
                            if t.language_code.lower().startswith(pref.lower().split("-")[0]):
                                chosen = t
                                break
                        if chosen:
                            break
                    if chosen is None:
                        return None, 0.0, False
                    fetched = list(chosen.fetch())

                lines = [getattr(s, "text", "").strip() for s in fetched if getattr(s, "text", "").strip()]
                span_end = 0.0
                if fetched:
                    last = fetched[-1]
                    span_end = float(getattr(last, "start", 0.0) or 0.0) + float(getattr(last, "duration", 0.0) or 0.0)
                return (" ".join(lines) if lines else None), span_end, False

            # Legacy youtube_transcript_api 0.6.x fallback
            get_fn = getattr(YouTubeTranscriptApi, "get_transcript", None)
            if callable(get_fn):
                items = get_fn(video_id, languages=languages)
                lines = [str(it.get("text", "")).strip() for it in items if str(it.get("text", "")).strip()]
                span_end = 0.0
                if items:
                    last = items[-1]
                    span_end = float(last.get("start", 0.0) or 0.0) + float(last.get("duration", 0.0) or 0.0)
                return (" ".join(lines) if lines else None), span_end, False

            return None, 0.0, False

        except Exception as exc:
            err_name = type(exc).__name__.lower()
            err_str = str(exc).lower()
            if any(k in err_name or k in err_str for k in ("blocked", "too many requests", "429", "ipblocked", "requestblocked")):
                rate_limited = True
                if attempt < max_retries:
                    backoff = (3.0 * (2 ** attempt)) + random.uniform(0.5, 2.0)
                    time.sleep(backoff)
                    continue
                return None, 0.0, True
            # NoTranscriptFound / TranscriptsDisabled / VideoUnavailable -> move to next candidate
            return None, 0.0, False

    return None, 0.0, rate_limited


class PoliteRateLimiter:
    """Thread-safe global rate limiter to prevent concurrent burst requests."""

    def __init__(self, min_interval: float = 1.0):
        self.min_interval = max(0.0, float(min_interval))
        self._lock = threading.Lock()
        self._last_ts = 0.0

    def wait(self) -> None:
        if self.min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            target = self._last_ts + self.min_interval * random.uniform(0.8, 1.2)
            sleep_for = target - now
            if sleep_for > 0:
                time.sleep(sleep_for)
            self._last_ts = time.monotonic()


def fetch_live_youtube_course(
    course: Dict[str, Any],
    used_vids: Dict[str, str],
    used_lock: threading.Lock,
    delay: float = 1.0,
    raw_dir: Path = TRANSCRIPTS_RAW_DIR,
    rate_limiter: Optional[PoliteRateLimiter] = None,
    stop_event: Optional[threading.Event] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Priority 3: Live search + transcript acquisition + sanitization for a single course."""
    if stop_event and stop_event.is_set():
        return None, "Skipped: YouTube rate-limit circuit breaker active"

    course_id = course["id"]
    lang = detect_language(course)
    lang_prefs = ["en", "en-GB", "en-US"] if lang == "en" else ["fr", "fr-FR"]

    if rate_limiter is not None:
        rate_limiter.wait()
    elif delay > 0:
        time.sleep(delay * random.uniform(0.7, 1.3))

    # 3a. Try catalog's direct youtube_video_id first if present and unused
    direct_vid = (course.get("youtube_video_id") or "").strip()
    if direct_vid and len(direct_vid) == 11:
        with used_lock:
            owner = used_vids.get(direct_vid)
            can_use = owner is None or owner == course_id
        if can_use:
            raw_txt, span_end, rate_limited = fetch_transcript_text(direct_vid, lang_prefs)
            if rate_limited:
                return None, "YouTube rate-limited / IP blocked"
            if raw_txt and span_end <= MAX_VIDEO_DURATION_SECONDS and len(raw_txt.split()) >= MIN_CLEAN_WORD_COUNT:
                rec = build_pedagogy_record_from_raw(
                    course=course,
                    raw_text=raw_txt,
                    source_type="youtube_live",
                    youtube_video_id=direct_vid,
                    youtube_url=f"https://www.youtube.com/watch?v={direct_vid}",
                    youtube_channel=course.get("youtube_channel") or course.get("author", ""),
                    youtube_video_title=course.get("youtube_video_title") or course.get("title", ""),
                )
                if rec["quality_checks"]["passed"]:
                    with used_lock:
                        used_vids[direct_vid] = course_id
                    _cache_raw_transcript(raw_dir, course_id, direct_vid, raw_txt)
                    return rec, "ok"

    # 3b. Search candidates via yt-dlp across progressively broader queries
    queries = build_search_queries(course)
    seen_in_course: Set[str] = set()

    for q_idx, query in enumerate(queries):
        if q_idx > 0 and delay > 0:
            time.sleep(delay * random.uniform(0.4, 0.8))
        try:
            candidates = search_youtube_candidates(query, max_results=6)
        except Exception as exc:
            if q_idx == len(queries) - 1:
                return None, f"yt-dlp search error: {exc}"
            continue

        for cand in candidates:
            vid = cand["video_id"]
            if vid in seen_in_course:
                continue
            seen_in_course.add(vid)

            with used_lock:
                owner = used_vids.get(vid)
                if owner is not None and owner != course_id:
                    continue

            raw_txt, span_end, rate_limited = fetch_transcript_text(vid, lang_prefs)
            if rate_limited:
                return None, "YouTube rate-limited / IP blocked"
            if not raw_txt:
                continue
            if span_end > MAX_VIDEO_DURATION_SECONDS:
                continue
            if len(raw_txt.split()) < MIN_CLEAN_WORD_COUNT:
                continue

            rec = build_pedagogy_record_from_raw(
                course=course,
                raw_text=raw_txt,
                source_type="youtube_live",
                youtube_video_id=vid,
                youtube_url=cand["url"],
                youtube_channel=cand["channel"] or course.get("author", ""),
                youtube_video_title=cand["title"],
            )
            if not rec["quality_checks"]["passed"]:
                continue

            # Reserve video ID atomically
            with used_lock:
                if vid in used_vids and used_vids[vid] != course_id:
                    continue
                used_vids[vid] = course_id

            _cache_raw_transcript(raw_dir, course_id, vid, raw_txt)
            return rec, "ok"

    return None, f"No valid deduplicated YouTube transcript found across {len(queries)} queries"


def _cache_raw_transcript(raw_dir: Path, course_id: str, video_id: str, raw_text: str) -> None:
    try:
        raw_dir.mkdir(parents=True, exist_ok=True)
        out = raw_dir / f"{course_id}_{video_id}.txt"
        out.write_text(raw_text.strip() + "\n", encoding="utf-8")
    except Exception:
        pass


def rebuild_progress_snapshot(
    pedagogy_dir: Path,
    catalog_total: int,
    failed_ids: Dict[str, str],
    runs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    completed_ids: Dict[str, Any] = {}
    by_source: Dict[str, int] = {"certified_course": 0, "cached_transcript": 0, "youtube_live": 0}
    by_subject: Dict[str, int] = {}
    total_passed = 0

    if pedagogy_dir.exists():
        for jf in sorted(pedagogy_dir.glob("*.json")):
            if jf.name == "progress.json":
                continue
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                cid = data.get("id", jf.stem)
                st = data.get("source_type", "unknown")
                subj = data.get("subject", "unknown")
                qc = data.get("quality_checks", {})
                passed = bool(qc.get("passed"))
                if passed:
                    total_passed += 1
                by_source[st] = by_source.get(st, 0) + 1
                by_subject[subj] = by_subject.get(subj, 0) + 1
                completed_ids[cid] = {
                    "source_type": st,
                    "subject": subj,
                    "youtube_video_id": data.get("youtube_video_id", ""),
                    "clean_word_count": data.get("clean_word_count", 0),
                    "score": qc.get("score", 0.0),
                    "passed": passed,
                }
            except Exception:
                continue

    # Remove from failed_ids anything that is now completed
    clean_failed = {k: v for k, v in failed_ids.items() if k not in completed_ids}

    return {
        "updated_at": utc_now_iso(),
        "catalog_total": catalog_total,
        "total_completed": len(completed_ids),
        "total_passed": total_passed,
        "total_failed": len(clean_failed),
        "by_source_type": by_source,
        "by_subject": by_subject,
        "completed_ids": completed_ids,
        "failed_ids": clean_failed,
        "runs": runs[-50:],
    }


def load_existing_progress(progress_path: Path) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    if progress_path.exists():
        try:
            data = json.loads(progress_path.read_text(encoding="utf-8"))
            return dict(data.get("failed_ids", {})), list(data.get("runs", []))
        except Exception:
            pass
    return {}, []


def run_pipeline(
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    output_dir: Path = DEFAULT_PEDAGOGY_DIR,
    courses_dir: Path = COURSES_DIR,
    raw_dir: Path = TRANSCRIPTS_RAW_DIR,
    processed_dir: Path = TRANSCRIPTS_PROCESSED_DIR,
    limit: Optional[int] = None,
    resume: bool = False,
    from_cache_only: bool = False,
    workers: int = 4,
    subject: Optional[str] = None,
    delay: float = 1.0,
    overwrite: bool = False,
    course_id: Optional[str] = None,
) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    progress_path = output_dir / "progress.json"

    catalog = load_catalog(catalog_path)
    failed_ids, runs = load_existing_progress(progress_path)

    # Filter catalog
    targets = list(catalog)
    if course_id:
        targets = [c for c in targets if c["id"] == course_id]
        if not targets:
            raise ValueError(f"Course ID not found in catalog: {course_id}")
    elif subject:
        subj_low = subject.strip().lower()
        targets = [c for c in targets if subj_low in str(c.get("subject", "")).lower()]

    # Resume skip filter (unless --overwrite)
    skipped = 0
    if resume and not overwrite:
        pending = []
        for c in targets:
            out_path = output_dir / f"{c['id']}.json"
            if is_valid_pedagogy_file(out_path):
                skipped += 1
                continue
            pending.append(c)
        targets = pending

    # In --from-cache-only mode, pre-filter to courses that have local data so --limit counts meaningful items
    if from_cache_only:
        cached_targets = []
        for c in targets:
            cid = c["id"]
            has_certified = (courses_dir / cid / "narration.txt").exists()
            has_proc = (processed_dir / f"{cid}_transcript.json").exists()
            has_course_raw = (courses_dir / cid / "raw_transcript.txt").exists()
            has_raw_glob = raw_dir.exists() and any(raw_dir.glob(f"{cid}_*.txt"))
            if has_certified or has_proc or has_course_raw or has_raw_glob:
                cached_targets.append(c)
        targets = cached_targets

    if limit is not None and limit >= 0:
        targets = targets[:limit]

    used_vids = collect_used_video_ids(catalog, output_dir, courses_dir, raw_dir)
    used_lock = threading.Lock()
    progress_lock = threading.Lock()
    rate_limiter = PoliteRateLimiter(min_interval=delay)
    stop_event = threading.Event()
    consecutive_rate_limits = 0
    max_consecutive_rate_limits = 4

    mode_label = "cache_only" if from_cache_only else "live"
    print("=" * 72)
    print(f"ILLIMMI PEDAGOGY-ONLY PIPELINE | mode={mode_label} | targets={len(targets)} | skipped={skipped}")
    print(f"Output: {output_dir} | workers={workers} | delay={delay}s | resume={resume} | overwrite={overwrite}")
    print("=" * 72)

    if not targets:
        snapshot = rebuild_progress_snapshot(output_dir, len(catalog), failed_ids, runs)
        atomic_write_json(progress_path, snapshot)
        print(f"Nothing to process. Total completed in {output_dir}: {snapshot['total_completed']}/{len(catalog)}")
        return {
            "attempted": 0,
            "succeeded": 0,
            "failed": 0,
            "skipped": skipped,
            "elapsed_seconds": 0.0,
            "total_completed": snapshot["total_completed"],
            "by_source_type": snapshot["by_source_type"],
        }

    t0 = time.time()
    succeeded = 0
    failed = 0
    source_counts = {"certified_course": 0, "cached_transcript": 0, "youtube_live": 0}

    def _process_one(c: Dict[str, Any]) -> Tuple[str, bool, str, Optional[str]]:
        cid = c["id"]
        out_path = output_dir / f"{cid}.json"
        err_msg = ""

        # 1. Certified course (only accept if it passes quality gate)
        rec = harvest_certified_course(c, courses_dir=courses_dir)
        if rec is not None and not rec["quality_checks"].get("passed"):
            failed_checks = [
                k for k, v in rec["quality_checks"].items() if isinstance(v, bool) and not v and k != "passed"
            ]
            err_msg = f"Certified course failed quality checks: {', '.join(failed_checks)}"
            rec = None

        # 2. Cached transcript (only accept if it passes quality gate; otherwise fall through to live)
        if rec is None:
            cached_rec = harvest_cached_transcript(
                c, courses_dir=courses_dir, raw_dir=raw_dir, processed_dir=processed_dir
            )
            if cached_rec is not None:
                if cached_rec["quality_checks"].get("passed"):
                    rec = cached_rec
                else:
                    failed_checks = [
                        k for k, v in cached_rec["quality_checks"].items()
                        if isinstance(v, bool) and not v and k != "passed"
                    ]
                    err_msg = f"Cached transcript failed quality checks: {', '.join(failed_checks)}"

        # 3. Live YouTube
        if rec is None:
            if from_cache_only:
                return cid, False, err_msg or "No local cache available", None
            rec, live_err = fetch_live_youtube_course(
                c,
                used_vids=used_vids,
                used_lock=used_lock,
                delay=delay,
                raw_dir=raw_dir,
                rate_limiter=rate_limiter,
                stop_event=stop_event,
            )
            if rec is None:
                err_msg = live_err or err_msg

        if rec is None:
            return cid, False, err_msg or "Failed to acquire transcript", None

        # Final hard quality gate before writing or reporting OK
        if not rec.get("quality_checks", {}).get("passed"):
            failed_checks = [
                k for k, v in rec.get("quality_checks", {}).items()
                if isinstance(v, bool) and not v and k != "passed"
            ]
            return cid, False, f"Quality gate rejected record: {', '.join(failed_checks)}", None

        atomic_write_json(out_path, rec)
        st = rec["source_type"]
        wc = rec["clean_word_count"]
        sc = rec["quality_checks"]["score"]
        vid = rec["youtube_video_id"]
        return cid, True, f"{st} | vid={vid} | {wc} words | score={sc}", st

    effective_workers = max(1, workers)
    if from_cache_only:
        effective_workers = min(effective_workers, 8)

    with ThreadPoolExecutor(max_workers=effective_workers) as executor:
        future_map = {executor.submit(_process_one, c): c for c in targets}
        for idx, fut in enumerate(as_completed(future_map), start=1):
            c = future_map[fut]
            cid = c["id"]
            try:
                _, ok, msg, st = fut.result()
            except Exception as exc:
                ok, msg, st = False, f"Unhandled error: {exc}", None

            with progress_lock:
                if ok:
                    succeeded += 1
                    consecutive_rate_limits = 0
                    if st:
                        source_counts[st] = source_counts.get(st, 0) + 1
                    failed_ids.pop(cid, None)
                    print(f"[{idx:04d}/{len(targets):04d}] [OK]   {cid}: {msg}")
                else:
                    failed += 1
                    failed_ids[cid] = msg
                    print(f"[{idx:04d}/{len(targets):04d}] [FAIL] {cid}: {msg}")
                    if "rate-limited" in msg.lower() or "ip blocked" in msg.lower():
                        consecutive_rate_limits += 1
                        if consecutive_rate_limits >= max_consecutive_rate_limits and not stop_event.is_set():
                            stop_event.set()
                            print(
                                "[CIRCUIT BREAKER] Consecutive YouTube rate limits detected; "
                                "stopping live fetches cleanly. Re-run with --resume after cooldown."
                            )

                if idx % 10 == 0 or idx == len(targets):
                    snapshot = rebuild_progress_snapshot(output_dir, len(catalog), failed_ids, runs)
                    atomic_write_json(progress_path, snapshot)

    elapsed = round(time.time() - t0, 2)
    cpm = round((succeeded / elapsed) * 60.0, 2) if elapsed > 0 and succeeded > 0 else 0.0

    runs.append({
        "timestamp": utc_now_iso(),
        "mode": mode_label,
        "attempted": len(targets),
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "by_source_type": source_counts,
        "elapsed_seconds": elapsed,
        "courses_per_minute": cpm,
    })

    final_snapshot = rebuild_progress_snapshot(output_dir, len(catalog), failed_ids, runs)
    atomic_write_json(progress_path, final_snapshot)

    print("\n" + "=" * 72)
    print(f"RUN COMPLETE ({mode_label}): {succeeded}/{len(targets)} succeeded | {failed} failed | {elapsed}s ({cpm} courses/min)")
    print(f"TOTAL IN CORPUS: {final_snapshot['total_completed']} / {len(catalog)} (passed: {final_snapshot['total_passed']})")
    print(f"By source: {final_snapshot['by_source_type']}")
    print(f"By subject: {final_snapshot['by_subject']}")
    print("=" * 72)

    return {
        "attempted": len(targets),
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "elapsed_seconds": elapsed,
        "courses_per_minute": cpm,
        "total_completed": final_snapshot["total_completed"],
        "total_passed": final_snapshot["total_passed"],
        "by_source_type": final_snapshot["by_source_type"],
        "by_subject": final_snapshot["by_subject"],
    }


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ILLIMMI Fast Pedagogy-Only Pipeline (Mode Pédagogie seule)"
    )
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of courses to process")
    parser.add_argument("--resume", action="store_true", help="Skip courses already completed & valid in pedagogy/")
    parser.add_argument("--from-cache-only", action="store_true", help="Only process existing certified courses and cached transcripts (no network)")
    parser.add_argument("--workers", type=int, default=4, help="Concurrent workers (default: 4)")
    parser.add_argument("--subject", type=str, default=None, help="Filter by subject (e.g. Mathématiques, Physique-Chimie, Français, Anglais)")
    parser.add_argument("--delay", type=float, default=1.0, help="Polite per-worker delay in seconds before live YouTube fetches (default: 1.0)")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing pedagogy/<ID>.json files")
    parser.add_argument("--id", type=str, default=None, help="Process a single specific course ID (e.g. MATH_046)")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH, help="Optional path to catalog JSON")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_PEDAGOGY_DIR, help="Optional output directory")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> None:
    args = parse_args(argv)
    run_pipeline(
        catalog_path=args.catalog,
        output_dir=args.output_dir,
        limit=args.limit,
        resume=args.resume,
        from_cache_only=args.from_cache_only,
        workers=args.workers,
        subject=args.subject,
        delay=args.delay,
        overwrite=args.overwrite,
        course_id=args.id,
    )


if __name__ == "__main__":
    main()
