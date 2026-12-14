#!/usr/bin/env python3
"""
ILLIMMI Raw YouTube Teacher Transcript Ingester (Raw-Only, Resumable, Zero-429 Resilient)
=========================================================================================
Acquires REAL YouTube teacher transcripts ONLY (never produces final sanitized courses)
into:
    corpus_illimmi_1000/transcripts/raw/<ID>_<VIDEO_ID>.txt
    corpus_illimmi_1000/transcripts/raw/<ID>_meta.json

Triple-strategy resilient acquisition pipeline:
  1. Primary:   yt-dlp subtitle download (--write-auto-sub --write-sub, json3/vtt)
                parsed cleanly into raw spoken text (no timestamps/tags/rolling dupes).
  2. Secondary: youtube_transcript_api (v1.x .fetch() / .list()).
  3. Tertiary:  Local Whisper.cpp fallback (yt-dlp lightweight audio -> ffmpeg 16kHz WAV
                -> services/audio_service/speaker/whispercpp/Release/whisper-cli.exe)
                engaged automatically whenever YouTube timedtext returns HTTP 429 / IP block
                or when a video lacks text captions.

Design invariants:
  - Windows UTF-8 safe (stdout/stderr reconfiguration + UTF-8 atomic writes).
  - Resumable: skips any course ID that already has courses/<ID>/narration.txt
    OR already has transcripts/raw/<ID>_*.txt.
  - Video-ID deduplication across courses/, transcripts/raw/, and catalog.
  - Polite pacing (--delay, default 3.0s) and exponential backoff on 429/IP throttle.
  - Strictly read-only with respect to corpus_illimmi_1000/pedagogy/ and catalog files.
"""

from __future__ import annotations

import argparse
import html
import io
import json
import os
import queue
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Windows UTF-8 console safety
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if isinstance(_stream, io.TextIOWrapper):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

TOOLS_DIR = Path(__file__).resolve().parent
CORPUS_ROOT = TOOLS_DIR.parent
PROJECT_ROOT = CORPUS_ROOT.parent

DEFAULT_CATALOG_PATH = CORPUS_ROOT / "catalog" / "corpus_1000_full.json"
COURSES_DIR = CORPUS_ROOT / "courses"
RAW_DIR = CORPUS_ROOT / "transcripts" / "raw"

WHISPER_EXE = (
    PROJECT_ROOT
    / "services"
    / "audio_service"
    / "speaker"
    / "whispercpp"
    / "Release"
    / "whisper-cli.exe"
)
WHISPER_MODEL = (
    PROJECT_ROOT
    / "services"
    / "audio_service"
    / "speaker"
    / "whispercpp"
    / "models"
    / "ggml-small.bin"
)

MIN_VIDEO_DURATION_SECONDS = 60
MAX_CAPTION_DURATION_SECONDS = 3600
MIN_RAW_WORD_COUNT = 200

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

VTT_TIMESTAMP_RE = re.compile(
    r"^\s*\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}\s*-->\s*\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}"
)
VTT_INLINE_TAG_RE = re.compile(r"<[^>]+>")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{threading.get_ident()}")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)


def atomic_write_json(path: Path, payload: Any) -> None:
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def detect_language(course: Dict[str, Any]) -> str:
    subject = str(course.get("subject", "")).strip().lower()
    domain = str(course.get("domain", "")).strip().lower()
    cid = str(course.get("id", "")).strip().upper()
    if subject == "anglais" or "anglais" in domain or cid.startswith("LANG_EN_") or cid.startswith("ANG_"):
        return "en"
    return "fr"


def get_preferred_sub_langs(lang: str) -> List[str]:
    if lang == "en":
        return ["en", "en-US", "en-GB", "en-orig", "fr"]
    return ["fr", "fr-FR", "fr-orig", "fr-CA"]


def load_catalog(catalog_path: Path = DEFAULT_CATALOG_PATH) -> List[Dict[str, Any]]:
    if not catalog_path.exists():
        raise FileNotFoundError(f"Catalog not found: {catalog_path}")
    return json.loads(catalog_path.read_text(encoding="utf-8"))


def collect_completed_course_ids(
    courses_dir: Path = COURSES_DIR,
    raw_dir: Path = RAW_DIR,
) -> Set[str]:
    """Return course IDs that already have a certified narration.txt or a raw transcript."""
    done: Set[str] = set()

    if courses_dir.exists():
        for entry in courses_dir.iterdir():
            if entry.is_dir() and (entry / "narration.txt").exists():
                if (entry / "narration.txt").stat().st_size > 100:
                    done.add(entry.name)

    if raw_dir.exists():
        for tf in raw_dir.glob("*.txt"):
            # Expected format: <ID>_<VIDEO_ID>.txt (or <ID>_raw.txt)
            parts = tf.stem.rsplit("_", 1)
            if len(parts) == 2 and tf.stat().st_size > 100:
                done.add(parts[0])

    return done


