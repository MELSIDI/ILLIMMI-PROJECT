#!/usr/bin/env python3
"""
export_pedagogy_lora.py - ILLIMMI Etape 1 LoRA Dataset Exporter (Unsloth / TRL SFT).

Exports clean Chat SFT JSONL datasets under `corpus_illimmi_1000/training_data/`:
  1. `pedagogy_1000_lora.jsonl`
     Pure oral pedagogical teacher narrations from `corpus_illimmi_1000/pedagogy/*.json`
     (with optional fallback to `corpus_illimmi_1000/courses/*/narration.txt`).
  2. `certified_hc_exemplars_lora.jsonl`
     All certified `.hc` courses from `corpus_illimmi_1000/courses/*/`
     (user prompt + metadata + narration -> Hypercourse `.hc` script).
  3. `illimmi_lora_combined.jsonl`
     Combined dataset (pedagogy + certified `.hc` exemplars), plus optional
     deterministic train/val splits when `--val-ratio > 0`.
  4. `pedagogy_dataset_manifest.json`
     Rich statistics (counts by source/subject/level/language, word counts,
     strict quality audit, and SHA-256 checksums for every exported file).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import random
import re
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8")

ROOT_DIR = Path(__file__).resolve().parent.parent
PEDAGOGY_DIR = ROOT_DIR / "pedagogy"
COURSES_DIR = ROOT_DIR / "courses"
DEFAULT_OUT_DIR = ROOT_DIR / "training_data"

SYSTEM_PROMPT_PEDAGOGY_FR = (
    "Tu es ILLIMMI, un professeur de lycée bienveillant, rigoureux et passionné. "
    "Tu rédiges la narration orale complète d'un cours pédagogique destiné à être écouté "
    "par un élève et synchronisé sur un tableau blanc interactif. "
    "Structure ton explication en paragraphes naturels et fluides : accroche claire, "
    "exemples concrets avant la généralisation, méthode pas à pas, mise en garde sur les "
    "erreurs fréquentes, et synthèse finale. "
    "Règle absolue : écris UNIQUEMENT du texte parlé naturel, sans aucun code LaTeX brut "
    "($...$, \\frac, \\vec, \\sqrt), sans balises Markdown (**, #, ```) et sans formule "
    "promotionnelle. Prononce toutes les expressions mathématiques en français naturel "
    "(ex: 'x au carré', 'vecteur AB', 'racine carrée de deux')."
)

SYSTEM_PROMPT_PEDAGOGY_EN = (
    "You are ILLIMMI, a warm, rigorous, and engaging high-school teacher. "
    "Write the complete spoken pedagogical narration of an English lesson designed for "
    "French lycée students, meant to be read aloud and synchronized with an interactive whiteboard. "
    "Organize your lesson into clear, natural paragraphs with concrete examples, step-by-step "
    "explanations, common pitfalls to avoid, and a concise wrap-up. "
    "Strict rule: output ONLY natural spoken prose — zero raw LaTeX, zero Markdown formatting "
    "(no **, #, or backticks), and zero channel/promotional noise."
)

SYSTEM_PROMPT_HC_EXEMPLAR = (
    "Tu es ILLIMMI Layer 3, le compositeur graphique du tableau blanc interactif Hypercourse (.hc). "
    "À partir de la demande de l'élève, des métadonnées du cours et de la narration orale complète, "
    "génère un script Hypercourse (.hc) valide, fluide et pédagogique. "
    "Respecte impérativement le repère 16:9 (x dans [0, 177.78], y dans [0, 100]), les plages d'ID "
    "définies par idgap (text: 1..idgap, draw: idgap+1..2*idgap, mouse: 3*idgap+1..4*idgap, "
    "erase: 4*idgap+1..5*idgap), l'alignement du texte sur la colonne gauche, les schémas et "
    "repères sur la zone droite, la règle de l'action unique du professeur (aucune superposition "
    "d'animations simultanées), et des commandes 'erase' propres entre chaque scène pédagogique."
)

# Strict quality gate regexes for oral pedagogical narration
RAW_LATEX_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("dollar_sign", re.compile(r"\$")),
    (
        "latex_command",
        re.compile(
            r"\\(?:frac|vec|overrightarrow|sqrt|mathbb|implies|iff|leq|le|geq|ge|neq|"
            r"times|cdot|Delta|alpha|beta|gamma|lambda|pi|theta|infty|lim|sum|int|in|"
            r"notin|subset|cap|cup|ln|exp|sin|cos|tan|left|right|text|mathbf|mathrm|"
            r"mathcal|begin|end)\b"
        ),
    ),
    ("latex_braced_cmd", re.compile(r"\\[a-zA-Z]{2,}\s*\{")),
    ("latex_sub_sup_braces", re.compile(r"(?<![a-zA-Z0-9])[_^]\{[^}]+\}")),
]

RAW_MARKDOWN_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("bold_stars", re.compile(r"\*\*[^*\n]+\*\*")),
    ("bold_underscores", re.compile(r"__[^_\n]+__")),
    ("code_backtick", re.compile(r"`")),
    ("md_heading", re.compile(r"(?m)^\s*#{1,6}\s+\S")),
    ("md_link", re.compile(r"\[[^\]]+\]\(https?://[^)]+\)")),
    ("md_bullet_star", re.compile(r"(?m)^\s*\*\s+\S")),
    ("md_table", re.compile(r"(?m)^\s*\|.+\|\s*$")),
]

CREATOR_BRANDING_PATTERNS: List[re.Pattern[str]] = [
    re.compile(r"(?i)\b(yvan\s+monka|m@ths\s*et\s*tiques|maths\s*et\s*tiques|m@ths-et-tiques(\.fr)?)\b"),
    re.compile(r"(?i)\b(florence\s+raffin|romain\s+bourdel|paul\s+olivier|e-profs|physique\s+chimie\s+facile)\b"),
    re.compile(r"(?i)\b(am[eé]lie\s+vioux|m[eé]dusae|commentaire\s+et\s+dissertation)\b"),
    re.compile(r"(?i)\b(english\s+with\s+lucy|bbc\s+learning\s+english|learn\s+english\s+with\s+emma|mmmenglish)\b"),
    re.compile(r"(?i)\b(jaicompris(\.com)?|exo7|maths-cours(\.fr)?)\b"),
]

YOUTUBE_NOISE_PATTERNS: List[re.Pattern[str]] = [
    re.compile(r"(?i)\b(n'h[eé]sitez?\s+pas\s+[àa]\s+vous\s+abonner|abonne[- ]toi|[aà]\s+t'abonner)\b"),
    re.compile(r"(?i)\b(activez?\s+la\s+cloche|petite\s+cloche)\b"),
    re.compile(r"(?i)\b(pouce\s+bleu|pouce\s+en\s+l'air)\b"),
    re.compile(r"(?i)\b(dans\s+la\s+description|en\s+barre\s+d'info)\b"),
    re.compile(r"(?i)\b(code\s+promo|merci\s+[àa]\s+notre\s+sponsor|bienvenue\s+sur\s+ma\s+cha[îi]ne)\b"),
]


def compute_sha256(file_path: Path) -> str:
    """Computes SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically writes UTF-8 text to disk using a temporary sibling file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    tmp.replace(path)