def collect_used_video_ids(
    catalog: List[Dict[str, Any]],
    courses_dir: Path = COURSES_DIR,
    raw_dir: Path = RAW_DIR,
) -> Dict[str, str]:
    """Map youtube_video_id -> owning course_id to prevent video reuse across courses."""
    used: Dict[str, str] = {}

    for item in catalog:
        vid = (item.get("youtube_video_id") or "").strip()
        if len(vid) == 11:
            used.setdefault(vid, item["id"])

    if courses_dir.exists():
        for cdir in courses_dir.iterdir():
            if not cdir.is_dir():
                continue
            for meta_name in ("raw_source.json", "metadata.json"):
                mp = cdir / meta_name
                if mp.exists():
                    try:
                        data = json.loads(mp.read_text(encoding="utf-8"))
                        vid = (
                            data.get("video_id")
                            or data.get("youtube_video_id")
                            or (data.get("source_video") or {}).get("video_id")
                            or ""
                        ).strip()
                        if len(vid) == 11:
                            used.setdefault(vid, cdir.name)
                    except Exception:
                        pass

    if raw_dir.exists():
        for tf in raw_dir.glob("*.txt"):
            parts = tf.stem.rsplit("_", 1)
            if len(parts) == 2 and len(parts[1]) == 11:
                used.setdefault(parts[1], parts[0])
        for mf in raw_dir.glob("*_meta.json"):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
                vid = (data.get("youtube_video_id") or "").strip()
                cid = (data.get("id") or "").strip()
                if len(vid) == 11 and cid:
                    used.setdefault(vid, cid)
            except Exception:
                pass

    return used


def build_search_queries(course: Dict[str, Any]) -> List[str]:
    author = (course.get("author") or "").strip()
    level = (course.get("level") or "").strip()
    domain = (course.get("domain") or "").strip()
    subject = (course.get("subject") or "").strip()
    title = (course.get("title") or "").strip()

    clean_title = re.sub(r"[:\-–—()&/]", " ", title)
    core_words = [
        w for w in clean_title.split()
        if w.lower() not in STOP_WORDS_QUERY and len(w) > 1
    ]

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

    q_domain = f"{subject} {level} {domain} {' '.join(core_words[:4])}".strip()
    if q_domain and q_domain not in queries:
        queries.append(q_domain)

    return queries


# ---------------------------------------------------------------------------
# Subtitle parsers (json3 & WebVTT -> clean raw spoken text, NO pedagogy edit)
# ---------------------------------------------------------------------------
def parse_json3_subtitles(raw_json: str) -> str:
    data = json.loads(raw_json)
    chunks: List[str] = []
    for ev in data.get("events", []):
        segs = ev.get("segs")
        if not segs:
            continue
        piece = "".join(str(s.get("utf8", "")) for s in segs)
        piece = html.unescape(piece).replace("\n", " ").strip()
        if piece:
            chunks.append(piece)
    text = re.sub(r"\s+", " ", " ".join(chunks)).strip()
    return text


def parse_vtt_subtitles(raw_vtt: str) -> str:
    """Parse WebVTT stripping headers, cue timestamps, inline tags, and rolling duplicates."""
    lines_out: List[str] = []
    seen_recent: List[str] = []

    for raw_line in raw_vtt.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if (
            upper.startswith("WEBVTT")
            or upper.startswith("KIND:")
            or upper.startswith("LANGUAGE:")
            or upper.startswith("STYLE")
            or upper.startswith("NOTE")
        ):
            continue
        if VTT_TIMESTAMP_RE.match(line):
            continue
        if line.isdigit():
            continue

        cleaned = VTT_INLINE_TAG_RE.sub("", line)
        cleaned = html.unescape(cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            continue

        # Deduplicate YouTube rolling auto-caption lines
        if seen_recent and cleaned == seen_recent[-1]:
            continue
        if seen_recent and cleaned.startswith(seen_recent[-1]):
            delta = cleaned[len(seen_recent[-1]):].strip()
            seen_recent[-1] = cleaned
            if delta:
                lines_out.append(delta)
            continue
        if seen_recent and seen_recent[-1].endswith(cleaned):
            continue

        lines_out.append(cleaned)
        seen_recent.append(cleaned)
        if len(seen_recent) > 6:
            seen_recent.pop(0)

    return re.sub(r"\s+", " ", " ".join(lines_out)).strip()


def is_rate_limit_error(err: Exception) -> bool:
    name = type(err).__name__.lower()
    msg = str(err).lower()
    return any(
        tok in name or tok in msg
        for tok in (
            "429",
            "too many requests",
            "ipblocked",
            "requestblocked",
            "blocked",
            "rate limit",
        )
    )


# ---------------------------------------------------------------------------
# Strategy 1: yt-dlp subtitle download (json3 / vtt)
# ---------------------------------------------------------------------------
def fetch_captions_ytdlp(video_id: str, languages: List[str]) -> Tuple[Optional[str], bool]:
    """Returns (raw_text_or_None, rate_limited)."""
    import yt_dlp

    with tempfile.TemporaryDirectory(prefix="illimmi_sub_") as td:
        td_path = Path(td)
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "ignore_no_formats_error": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": languages[:3],
            "subtitlesformat": "json3/vtt/best",
            "socket_timeout": 20,
            "retries": 1,
            "outtmpl": str(td_path / "%(id)s.%(ext)s"),
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)
        except Exception as exc:
            if is_rate_limit_error(exc):
                return None, True
            return None, False

        sub_files = sorted(
            [p for p in td_path.iterdir() if p.is_file() and p.suffix.lower() in (".json3", ".vtt")],
            key=lambda p: (0 if p.suffix.lower() == ".json3" else 1, p.name),
        )
        for sf in sub_files:
            try:
                content = sf.read_text(encoding="utf-8", errors="replace")
                if sf.suffix.lower() == ".json3":
                    text = parse_json3_subtitles(content)
                else:
                    text = parse_vtt_subtitles(content)
                if len(text.split()) >= MIN_RAW_WORD_COUNT:
                    return text, False
            except Exception:
                continue

    return None, False


# ---------------------------------------------------------------------------
# Strategy 2: youtube_transcript_api fallback (v1.x .fetch()/.list())
# ---------------------------------------------------------------------------
def fetch_captions_yta(video_id: str, languages: List[str]) -> Tuple[Optional[str], bool]:
    """Returns (raw_text_or_None, rate_limited)."""
    from youtube_transcript_api import YouTubeTranscriptApi

    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            try:
                fetched = list(api.fetch(video_id, languages=languages))
            except Exception as first_err:
                if is_rate_limit_error(first_err):
                    return None, True
                tlist = api.list(video_id)
                chosen = None
                for pref in languages:
                    base = pref.lower().split("-")[0]
                    for t in tlist:
                        if t.language_code.lower().startswith(base):
                            chosen = t
                            break
                    if chosen:
                        break
                if chosen is None:
                    return None, False
                fetched = list(chosen.fetch())

            lines = [
                html.unescape(getattr(s, "text", "").replace("\n", " ")).strip()
                for s in fetched
                if getattr(s, "text", "").strip()
            ]
            text = re.sub(r"\s+", " ", " ".join(lines)).strip()
            if len(text.split()) >= MIN_RAW_WORD_COUNT:
                return text, False
            return None, False

        get_fn = getattr(YouTubeTranscriptApi, "get_transcript", None)
        if callable(get_fn):
            items = get_fn(video_id, languages=languages)
            lines = [
                html.unescape(str(it.get("text", "")).replace("\n", " ")).strip()
                for it in items
                if str(it.get("text", "")).strip()
            ]
            text = re.sub(r"\s+", " ", " ".join(lines)).strip()
            if len(text.split()) >= MIN_RAW_WORD_COUNT:
                return text, False
    except Exception as exc:
        if is_rate_limit_error(exc):
            return None, True
        return None, False

    return None, False


# ---------------------------------------------------------------------------
# Strategy 3: Lightweight yt-dlp HLS audio download + local Whisper.cpp ASR
# ---------------------------------------------------------------------------
def whisper_available() -> bool:
    return WHISPER_EXE.exists() and WHISPER_MODEL.exists()