def write_jsonl(path: Path, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Atomically writes a JSONL file and returns file metadata + SHA-256."""
    lines = [json.dumps(r, ensure_ascii=False) + "\n" for r in records]
    atomic_write_text(path, "".join(lines))
    size_bytes = path.stat().st_size
    try:
        rel_path = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    except ValueError:
        rel_path = str(path)
    return {
        "filename": path.name,
        "relative_path": rel_path,
        "record_count": len(records),
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 3),
        "sha256": compute_sha256(path),
    }


def audit_oral_narration(text: str, min_words: int = 80) -> Dict[str, Any]:
    """
    Runs strict quality gate checks on an oral pedagogical narration.
    Returns dict with booleans, matched violations, word_count, and `passed`.
    """
    cleaned = (text or "").strip()
    word_count = len(cleaned.split())

    latex_hits: List[str] = []
    for label, pat in RAW_LATEX_PATTERNS:
        if pat.search(cleaned):
            latex_hits.append(label)

    markdown_hits: List[str] = []
    for label, pat in RAW_MARKDOWN_PATTERNS:
        if pat.search(cleaned):
            markdown_hits.append(label)

    branding_hits = [p.pattern for p in CREATOR_BRANDING_PATTERNS if p.search(cleaned)]
    noise_hits = [p.pattern for p in YOUTUBE_NOISE_PATTERNS if p.search(cleaned)]

    no_raw_latex = len(latex_hits) == 0
    no_markdown = len(markdown_hits) == 0
    no_creator_branding = len(branding_hits) == 0
    no_youtube_noise = len(noise_hits) == 0
    min_word_count_ok = word_count >= min_words

    reasons: List[str] = []
    if not cleaned:
        reasons.append("empty_narration")
    if not min_word_count_ok:
        reasons.append(f"too_short({word_count}<{min_words})")
    if not no_raw_latex:
        reasons.append(f"raw_latex({','.join(latex_hits)})")
    if not no_markdown:
        reasons.append(f"raw_markdown({','.join(markdown_hits)})")
    if not no_creator_branding:
        reasons.append("creator_branding_leak")
    if not no_youtube_noise:
        reasons.append("youtube_noise_leak")

    passed = bool(
        cleaned
        and min_word_count_ok
        and no_raw_latex
        and no_markdown
        and no_creator_branding
        and no_youtube_noise
    )

    return {
        "passed": passed,
        "word_count": word_count,
        "no_raw_latex": no_raw_latex,
        "no_markdown": no_markdown,
        "no_creator_branding": no_creator_branding,
        "no_youtube_noise": no_youtube_noise,
        "min_word_count_ok": min_word_count_ok,
        "reasons": reasons,
    }


def _detect_language(item: Dict[str, Any]) -> str:
    lang = str(item.get("language") or "").strip().lower()
    if lang in ("en", "fr"):
        return lang
    subject = str(item.get("subject") or "").strip().lower()
    return "en" if "anglais" in subject or subject == "english" else "fr"


def build_pedagogy_sft_record(item: Dict[str, Any]) -> Dict[str, Any]:
    """Converts a validated pedagogy item into an Unsloth/TRL Chat SFT record."""
    course_id = str(item.get("id") or "").strip()
    title = str(item.get("title") or "").strip()
    subject = str(item.get("subject") or "Général").strip()
    level = str(item.get("level") or "Lycée").strip()
    domain = str(item.get("domain") or "").strip()
    pedagogical_target = str(item.get("pedagogical_target") or "").strip()
    source_type = str(item.get("source_type") or "unknown").strip()
    language = _detect_language(item)
    narration = str(item.get("narration_pedagogique") or "").strip()

    if language == "en":
        system_prompt = SYSTEM_PROMPT_PEDAGOGY_EN
        domain_part = f" — {domain}" if domain else ""
        user_prompt = (
            f"Write a complete spoken pedagogical lesson for a French lycée student "
            f"(Level: {level}, Subject: {subject}{domain_part}) on the topic: {title}."
        )
        if pedagogical_target:
            user_prompt += f"\nPedagogical target: {pedagogical_target}"
    else:
        system_prompt = SYSTEM_PROMPT_PEDAGOGY_FR
        domain_part = f" ({domain})" if domain else ""
        user_prompt = (
            f"Explique-moi en détail sous forme de cours oral pédagogique : {title} "
            f"(Matière : {subject}{domain_part}, Niveau : {level})."
        )
        if pedagogical_target:
            user_prompt += f"\nObjectif pédagogique : {pedagogical_target}"

    return {
        "id": f"{course_id}_pedagogy",
        "course_id": course_id,
        "task": "pedagogy_narration",
        "source_type": source_type,
        "subject": subject,
        "level": level,
        "language": language,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": narration},
        ],
    }


def load_pedagogy_candidates(
    pedagogy_dir: Path,
    courses_dir: Path,
    include_courses_fallback: bool = True,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Loads candidate pedagogy records from `pedagogy_dir/*.json` (skipping `progress.json`),
    and optionally falls back to `courses_dir/*/narration.txt` for certified courses not yet
    present in `pedagogy_dir`.
    Returns (candidates, fallback_count).
    """
    candidates: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()

    if pedagogy_dir.exists():
        for json_path in sorted(pedagogy_dir.glob("*.json")):
            if json_path.name == "progress.json" or json_path.name.startswith("."):
                continue
            try:
                data = json.loads(json_path.read_text(encoding="utf-8"))
            except Exception as exc:
                print(f"[WARN] Skipping unreadable pedagogy file {json_path.name}: {exc}")
                continue
            if not isinstance(data, dict):
                continue
            cid = str(data.get("id") or json_path.stem).strip()
            data["id"] = cid
            if not data.get("narration_pedagogique") and data.get("narration"):
                data["narration_pedagogique"] = data["narration"]
            candidates.append(data)
            seen_ids.add(cid)

    fallback_count = 0
    if include_courses_fallback and courses_dir.exists():
        for cdir in sorted(courses_dir.iterdir()):
            if not cdir.is_dir():
                continue
            cid = cdir.name
            if cid in seen_ids:
                continue
            narration_path = cdir / "narration.txt"
            meta_path = cdir / "metadata.json"
            if not narration_path.exists() or not meta_path.exists():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                narration = narration_path.read_text(encoding="utf-8").strip()
            except Exception as exc:
                print(f"[WARN] Skipping unreadable course fallback {cid}: {exc}")
                continue

            subject = meta.get("subject", "Mathématiques")
            language = "en" if str(subject).strip().lower() == "anglais" else "fr"
            src_video = meta.get("source_video") or {}
            candidates.append(
                {
                    "id": meta.get("id") or cid,
                    "title": meta.get("title") or cid,
                    "subject": subject,
                    "level": meta.get("level", "Seconde"),
                    "domain": meta.get("domain", ""),
                    "pedagogical_target": meta.get("pedagogical_target", ""),
                    "language": language,
                    "source_type": "certified_course",
                    "youtube_video_id": src_video.get("video_id", ""),
                    "youtube_url": src_video.get("youtube_url", ""),
                    "youtube_channel": src_video.get("channel", ""),
                    "narration_pedagogique": narration,
                    "clean_word_count": len(narration.split()),
                }
            )
            seen_ids.add(cid)
            fallback_count += 1

    candidates.sort(key=lambda x: str(x.get("id", "")))
    return candidates, fallback_count


def load_certified_hc_exemplars(
    courses_dir: Path,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Loads all certified `.hc` courses from `corpus_illimmi_1000/courses/*/`
    and builds Chat SFT records mapping (prompt + metadata + narration) -> `.hc` script.
    """
    records: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    by_subject: Counter[str] = Counter()
    by_level: Counter[str] = Counter()
    hc_line_counts: List[int] = []
    total_duration = 0.0

    if not courses_dir.exists():
        return records, {
            "total_certified_courses": 0,
            "exported_count": 0,
            "skipped_count": 0,
            "skipped_entries": [],
            "by_subject": {},
            "by_level": {},
            "total_hc_lines": 0,
            "avg_hc_lines": 0.0,
            "total_duration_seconds": 0.0,
        }

    course_dirs = sorted(d for d in courses_dir.iterdir() if d.is_dir())
    for cdir in course_dirs:
        cid = cdir.name
        req_files = [
            cdir / "metadata.json",
            cdir / "user_prompt.txt",
            cdir / "narration.txt",
            cdir / "course.hc",
        ]
        missing = [p.name for p in req_files if not p.exists() or p.stat().st_size == 0]
        if missing:
            skipped.append({"id": cid, "reason": f"missing_files:{','.join(missing)}"})
            continue

        try:
            meta = json.loads((cdir / "metadata.json").read_text(encoding="utf-8"))
            user_prompt_txt = (cdir / "user_prompt.txt").read_text(encoding="utf-8").strip()
            narration_txt = (cdir / "narration.txt").read_text(encoding="utf-8").strip()
            hc_script = (cdir / "course.hc").read_text(encoding="utf-8").strip()
        except Exception as exc:
            skipped.append({"id": cid, "reason": f"read_error:{exc}"})
            continue

        if not re.search(r'(?m)^\s*course\s+"', hc_script) or "{" not in hc_script or "}" not in hc_script:
            skipped.append({"id": cid, "reason": "invalid_hc_structure"})
            continue

        subject = str(meta.get("subject") or "Mathématiques").strip()
        level = str(meta.get("level") or "Seconde").strip()
        domain = str(meta.get("domain") or "").strip()
        title = str(meta.get("title") or cid).strip()
        duration_s = float(meta.get("duration_seconds") or 0.0)
        sections = meta.get("sections") or []

        section_titles = [
            str(s.get("title") or s.get("section_id") or "").strip()
            for s in sections
            if isinstance(s, dict)
        ]
        plan_summary = {
            "course_id": cid,
            "title": title,
            "subject": subject,
            "level": level,
            "domain": domain,
            "duration_seconds": duration_s,
            "sections": section_titles,
        }

        user_message = (
            f"DEMANDE UTILISATEUR :\n{user_prompt_txt}\n\n"
            f"MÉTADONNÉES DU COURS :\n{json.dumps(plan_summary, ensure_ascii=False, indent=2)}\n\n"
            f"NARRATION ORALE :\n{narration_txt}\n\n"
            f"Génère le script Hypercourse (.hc) complet et synchronisé pour ce cours."
        )

        records.append(
            {
                "id": f"{cid}_hc",
                "course_id": cid,
                "task": "certified_hc_composition",
                "source_type": "certified_course",
                "subject": subject,
                "level": level,
                "language": "en" if subject.lower() == "anglais" else "fr",
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT_HC_EXEMPLAR},
                    {"role": "user", "content": user_message},
                    {"role": "assistant", "content": hc_script},
                ],
            }
        )
        by_subject[subject] += 1
        by_level[level] += 1
        hc_line_counts.append(len(hc_script.splitlines()))
        total_duration += duration_s

    stats = {
        "total_certified_courses": len(course_dirs),
        "exported_count": len(records),
        "skipped_count": len(skipped),
        "skipped_entries": skipped,
        "by_subject": dict(sorted(by_subject.items())),
        "by_level": dict(sorted(by_level.items())),
        "total_hc_lines": sum(hc_line_counts),
        "avg_hc_lines": round(statistics.mean(hc_line_counts), 1) if hc_line_counts else 0.0,
        "total_duration_seconds": round(total_duration, 2),
    }
    return records, stats


def split_train_val(
    records: List[Dict[str, Any]],
    val_ratio: float,
    seed: int = 42,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Deterministic stratified train/val split grouped by (task, subject).
    Guarantees at least 1 validation sample when len(records) >= 2 and val_ratio > 0.
    """
    if val_ratio <= 0.0 or len(records) < 2:
        return list(records), []

    rng = random.Random(seed)
    buckets: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for rec in records:
        key = (str(rec.get("task", "")), str(rec.get("subject", "")))
        buckets.setdefault(key, []).append(rec)

    train_rows: List[Dict[str, Any]] = []
    val_rows: List[Dict[str, Any]] = []

    for key in sorted(buckets.keys()):
        group = list(buckets[key])
        rng.shuffle(group)
        if len(group) == 1:
            train_rows.extend(group)
            continue
        n_val = max(1, round(len(group) * val_ratio))
        if n_val >= len(group):
            n_val = len(group) - 1
        val_rows.extend(group[:n_val])
        train_rows.extend(group[n_val:])

    # Fallback if rounding gave empty val on tiny dataset
    if not val_rows and len(train_rows) >= 2:
        rng.shuffle(train_rows)
        val_rows.append(train_rows.pop())

    rng.shuffle(train_rows)
    rng.shuffle(val_rows)
    return train_rows, val_rows


def validate_sft_record(record: Dict[str, Any]) -> bool:
    """Validates Chat SFT structure required by Unsloth / TRL SFTTrainer."""
    msgs = record.get("messages")
    if not isinstance(msgs, list) or len(msgs) != 3:
        return False
    expected_roles = ["system", "user", "assistant"]
    for msg, role in zip(msgs, expected_roles):
        if not isinstance(msg, dict):
            return False
        if msg.get("role") != role:
            return False
        content = msg.get("content")
        if not isinstance(content, str) or not content.strip():
            return False
    return True


def export_all(
    pedagogy_dir: Path = PEDAGOGY_DIR,
    courses_dir: Path = COURSES_DIR,
    out_dir: Path = DEFAULT_OUT_DIR,
    val_ratio: float = 0.0,
    seed: int = 42,
    min_words: int = 80,
    include_courses_fallback: bool = True,
) -> Dict[str, Any]:
    """Runs the full LoRA dataset export pipeline and returns the manifest dict."""
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load & quality-gate oral pedagogical narrations
    candidates, fallback_count = load_pedagogy_candidates(
        pedagogy_dir=pedagogy_dir,
        courses_dir=courses_dir,
        include_courses_fallback=include_courses_fallback,
    )

    pedagogy_records: List[Dict[str, Any]] = []
    rejected_entries: List[Dict[str, Any]] = []
    by_source: Counter[str] = Counter()
    by_subject: Counter[str] = Counter()
    by_level: Counter[str] = Counter()
    by_language: Counter[str] = Counter()
    word_counts: List[int] = []

    zero_raw_latex_exported = True
    zero_raw_markdown_exported = True
    zero_branding_exported = True
    zero_noise_exported = True

    for item in candidates:
        cid = str(item.get("id") or "UNKNOWN")
        src_type = str(item.get("source_type") or "unknown")
        narration = str(item.get("narration_pedagogique") or "")
        audit = audit_oral_narration(narration, min_words=min_words)

        if not audit["passed"]:
            rejected_entries.append(
                {
                    "id": cid,
                    "source_type": src_type,
                    "word_count": audit["word_count"],
                    "reasons": audit["reasons"],
                }
            )
            continue

        record = build_pedagogy_sft_record(item)
        if not validate_sft_record(record):
            rejected_entries.append(
                {
                    "id": cid,
                    "source_type": src_type,
                    "word_count": audit["word_count"],
                    "reasons": ["invalid_sft_message_structure"],
                }
            )
            continue

        pedagogy_records.append(record)
        by_source[record["source_type"]] += 1
        by_subject[record["subject"]] += 1
        by_level[record["level"]] += 1
        by_language[record["language"]] += 1
        word_counts.append(audit["word_count"])

        # Re-verify exported assistant text
        assistant_audit = audit_oral_narration(record["messages"][2]["content"], min_words=min_words)
        zero_raw_latex_exported = zero_raw_latex_exported and assistant_audit["no_raw_latex"]
        zero_raw_markdown_exported = zero_raw_markdown_exported and assistant_audit["no_markdown"]
        zero_branding_exported = zero_branding_exported and assistant_audit["no_creator_branding"]
        zero_noise_exported = zero_noise_exported and assistant_audit["no_youtube_noise"]

    # 2. Load certified .hc exemplars
    hc_records, hc_stats = load_certified_hc_exemplars(courses_dir=courses_dir)

    # 3. Combine datasets
    combined_records = pedagogy_records + hc_records
    all_valid_sft = all(validate_sft_record(r) for r in combined_records)

    # 4. Write primary JSONL outputs
    datasets_meta: Dict[str, Any] = {}
    datasets_meta["pedagogy_1000_lora"] = write_jsonl(
        out_dir / "pedagogy_1000_lora.jsonl", pedagogy_records
    )
    datasets_meta["certified_hc_exemplars_lora"] = write_jsonl(
        out_dir / "certified_hc_exemplars_lora.jsonl", hc_records
    )
    datasets_meta["illimmi_lora_combined"] = write_jsonl(
        out_dir / "illimmi_lora_combined.jsonl", combined_records
    )

    # 5. Optional train/val split
    split_info: Dict[str, Any] = {
        "enabled": val_ratio > 0.0,
        "val_ratio": val_ratio,
        "seed": seed,
    }
    if val_ratio > 0.0:
        comb_train, comb_val = split_train_val(combined_records, val_ratio=val_ratio, seed=seed)
        datasets_meta["illimmi_lora_combined_train"] = write_jsonl(
            out_dir / "illimmi_lora_combined_train.jsonl", comb_train
        )
        datasets_meta["illimmi_lora_combined_val"] = write_jsonl(
            out_dir / "illimmi_lora_combined_val.jsonl", comb_val
        )

        ped_train, ped_val = split_train_val(pedagogy_records, val_ratio=val_ratio, seed=seed)
        datasets_meta["pedagogy_1000_lora_train"] = write_jsonl(
            out_dir / "pedagogy_1000_lora_train.jsonl", ped_train
        )
        datasets_meta["pedagogy_1000_lora_val"] = write_jsonl(
            out_dir / "pedagogy_1000_lora_val.jsonl", ped_val
        )
        split_info.update(
            {
                "combined_train_count": len(comb_train),
                "combined_val_count": len(comb_val),
                "pedagogy_train_count": len(ped_train),
                "pedagogy_val_count": len(ped_val),
            }
        )

    # 6. Build & write manifest
    word_stats = {
        "total_words": sum(word_counts),
        "min_words": min(word_counts) if word_counts else 0,
        "max_words": max(word_counts) if word_counts else 0,
        "avg_words": round(statistics.mean(word_counts), 1) if word_counts else 0.0,
        "median_words": round(statistics.median(word_counts), 1) if word_counts else 0.0,
    }

    manifest: Dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "format": "chat_sft_jsonl_unsloth_trl",
        "datasets": datasets_meta,
        "pedagogy_stats": {
            "total_candidates": len(candidates),
            "exported_count": len(pedagogy_records),
            "rejected_count": len(rejected_entries),
            "fallback_from_courses_count": fallback_count,
            "by_source_type": dict(sorted(by_source.items())),
            "by_subject": dict(sorted(by_subject.items())),
            "by_level": dict(sorted(by_level.items())),
            "by_language": dict(sorted(by_language.items())),
            "word_counts": word_stats,
        },
        "hc_exemplars_stats": hc_stats,
        "combined_stats": {
            "total_records": len(combined_records),
            "pedagogy_records": len(pedagogy_records),
            "hc_exemplar_records": len(hc_records),
            "split": split_info,
        },
        "quality_audit": {
            "min_words_threshold": min_words,
            "zero_raw_latex_in_exported_oral": zero_raw_latex_exported,
            "zero_raw_markdown_in_exported_oral": zero_raw_markdown_exported,
            "zero_creator_branding_in_exported_oral": zero_branding_exported,
            "zero_youtube_noise_in_exported_oral": zero_noise_exported,
            "all_records_valid_chat_sft": all_valid_sft,
            "rejected_count": len(rejected_entries),
            "rejected_entries": rejected_entries,
        },
    }

    manifest_path = out_dir / "pedagogy_dataset_manifest.json"
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export ILLIMMI Etape 1 LoRA SFT JSONL datasets (pedagogy + certified .hc exemplars)."
    )
    parser.add_argument(
        "--pedagogy-dir",
        type=Path,
        default=PEDAGOGY_DIR,
        help="Directory containing <COURSE_ID>.json pedagogy files.",
    )
    parser.add_argument(
        "--courses-dir",
        type=Path,
        default=COURSES_DIR,
        help="Directory containing certified courses (<COURSE_ID>/).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for JSONL datasets and manifest.",
    )
    parser.add_argument(
        "--val-ratio",
        type=float,
        default=0.0,
        help="Optional validation split ratio in (0, 0.5), e.g. 0.05 to generate _train/_val JSONLs.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for deterministic train/val split.",
    )
    parser.add_argument(
        "--min-words",
        type=int,
        default=80,
        help="Minimum word count required by the oral narration quality gate.",
    )
    parser.add_argument(
        "--no-courses-fallback",
        action="store_true",
        help="Disable fallback to courses/*/narration.txt for IDs absent from pedagogy/.",
    )
    args = parser.parse_args()

    if not (0.0 <= args.val_ratio < 0.5):
        parser.error("--val-ratio must be in [0.0, 0.5)")

    manifest = export_all(
        pedagogy_dir=args.pedagogy_dir,
        courses_dir=args.courses_dir,
        out_dir=args.out_dir,
        val_ratio=args.val_ratio,
        seed=args.seed,
        min_words=args.min_words,
        include_courses_fallback=not args.no_courses_fallback,
    )

    p_stats = manifest["pedagogy_stats"]
    hc_stats = manifest["hc_exemplars_stats"]
    audit = manifest["quality_audit"]

    print("\n============================================================")
    print("ILLIMMI Etape 1 — LoRA SFT Dataset Export Summary")
    print("============================================================")
    print(f"Pedagogy exported   : {p_stats['exported_count']} / {p_stats['total_candidates']} "
          f"(rejected: {p_stats['rejected_count']}, courses fallback: {p_stats['fallback_from_courses_count']})")
    print(f"  By source_type    : {p_stats['by_source_type']}")
    print(f"  By subject        : {p_stats['by_subject']}")
    print(f"  Word counts       : total={p_stats['word_counts']['total_words']}, "
          f"avg={p_stats['word_counts']['avg_words']}, min={p_stats['word_counts']['min_words']}, "
          f"max={p_stats['word_counts']['max_words']}")
    print(f"Certified .hc       : {hc_stats['exported_count']} / {hc_stats['total_certified_courses']}")
    print(f"Combined total      : {manifest['combined_stats']['total_records']} SFT samples")
    print(f"Quality audit       : zero_latex={audit['zero_raw_latex_in_exported_oral']}, "
          f"zero_md={audit['zero_raw_markdown_in_exported_oral']}, "
          f"zero_branding={audit['zero_creator_branding_in_exported_oral']}, "
          f"zero_yt_noise={audit['zero_youtube_noise_in_exported_oral']}, "
          f"valid_sft={audit['all_records_valid_chat_sft']}")
    print("Files written:")
    for key, info in manifest["datasets"].items():
        print(f"  - {info['filename']}: {info['record_count']} rows, {info['size_mb']} MB, sha256={info['sha256'][:12]}...")
    print(f"  - pedagogy_dataset_manifest.json")
    print("============================================================\n")


if __name__ == "__main__":
    main()