def download_lightweight_audio(video_id: str, out_dir: Path, language: str = "fr") -> Optional[Path]:
    """Download original-language lightweight HLS audio stream (avoiding YouTube auto-dub tracks)."""
    import yt_dlp

    lang_prefix = (language or "fr").split("-")[0].lower()
    fmt = (
        f"worstaudio[protocol=m3u8_native][language^={lang_prefix}]/"
        f"worstaudio[language^={lang_prefix}]/"
        f"worstaudio[protocol=m3u8_native]/"
        f"worstaudio/bestaudio"
    )
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "format": fmt,
        "concurrent_fragment_downloads": 16,
        "retries": 3,
        "fragment_retries": 4,
        "socket_timeout": 20,
        "outtmpl": str(out_dir / f"{video_id}.%(ext)s"),
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)
    except Exception:
        return None

    candidates = [
        p for p in out_dir.iterdir()
        if p.is_file()
        and p.name.startswith(video_id)
        and not p.name.endswith(".part")
        and p.stat().st_size > 10_000
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
    return candidates[0]


def verify_transcript_quality(text: str, expected_lang: str) -> bool:
    """Reject language mismatches (auto-dub) and Whisper greedy repetition loops."""
    tokens = re.findall(r"[a-zàâäéèêëîïôöùûüç']+", text.lower())
    if len(tokens) < MIN_RAW_WORD_COUNT:
        return False
    # Reject 5+ consecutive repeated words (Whisper greedy loop)
    if re.search(r"\b(\w+)(?:[\s,]+(\1)){4,}\b", text.lower()):
        return False
    # Reject degenerate low-entropy output
    from collections import Counter
    _, top_cnt = Counter(tokens).most_common(1)[0]
    if top_cnt / len(tokens) > 0.22:
        return False
    if len(set(tokens)) / len(tokens) < 0.20:
        return False
    fr_markers = {"le", "la", "les", "de", "des", "du", "et", "est", "pour", "dans", "que", "qui", "une", "un", "pas", "donc", "sur", "avec", "nous", "vous", "on", "c'est"}
    en_markers = {"the", "and", "is", "are", "to", "of", "in", "that", "this", "for", "with", "you", "we", "it", "be", "have", "not", "so", "going"}
    fr_hits = sum(1 for t in tokens if t in fr_markers)
    en_hits = sum(1 for t in tokens if t in en_markers)
    if expected_lang == "fr":
        return fr_hits >= 15 and fr_hits >= en_hits * 1.5
    if expected_lang == "en":
        return en_hits >= 15 and en_hits >= fr_hits * 1.2
    return True


def verify_transcript_language(text: str, expected_lang: str) -> bool:
    return verify_transcript_quality(text, expected_lang)


def transcribe_audio_whisper(
    audio_path: Path,
    language: str,
    threads: int = 6,
    beam_size: int = 1,
    model_path: Path = WHISPER_MODEL,
) -> Optional[str]:
    """Convert audio to 16kHz mono WAV via ffmpeg and transcribe locally with whisper-cli.exe.
    Automatically retries with temperature fallback (without -nf) if greedy decoding loops."""
    wav_path = audio_path.with_name(f"{audio_path.stem}_16k.wav")
    out_base = audio_path.with_name(f"{audio_path.stem}_whisper")

    conv = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(wav_path),
        ],
        capture_output=True,
        text=True,
    )
    if conv.returncode != 0 or not wav_path.exists():
        return None

    for attempt_flags in (["-bs", str(beam_size), "-bo", str(beam_size), "-nf"], ["-bs", "2", "-bo", "2"]):
        w_cmd = [
            str(WHISPER_EXE),
            "-m",
            str(model_path),
            "-f",
            str(wav_path),
            "-l",
            language,
            "-t",
            str(threads),
            *attempt_flags,
            "-nt",
            "-otxt",
            "-of",
            str(out_base),
        ]
        res = subprocess.run(w_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        txt_file = out_base.with_suffix(".txt")
        if res.returncode != 0 or not txt_file.exists():
            continue

        raw = txt_file.read_text(encoding="utf-8", errors="replace")
        text = re.sub(r"\s+", " ", raw).strip()
        if verify_transcript_quality(text, language):
            return text
    return None


# ---------------------------------------------------------------------------
# Candidate Search & Ranking
# ---------------------------------------------------------------------------
def search_youtube_candidates(
    query: str,
    max_results: int = 8,
    max_duration: int = MAX_CAPTION_DURATION_SECONDS,
) -> List[Dict[str, Any]]:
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
            vid = (entry.get("id") or "").strip()
            if len(vid) != 11:
                continue
            dur = entry.get("duration")
            dur_val = float(dur) if isinstance(dur, (int, float)) else 0.0
            if dur_val > max_duration:
                continue
            if 0.0 < dur_val < MIN_VIDEO_DURATION_SECONDS:
                continue
            candidates.append(
                {
                    "video_id": vid,
                    "title": (entry.get("title") or "").strip(),
                    "channel": (entry.get("channel") or entry.get("uploader") or "").strip(),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "duration": dur_val,
                }
            )
    return candidates


def rank_candidates(
    candidates: List[Dict[str, Any]],
    course: Dict[str, Any],
    prefer_short_for_whisper: bool,
) -> List[Dict[str, Any]]:
    """Rank candidates by channel/author match and ideal pedagogical duration."""
    author_tokens = [t.lower() for t in (course.get("author") or "").split() if len(t) > 2]

    def score(c: Dict[str, Any]) -> Tuple[int, float]:
        channel_l = c["channel"].lower()
        title_l = c["title"].lower()
        author_hit = 1 if any(t in channel_l or t in title_l for t in author_tokens) else 0
        dur = c["duration"] or 360.0
        if prefer_short_for_whisper:
            # Sweet spot for Whisper speed + complete teacher lesson: 150s..480s (2.5–8 min)
            if 150 <= dur <= 480:
                dur_penalty = abs(dur - 280.0) / 100.0
            elif 90 <= dur <= 720:
                dur_penalty = 5.0 + abs(dur - 300.0) / 100.0
            else:
                dur_penalty = 15.0 + dur / 100.0
        else:
            # Captions mode: 3–18 min sweet spot
            dur_penalty = abs(dur - 480.0) / 200.0
        return (-author_hit, dur_penalty)

    return sorted(candidates, key=score)


# ---------------------------------------------------------------------------
# Main Resilient Orchestrator
# ---------------------------------------------------------------------------
class RawTranscriptIngester:
    def __init__(
        self,
        catalog_path: Path = DEFAULT_CATALOG_PATH,
        raw_dir: Path = RAW_DIR,
        courses_dir: Path = COURSES_DIR,
        delay: float = 3.0,
        timedtext_cooldown: float = 600.0,
        max_whisper_duration: int = 900,
        enable_whisper: bool = True,
        whisper_workers: int = 2,
        whisper_threads: int = 6,
        whisper_beam: int = 1,
        whisper_model: Path = WHISPER_MODEL,
    ) -> None:
        self.catalog_path = catalog_path
        self.raw_dir = raw_dir
        self.courses_dir = courses_dir
        self.delay = delay
        self.timedtext_cooldown = timedtext_cooldown
        self.max_whisper_duration = max_whisper_duration
        self.whisper_model = whisper_model
        self.enable_whisper = enable_whisper and WHISPER_EXE.exists() and self.whisper_model.exists()
        self.whisper_workers = max(1, whisper_workers)
        self.whisper_threads = max(1, whisper_threads)
        self.whisper_beam = max(1, whisper_beam)

        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.catalog = load_catalog(self.catalog_path)
        self.completed_ids = collect_completed_course_ids(self.courses_dir, self.raw_dir)
        self.used_videos = collect_used_video_ids(self.catalog, self.courses_dir, self.raw_dir)

        self._lock = threading.Lock()
        self._timedtext_cooldown_until: float = 0.0
        self._consecutive_429: int = 0
        self._last_net_ts: float = 0.0

    def _polite_wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait_needed = self.delay - (now - self._last_net_ts)
            if wait_needed > 0:
                jitter = random.uniform(0.0, 0.4)
                time.sleep(wait_needed + jitter)
            self._last_net_ts = time.monotonic()

    def _in_timedtext_cooldown(self) -> bool:
        with self._lock:
            return time.monotonic() < self._timedtext_cooldown_until

    def _record_timedtext_429(self) -> None:
        with self._lock:
            self._consecutive_429 += 1
            backoff = min(self.timedtext_cooldown, 30.0 * (2 ** min(self._consecutive_429 - 1, 5)))
            self._timedtext_cooldown_until = max(
                self._timedtext_cooldown_until,
                time.monotonic() + max(backoff, self.timedtext_cooldown if self.enable_whisper else backoff),
            )

    def _record_timedtext_ok(self) -> None:
        with self._lock:
            self._consecutive_429 = 0
            self._timedtext_cooldown_until = 0.0

    def _reserve_video(self, video_id: str, course_id: str) -> bool:
        with self._lock:
            owner = self.used_videos.get(video_id)
            if owner is not None and owner != course_id:
                return False
            self.used_videos[video_id] = course_id
            return True

    def _release_video(self, video_id: str, course_id: str) -> None:
        with self._lock:
            if self.used_videos.get(video_id) == course_id:
                del self.used_videos[video_id]

    def select_pending_courses(
        self,
        limit: int,
        explicit_ids: Optional[List[str]] = None,
        subjects: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        by_id = {c["id"]: c for c in self.catalog}
        selected: List[Dict[str, Any]] = []
        seen: Set[str] = set()

        # 1. Explicit priority IDs first
        if explicit_ids:
            for cid in explicit_ids:
                cid = cid.strip()
                if not cid or cid in seen or cid in self.completed_ids:
                    continue
                if cid in by_id:
                    selected.append(by_id[cid])
                    seen.add(cid)
                    if len(selected) >= limit:
                        return selected

        # 2. Remaining pending catalog courses
        subj_set = {s.strip().lower() for s in subjects} if subjects else None
        for c in self.catalog:
            cid = c["id"]
            if cid in seen or cid in self.completed_ids:
                continue
            if subj_set and str(c.get("subject", "")).strip().lower() not in subj_set:
                continue
            selected.append(c)
            seen.add(cid)
            if len(selected) >= limit:
                break

        return selected

    def find_candidate_for_course(self, course: Dict[str, Any]) -> List[Dict[str, Any]]:
        cid = course["id"]
        in_cooldown = self._in_timedtext_cooldown()
        max_dur = self.max_whisper_duration if (in_cooldown and self.enable_whisper) else MAX_CAPTION_DURATION_SECONDS

        # If catalog already carries a youtube_video_id, try it first
        preset_vid = (course.get("youtube_video_id") or "").strip()
        found: List[Dict[str, Any]] = []
        seen_vids: Set[str] = set()
        if len(preset_vid) == 11:
            found.append(
                {
                    "video_id": preset_vid,
                    "title": (course.get("youtube_video_title") or course.get("title") or "").strip(),
                    "channel": (course.get("youtube_channel") or course.get("author") or "").strip(),
                    "url": f"https://www.youtube.com/watch?v={preset_vid}",
                    "duration": 300.0,
                }
            )
            seen_vids.add(preset_vid)

        queries = build_search_queries(course)
        for q in queries[:3]:
            self._polite_wait()
            try:
                cands = search_youtube_candidates(q, max_results=8, max_duration=max_dur)
            except Exception:
                cands = []
            for c in cands:
                vid = c["video_id"]
                if vid in seen_vids:
                    continue
                with self._lock:
                    owner = self.used_videos.get(vid)
                if owner is not None and owner != cid:
                    continue
                seen_vids.add(vid)
                found.append(c)
            if len(found) >= 5:
                break

        return rank_candidates(found, course, prefer_short_for_whisper=in_cooldown and self.enable_whisper)

    def save_raw_result(
        self,
        course: Dict[str, Any],
        cand: Dict[str, Any],
        raw_text: str,
        method: str,
        lang: str,
    ) -> Dict[str, Any]:
        cid = course["id"]
        vid = cand["video_id"]
        word_count = len(raw_text.split())
        fetched_at = utc_now_iso()

        txt_path = self.raw_dir / f"{cid}_{vid}.txt"
        meta_path = self.raw_dir / f"{cid}_meta.json"

        meta = {
            "id": cid,
            "youtube_video_id": vid,
            "youtube_url": cand["url"] or f"https://www.youtube.com/watch?v={vid}",
            "youtube_channel": cand["channel"],
            "youtube_video_title": cand["title"],
            "raw_word_count": word_count,
            "fetched_at": fetched_at,
            "acquisition_method": method,
            "language": lang,
            "duration_seconds": int(cand.get("duration") or 0),
            "subject": course.get("subject", ""),
            "level": course.get("level", ""),
        }

        atomic_write_text(txt_path, raw_text)
        atomic_write_json(meta_path, meta)
        return meta

    def try_captions_only(
        self,
        course: Dict[str, Any],
        candidates: List[Dict[str, Any]],
        lang: str,
    ) -> Tuple[Optional[Tuple[Dict[str, Any], str, str]], bool]:
        """Try Primary (yt-dlp subs) and Secondary (youtube_transcript_api). Returns (result, hit_429)."""
        if self._in_timedtext_cooldown():
            return None, True

        sub_langs = get_preferred_sub_langs(lang)
        cid = course["id"]
        hit_429_any = False

        for cand in candidates[:4]:
            vid = cand["video_id"]
            if not self._reserve_video(vid, cid):
                continue

            # Primary: yt-dlp subtitles
            self._polite_wait()
            txt, rl1 = fetch_captions_ytdlp(vid, sub_langs)
            if txt and verify_transcript_language(txt, lang):
                self._record_timedtext_ok()
                return (cand, txt, "yt_dlp_subtitles"), False

            # Secondary: youtube_transcript_api
            txt2, rl2 = fetch_captions_yta(vid, sub_langs)
            if txt2 and verify_transcript_language(txt2, lang):
                self._record_timedtext_ok()
                return (cand, txt2, "youtube_transcript_api"), False

            self._release_video(vid, cid)

            if rl1 or rl2:
                hit_429_any = True
                self._record_timedtext_429()
                break

        return None, hit_429_any

    def run_batch(
        self,
        limit: int = 24,
        explicit_ids: Optional[List[str]] = None,
        subjects: Optional[List[str]] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        t_start = time.monotonic()
        targets = self.select_pending_courses(limit=limit, explicit_ids=explicit_ids, subjects=subjects)

        print(
            f"[ingester] Pending selected: {len(targets)} (requested={limit}) | "
            f"already_done={len(self.completed_ids)} | whisper_fallback={self.enable_whisper}",
            flush=True,
        )
        if dry_run:
            for c in targets:
                print(f"  DRY-RUN {c['id']} | {c['subject']} | {c['level']} | {c['search_query']}", flush=True)
            return {"acquired": [], "failed": [], "elapsed_sec": 0.0}

        acquired: List[Dict[str, Any]] = []
        failed: List[Dict[str, str]] = []
        method_counts: Dict[str, int] = {}

        # Queue of (course, cand, lang, tmp_dir, audio_path) for pipelined Whisper workers
        whisper_queue: "queue.Queue[Optional[Tuple[Dict[str, Any], Dict[str, Any], str, tempfile.TemporaryDirectory, Path]]]" = queue.Queue(
            maxsize=max(2, self.whisper_workers * 2)
        )
        results_lock = threading.Lock()

        def whisper_consumer(worker_idx: int) -> None:
            while True:
                item = whisper_queue.get()
                if item is None:
                    whisper_queue.task_done()
                    return
                course, cand, lang, tmp_dir, audio_path = item
                cid = course["id"]
                vid = cand["video_id"]
                w_t0 = time.monotonic()
                try:
                    raw_text = transcribe_audio_whisper(
                        audio_path,
                        language=lang,
                        threads=self.whisper_threads,
                        beam_size=self.whisper_beam,
                        model_path=self.whisper_model,
                    )
                    if raw_text:
                        meta = self.save_raw_result(course, cand, raw_text, "yt_dlp_audio_whisper_cpp", lang)
                        dt = time.monotonic() - w_t0
                        with results_lock:
                            acquired.append(meta)
                            method_counts["yt_dlp_audio_whisper_cpp"] = (
                                method_counts.get("yt_dlp_audio_whisper_cpp", 0) + 1
                            )
                            done_n = len(acquired)
                        print(
                            f"  [OK {done_n}/{len(targets)}] {cid} ({vid}) via whisper.cpp "
                            f"in {dt:.1f}s | {meta['raw_word_count']} words | \"{cand['title'][:50]}\"",
                            flush=True,
                        )
                    else:
                        self._release_video(vid, cid)
                        with results_lock:
                            failed.append({"id": cid, "reason": "whisper_empty_or_short"})
                        print(f"  [FAIL] {cid} ({vid}): whisper returned too few words", flush=True)
                except Exception as exc:
                    self._release_video(vid, cid)
                    with results_lock:
                        failed.append({"id": cid, "reason": f"whisper_err: {exc}"})
                    print(f"  [FAIL] {cid} ({vid}): {exc}", flush=True)
                finally:
                    try:
                        tmp_dir.cleanup()
                    except Exception:
                        pass
                    whisper_queue.task_done()

        consumers: List[threading.Thread] = []
        if self.enable_whisper:
            for idx in range(self.whisper_workers):
                t = threading.Thread(target=whisper_consumer, args=(idx,), daemon=True)
                t.start()
                consumers.append(t)

        # Producer loop: search candidates, try captions first, else prefetch audio into whisper_queue
        for idx, course in enumerate(targets, start=1):
            cid = course["id"]
            lang = detect_language(course)
            candidates = self.find_candidate_for_course(course)
            if not candidates:
                with results_lock:
                    failed.append({"id": cid, "reason": "no_youtube_candidates"})
                print(f"  [FAIL] {cid}: no YouTube candidates found", flush=True)
                continue

            # Step 1 & 2: Try yt-dlp subtitles & youtube_transcript_api (skipped while in 429 cooldown)
            cap_res, hit_429 = self.try_captions_only(course, candidates, lang)
            if cap_res is not None:
                cand, raw_text, method = cap_res
                meta = self.save_raw_result(course, cand, raw_text, method, lang)
                with results_lock:
                    acquired.append(meta)
                    method_counts[method] = method_counts.get(method, 0) + 1
                    done_n = len(acquired)
                print(
                    f"  [OK {done_n}/{len(targets)}] {cid} ({cand['video_id']}) via {method} "
                    f"| {meta['raw_word_count']} words | \"{cand['title'][:50]}\"",
                    flush=True,
                )
                continue

            if hit_429 and idx == 1 and self.enable_whisper:
                print(
                    f"  [INFO] YouTube timedtext returned HTTP 429; engaging local Whisper.cpp fallback "
                    f"(cooldown={int(self.timedtext_cooldown)}s, workers={self.whisper_workers}x{self.whisper_threads}t)",
                    flush=True,
                )

            # Step 3: Local Whisper.cpp resilient fallback
            if not self.enable_whisper:
                with results_lock:
                    failed.append({"id": cid, "reason": "captions_unavailable_or_429_and_whisper_disabled"})
                print(f"  [FAIL] {cid}: captions unavailable / 429 and whisper disabled", flush=True)
                continue

            # Filter candidates within whisper max duration and try downloading lightweight audio
            whisper_cands = [
                c for c in candidates
                if (c.get("duration") or 0) <= self.max_whisper_duration
            ] or candidates[:3]

            enqueued = False
            for cand in whisper_cands[:6]:
                vid = cand["video_id"]
                if not self._reserve_video(vid, cid):
                    continue
                tmp_dir = tempfile.TemporaryDirectory(prefix=f"illimmi_aud_{cid}_")
                dl_t0 = time.monotonic()
                audio_path = download_lightweight_audio(vid, Path(tmp_dir.name), language=lang)
                if audio_path is not None:
                    dl_dt = time.monotonic() - dl_t0
                    print(
                        f"  [DL {idx}/{len(targets)}] {cid} ({vid}, {int(cand.get('duration') or 0)}s) "
                        f"audio[{lang}] fetched in {dl_dt:.1f}s -> Whisper queue",
                        flush=True,
                    )
                    whisper_queue.put((course, cand, lang, tmp_dir, audio_path))
                    enqueued = True
                    break
                else:
                    tmp_dir.cleanup()
                    self._release_video(vid, cid)

            if not enqueued:
                with results_lock:
                    failed.append({"id": cid, "reason": "audio_download_failed"})
                print(f"  [FAIL] {cid}: audio download failed for top candidates", flush=True)

        # Drain Whisper pipeline cleanly
        for _ in consumers:
            whisper_queue.put(None)
        for t in consumers:
            t.join()

        elapsed = time.monotonic() - t_start
        acquired_ids = sorted(m["id"] for m in acquired)
        summary = {
            "requested": limit,
            "acquired_count": len(acquired),
            "failed_count": len(failed),
            "acquired_ids": acquired_ids,
            "failed": failed,
            "methods": method_counts,
            "total_raw_words": sum(m["raw_word_count"] for m in acquired),
            "elapsed_sec": round(elapsed, 1),
            "throughput_courses_per_min": round((len(acquired) / elapsed) * 60.0, 2) if elapsed > 0 else 0.0,
        }
        print(
            f"\n[ingester] DONE: {summary['acquired_count']}/{limit} acquired, "
            f"{summary['failed_count']} failed in {summary['elapsed_sec']}s "
            f"({summary['throughput_courses_per_min']} courses/min) | methods={method_counts}",
            flush=True,
        )
        return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="ILLIMMI Raw-Only YouTube Teacher Transcript Ingester"
    )
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH)
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--courses-dir", type=Path, default=COURSES_DIR)
    parser.add_argument("--limit", type=int, default=24, help="Number of fresh raw transcripts to fetch")
    parser.add_argument(
        "--ids",
        type=str,
        default="",
        help="Comma-separated priority course IDs (e.g. MATH_056,MATH_057,PHYS_002)",
    )
    parser.add_argument(
        "--subjects",
        type=str,
        default="",
        help="Optional comma-separated subjects filter",
    )
    parser.add_argument("--delay", type=float, default=3.0, help="Polite delay between YouTube requests (s)")
    parser.add_argument(
        "--timedtext-cooldown",
        type=float,
        default=600.0,
        help="Cooldown seconds after HTTP 429 on YouTube timedtext before re-probing captions",
    )
    parser.add_argument(
        "--max-whisper-duration",
        type=int,
        default=900,
        help="Max video duration in seconds when using local Whisper.cpp fallback",
    )
    parser.add_argument("--whisper-workers", type=int, default=2, help="Concurrent Whisper.cpp workers")
    parser.add_argument("--whisper-threads", type=int, default=6, help="CPU threads per Whisper.cpp worker")
    parser.add_argument("--whisper-beam", type=int, default=1, help="Whisper beam size (1=fast greedy)")
    parser.add_argument("--whisper-model", type=Path, default=WHISPER_MODEL, help="Path to Whisper.cpp ggml model")
    parser.add_argument("--no-whisper", action="store_true", help="Disable local Whisper.cpp fallback")
    parser.add_argument("--dry-run", action="store_true", help="List pending targets without fetching")
    args = parser.parse_args()

    explicit_ids = [x.strip() for x in args.ids.split(",") if x.strip()] if args.ids else None
    subjects = [x.strip() for x in args.subjects.split(",") if x.strip()] if args.subjects else None

    ingester = RawTranscriptIngester(
        catalog_path=args.catalog,
        raw_dir=args.raw_dir,
        courses_dir=args.courses_dir,
        delay=args.delay,
        timedtext_cooldown=args.timedtext_cooldown,
        max_whisper_duration=args.max_whisper_duration,
        enable_whisper=not args.no_whisper,
        whisper_workers=args.whisper_workers,
        whisper_threads=args.whisper_threads,
        whisper_beam=args.whisper_beam,
        whisper_model=args.whisper_model,
    )
    summary = ingester.run_batch(
        limit=args.limit,
        explicit_ids=explicit_ids,
        subjects=subjects,
        dry_run=args.dry_run,
    )
    return 0 if (args.dry_run or summary["acquired_count"] > 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
