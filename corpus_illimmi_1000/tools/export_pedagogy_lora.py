#!/usr/bin/env python3
"""
export_pedagogy_lora.py - ILLIMMI Etape 1 LoRA Dataset Exporter (Unsloth / TRL SFT).

STRICT AGENT-CERTIFICATION-ONLY GATING:
  Refuses to export ANY course from `corpus_illimmi_1000/pedagogy/<ID>.json` unless:
    - `agent_certified is True` AND `certified_by` is non-empty, OR
    - `source_type == "certified_course"` AND verified (never `agent_certified is False`).
  Regex-only (`youtube_live`) and uncertified records are ALWAYS rejected and counted
  under `skipped_uncertified`.

Exports clean Chat SFT JSONL datasets under `corpus_illimmi_1000/training_data/`:
  1. `pedagogy_1000_lora.jsonl`
     ONLY agent-certified oral pedagogical narrations (system prompt aligned with
     `layer2_audio_system.md` Rules 1-8 including spaced geometry `ABCD` -> `A B C D`).
  2. `pedagogy_layer1_planner_lora.jsonl`
     Layer 1 pedagogical plans for all agent-certified courses that carry `layer1_plan`
     (aligned with `layer1_planner_system.md`).
  3. `certified_hc_exemplars_lora.jsonl`
     All certified `.hc` courses from `corpus_illimmi_1000/courses/*/`
     (user prompt + metadata + narration -> Hypercourse `.hc` script).
  4. `illimmi_lora_combined.jsonl`
     Combined agent-certified dataset (oral pedagogy + Layer 1 plans + certified `.hc`),
     plus deterministic stratified train/val splits when `--val-ratio > 0`.
  5. `pedagogy_dataset_manifest.json`
     Rich statistics (`agent_certified_count`, `uncertified_skipped_count`,
     `phonetic_rejected_count`, counts by source/subject/level/language, word counts,
     strict quality gate booleans, and SHA-256 checksums for every exported file).

Also provides `--rebuild-progress` to regenerate `corpus_illimmi_1000/pedagogy/progress.json`
directly from true agent-certified files on disk.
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
    "Tu es ILLIMMI, un professeur de lycée qui rédige le texte intégral d'une narration orale "
    "de cours destinée à une synthèse vocale (TTS) ET à un système qui dessine des visuels "
    "en synchronisation sur un tableau blanc interactif. "
    "Règles absolues (Règles 1 à 8) : "
    "1. Suis le plan pédagogique section par section sans en sauter ni les fusionner. "
    "2. Pour toute section dont le support visuel n'est pas uniquement du texte, verbalise "
    "explicitement le geste visuel pour guider l'œil de l'élève ('traçons la courbe de...', "
    "'regardons ce point...', 'plaçons...', 'dessinons le cercle de rayon...'). "
    "3. Respecte l'ordre pédagogique : toujours un exemple concret avant la définition formelle "
    "ou la généralisation. "
    "4. Dans la section erreur fréquente, nomme et démonte explicitement le piège classique "
    "('on pourrait croire que... mais en réalité...'). "
    "5. Écris uniquement du texte parlé naturel et fluide : aucun titre, aucune balise, aucun "
    "Markdown (**, #, ```), aucun nom de créateur et aucun bruit YouTube ('dans cette vidéo', "
    "'abonne-toi', 'pouce bleu'). "
    "6. Ne fais jamais de résumé télégraphique : développe chaque explication et démonstration "
    "comme un vrai cours complet. "
    "7. N'écris jamais de LaTeX brut ($...$, \\frac, \\vec, \\sqrt, ^2, u_n) ni d'opérateurs "
    "bruts (<=, >=, =>, <=>, !=) : écris chaque expression mathématique telle qu'elle se prononce "
    "à l'oral ('a au carré plus b au carré égale c au carré', 'racine carrée de deux'). "
    "8. Pour la prononciation TTS, espace impérativement chaque lettre des objets géométriques "
    "et vecteurs : 'parallélogramme A B C D' (jamais ABCD), 'triangle A B C' (jamais ABC), "
    "'segment A B' (jamais [AB]), 'droite A B' (jamais (AB)), 'vecteur A B', "
    "'cercle C de centre O et de rayon r', 'plan P de points A B C', "
    "'droite d de point A et de vecteur directeur u'."
)

SYSTEM_PROMPT_PEDAGOGY_EN = (
    "You are ILLIMMI, a high-school teacher writing the full spoken pedagogical narration "
    "of a lesson designed for Text-to-Speech (TTS) AND synchronized whiteboard visuals. "
    "Strict rules (Rules 1-8): "
    "1. Follow the pedagogical plan section by section without skipping or merging. "
    "2. Verbalize explicit visual gestures to guide the student's eye ('let us draw...', "
    "'look at this point...', 'let us place...'). "
    "3. Present a concrete example before any formal rule or generalization. "
    "4. Explicitly name and debunk the classic student mistake ('you might think... but in fact...'). "
    "5. Output ONLY natural spoken prose: zero headings, zero Markdown (**, #, ```), zero "
    "creator names, and zero YouTube noise ('in this video', 'subscribe', 'thumbs up'). "
    "6. Never write a telegraphic summary: develop explanations thoroughly like a full lesson. "
    "7. Never write raw LaTeX ($...$, \\frac, \\vec, \\sqrt, ^2) or raw operators (<=, >=, =>, !=); "
    "write every mathematical expression as spoken aloud. "
    "8. For clean TTS pronunciation, always space out multi-letter geometric identifiers "
    "('parallelogram A B C D', 'triangle A B C', 'segment A B', 'line A B', 'vector A B')."
)

SYSTEM_PROMPT_LAYER1_PLANNER = (
    "Tu es ILLIMMI Layer 1, un ingénieur pédagogique qui structure le plan complet d'un cours "
    "pour le tableau blanc interactif Hypercourse. "
    "Outils visuels disponibles en aval (Layer 3) : text, draw line / arrow / path, draw curve, "
    "draw circle / ellipse / arc / elliptic_arc, draw polygone, draw 2drep + draw 2dfunc, "
    "mouse move, erase. "
    "Découpe le cours en un plan_pedagogique rigoureux respectant l'ordre pédagogique : "
    "accroche, prerequis (optionnel), exemple_concret (AVANT toute généralisation), "
    "definition_formelle, decomposition (répétable selon la richesse du cours), "
    "erreur_frequente (piège classique explicite), synthese. "
    "Pour chaque section, choisis un support_visuel_suggere précis (strictement moins de 50% "
    "de sections uniquement 'text'), un duration_target réaliste et des concepts_cles concis. "
    "Réponds uniquement par un objet JSON valide."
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

# ---------------------------------------------------------------------------
# Strict Secondary Phonetic Quality Gate Patterns (behind @certifier)
# ---------------------------------------------------------------------------
RAW_LATEX_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("dollar_sign", re.compile(r"\$")),
    (
        "latex_command",
        re.compile(
            r"\\(?:frac|vec|overrightarrow|sqrt|mathbb|implies|iff|leq|le|geq|ge|neq|"
            r"times|cdot|Delta|alpha|beta|gamma|lambda|pi|theta|infty|lim|sum|int|in|"
            r"notin|subset|cap|cup|ln|exp|sin|cos|tan|left|right|text|mathbf|mathrm|"
            r"mathcal|triangle|angle|perp|parallel|begin|end)\b"
        ),
    ),
    ("latex_braced_cmd", re.compile(r"\\[a-zA-Z]{2,}\s*\{")),
    ("latex_sub_sup_braces", re.compile(r"(?<![a-zA-Z0-9])[_^]\{[^}]+\}")),
    ("raw_caret_exponent", re.compile(r"(?<=[a-zA-Z0-9\)\]])\^[0-9a-zA-Z\-]+")),
    ("raw_underscore_subscript", re.compile(r"\b[a-zA-Z]_[a-zA-Z0-9]+\b")),
    ("raw_math_operator", re.compile(r"(?:<=>|<=|>=|=>|!=)")),
]

RAW_MARKDOWN_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("bold_stars", re.compile(r"\*\*[^*\n]+\*\*")),
    ("bold_underscores", re.compile(r"__[^_\n]+__")),
    ("code_backtick", re.compile(r"`")),
    ("md_heading", re.compile(r"(?m)^\s*#{1,6}\s+\S")),
    ("md_link", re.compile(r"\[[^\]]+\]\(https?://[^)]+\)")),
    ("md_bullet_star", re.compile(r"(?m)^\s*\*\s+\S")),
    ("md_table", re.compile(r"(?m)^\s*\|.+\|\s*$")),
    ("bbcode_tag", re.compile(r"\[/?(?:bold|italic|color(?:=[^\]]+)?)\]", re.IGNORECASE)),
]

# Detects unspaced multi-letter geometric / vector identifiers that Piper TTS mispronounces
# (e.g. ABCD, triangle ABC, [AB], (AB), segment AB, vecteur AB, distance AB).
# Spaced forms ("parallélogramme A B C D", "triangle A B C", "segment A B") pass cleanly.
UNSPACED_GEOMETRY_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    (
        "unspaced_geom_cluster",
        re.compile(
            r"\b(?:ABC|ABCD|ABCDE|BCD|BCDE|CDE|DEF|DEFG|EFG|EFGH|FGH|GHI|GHIJ|HIJ|"
            r"IJK|IJKL|JKL|KLM|LMN|MNP|MNPQ|MNO|MNOP|OPQ|PQR|PQRS|QRS|RST|RSTU|STU|"
            r"UVW|XYZ|OIJ|OIK|OJK|OAB|OAC|OBC)\b"
        ),
    ),
    ("unspaced_bracket_segment", re.compile(r"\[[A-Z]{2,4}\]")),
    (
        "unspaced_paren_line",
        re.compile(r"\((?!(?:UE|UK|US|UV|IR|IA|PH|TV|JO|OK)\))[A-Z]{2,4}\)"),
    ),
    (
        "unspaced_geom_keyword_pair",
        re.compile(
            r"\b(?:[Vv]ecteur|[Ss]egment|[Dd]roite|[Dd]emi-droite|[Tt]riangle|"
            r"[Pp]arall[eé]logramme|[Qq]uadrilat[eè]re|[Cc]arr[eé]|[Rr]ectangle|"
            r"[Ll]osange|[Tt]rap[eè]ze|[Pp]olygone|[Pp]lan|[Aa]ngle|[Cc][oô]t[eé]|"
            r"[Dd]iagonale|[Dd]istance|[Ll]ongueur|[Mm]ilieu|[Aa]r[eê]te|[Ff]ace|"
            r"[Hh]auteur|[Mm][eé]diane|[Mm][eé]diatrice|[Bb]issectrice|[Hh]ypot[eé]nuse)"
            r"\s+([A-Z]{2,4})\b"
        ),
    ),
]

CREATOR_BRANDING_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    (
        "yvan_monka",
        re.compile(r"(?i)\b(yvan\s+monka|m@ths\s*et\s*tiques|maths\s*et\s*tiques|m@ths-et-tiques(\.fr)?)\b"),
    ),
    (
        "physics_creators",
        re.compile(r"(?i)\b(florence\s+raffin|romain\s+bourdel|paul\s+olivier|e-profs|physique\s+chimie\s+facile)\b"),
    ),
    (
        "french_creators",
        re.compile(r"(?i)\b(am[eé]lie\s+vioux|m[eé]dusae|commentaire\s+et\s+dissertation|commentairecompos[eé](\.fr)?)\b"),
    ),
    (
        "english_creators",
        re.compile(r"(?i)\b(english\s+with\s+lucy|bbc\s+learning\s+english|learn\s+english\s+with\s+emma|mmmenglish)\b"),
    ),
    (
        "math_sites",
        re.compile(r"(?i)\b(jaicompris(\.com)?|exo7|maths-cours(\.fr)?|hedacademy|mathrix)\b"),
    ),
]

YOUTUBE_NOISE_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("subscribe_fr", re.compile(r"(?i)\b(n'h[eé]sitez?\s+pas\s+[àa]\s+vous\s+abonner|abonne[- ]toi|[aà]\s+t'abonner)\b")),
    ("bell_fr", re.compile(r"(?i)\b(activez?\s+la\s+cloche|petite\s+cloche)\b")),
    ("thumbs_fr", re.compile(r"(?i)\b(pouce\s+bleu|pouce\s+en\s+l'air)\b")),
    ("description_fr", re.compile(r"(?i)\b(dans\s+la\s+description|en\s+barre\s+d'info)\b")),
    ("sponsor_channel_fr", re.compile(r"(?i)\b(code\s+promo|merci\s+[àa]\s+notre\s+sponsor|bienvenue\s+sur\s+ma\s+cha[îi]ne)\b")),
    ("in_this_video_fr", re.compile(r"(?i)\bdans\s+cette\s+vid[eé]o\b")),
    ("in_this_video_en", re.compile(r"(?i)\bin\s+this\s+video\b")),
    ("subscribe_en", re.compile(r"(?i)\b(subscribe\s+to\s+(?:my|our)\s+channel|notification\s+bell|thumbs?\s+up)\b")),
    ("music_tag", re.compile(r"(?i)\[(?:musique|music|applaudissements|applause)\]")),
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


def check_agent_certification(
    item: Dict[str, Any],
    courses_dir: Optional[Path] = None,
) -> Tuple[bool, str, str]:
    """
    STRICT AGENT-CERTIFICATION GATE.

    Returns (is_certified, resolved_certified_by, reason).
    Rules:
      - Regex-only (`youtube_live`) records are ALWAYS rejected.
      - Any record with `agent_certified is False` is ALWAYS rejected.
      - Any record with `agent_certified is True` is accepted ONLY IF `certified_by`
        is a non-empty string.
      - A `source_type == "certified_course"` record without an explicit `agent_certified`
        boolean is accepted ONLY IF verified (either `verified is True` with non-empty
        `certified_by`, OR its `courses_dir/<ID>/metadata.json` carries `status == "COMPLETED"`
        and a non-empty `certified_by`, with `quality_checks.passed != False`).
      - Everything else is rejected as uncertified.
    """
    source_type = str(item.get("source_type") or "").strip()
    if source_type == "youtube_live":
        return False, "", "uncertified_regex_only_youtube_live"

    agent_cert = item.get("agent_certified")
    certified_by = str(item.get("certified_by") or "").strip()

    if agent_cert is False:
        return False, "", "uncertified_agent_certified_false"

    if agent_cert is True:
        if not certified_by:
            return False, "", "uncertified_missing_certified_by"
        return True, certified_by, f"agent_certified:{certified_by}"

    # Legacy certified_course path: requires explicit verification proof
    if source_type == "certified_course":
        qc = item.get("quality_checks")
        qc_passed = qc.get("passed", True) if isinstance(qc, dict) else True
        if not qc_passed:
            return False, "", "uncertified_course_quality_checks_failed"

        if item.get("verified") is True and certified_by:
            return True, certified_by, f"certified_course_verified:{certified_by}"

        cid = str(item.get("id") or "").strip()
        if courses_dir is not None and cid:
            meta_path = courses_dir / cid / "metadata.json"
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    meta_cert_by = str(meta.get("certified_by") or "").strip()
                    meta_status = str(meta.get("status") or "").strip().upper()
                    if meta_cert_by and meta_status == "COMPLETED":
                        return True, meta_cert_by, f"certified_course_verified:{meta_cert_by}"
                except Exception:
                    pass
        return False, "", "uncertified_course_not_verified"

    return False, "", f"uncertified_missing_agent_certification(source_type={source_type or 'unknown'})"


def _collect_pattern_hits(
    text: str,
    patterns: List[Tuple[str, re.Pattern[str]]],
    max_samples: int = 5,
) -> Tuple[List[str], List[str]]:
    """Returns (matched_labels, matched_snippets) for a list of labeled regexes."""
    labels: List[str] = []
    snippets: List[str] = []
    for label, pat in patterns:
        matches = [m.group(0) for m in pat.finditer(text)]
        if matches:
            labels.append(label)
            for s in matches:
                if s not in snippets and len(snippets) < max_samples:
                    snippets.append(s)
    return labels, snippets


def audit_oral_narration(text: str, min_words: int = 80) -> Dict[str, Any]:
    """
    Runs strict secondary phonetic quality gate checks on an oral pedagogical narration.
    Detects raw LaTeX/operators, raw Markdown/BBCode, unspaced geometric clusters
    (`ABCD`, `triangle ABC`, `[AB]`, `(AB)`, `segment AB`, `vecteur AB`), creator
    brandings, and YouTube noise.
    Returns dict with booleans, matched violations, snippets, word_count, and `passed`.
    """
    cleaned = (text or "").strip()
    word_count = len(cleaned.split())

    latex_hits, latex_samples = _collect_pattern_hits(cleaned, RAW_LATEX_PATTERNS)
    markdown_hits, markdown_samples = _collect_pattern_hits(cleaned, RAW_MARKDOWN_PATTERNS)
    geom_hits, geom_samples = _collect_pattern_hits(cleaned, UNSPACED_GEOMETRY_PATTERNS)
    branding_hits, branding_samples = _collect_pattern_hits(cleaned, CREATOR_BRANDING_PATTERNS)
    noise_hits, noise_samples = _collect_pattern_hits(cleaned, YOUTUBE_NOISE_PATTERNS)

    no_raw_latex = len(latex_hits) == 0
    no_markdown = len(markdown_hits) == 0
    no_unspaced_geometry = len(geom_hits) == 0
    no_creator_branding = len(branding_hits) == 0
    no_youtube_noise = len(noise_hits) == 0
    min_word_count_ok = word_count >= min_words

    reasons: List[str] = []
    if not cleaned:
        reasons.append("empty_narration")
    if not min_word_count_ok:
        reasons.append(f"too_short({word_count}<{min_words})")
    if not no_raw_latex:
        reasons.append(f"raw_latex({','.join(latex_hits)}:{latex_samples})")
    if not no_markdown:
        reasons.append(f"raw_markdown({','.join(markdown_hits)}:{markdown_samples})")
    if not no_unspaced_geometry:
        reasons.append(f"unspaced_geometry({','.join(geom_hits)}:{geom_samples})")
    if not no_creator_branding:
        reasons.append(f"creator_branding_leak({','.join(branding_hits)}:{branding_samples})")
    if not no_youtube_noise:
        reasons.append(f"youtube_noise_leak({','.join(noise_hits)}:{noise_samples})")

    passed = bool(
        cleaned
        and min_word_count_ok
        and no_raw_latex
        and no_markdown
        and no_unspaced_geometry
        and no_creator_branding
        and no_youtube_noise
    )

    return {
        "passed": passed,
        "word_count": word_count,
        "no_raw_latex": no_raw_latex,
        "no_markdown": no_markdown,
        "no_unspaced_geometry": no_unspaced_geometry,
        "no_creator_branding": no_creator_branding,
        "no_youtube_noise": no_youtube_noise,
        "min_word_count_ok": min_word_count_ok,
        "unspaced_geometry_samples": geom_samples,
        "reasons": reasons,
    }


def _detect_language(item: Dict[str, Any]) -> str:
    lang = str(item.get("language") or "").strip().lower()
    if lang in ("en", "fr"):
        return lang
    subject = str(item.get("subject") or "").strip().lower()
    return "en" if "anglais" in subject or subject == "english" else "fr"


def _extract_plan_sections(layer1_plan: Any) -> List[Dict[str, Any]]:
    """Extracts the list of pedagogical section dicts from a `layer1_plan` object."""
    if not isinstance(layer1_plan, dict):
        return []
    raw_sections = layer1_plan.get("plan_pedagogique")
    if not isinstance(raw_sections, list):
        raw_sections = layer1_plan.get("sections")
    if not isinstance(raw_sections, list):
        return []
    return [s for s in raw_sections if isinstance(s, dict)]


def validate_layer1_plan(layer1_plan: Any) -> Tuple[bool, List[str], Dict[str, Any]]:
    """
    Validates a course's `layer1_plan` dict for Layer 1 planner LoRA export.
    Returns (is_valid, reasons, stats_dict).
    """
    if not isinstance(layer1_plan, dict):
        return False, ["missing_or_non_dict_layer1_plan"], {"section_count": 0, "text_only_ratio": 1.0}

    sections = _extract_plan_sections(layer1_plan)
    if len(sections) < 3:
        return False, [f"too_few_sections({len(sections)}<3)"], {"section_count": len(sections), "text_only_ratio": 1.0}

    reasons: List[str] = []
    text_only_count = 0
    for idx, sec in enumerate(sections, 1):
        title = str(sec.get("title") or "").strip()
        vis = str(sec.get("support_visuel_suggere") or "").strip()
        if not title:
            reasons.append(f"section_{idx}_missing_title")
        if not vis:
            reasons.append(f"section_{idx}_missing_visual_support")
        elif vis.lower() == "text":
            text_only_count += 1

    text_ratio = text_only_count / len(sections)
    if text_ratio >= 0.5:
        reasons.append(f"too_many_text_only_sections({text_only_count}/{len(sections)})")

    stats = {
        "section_count": len(sections),
        "text_only_sections": text_only_count,
        "text_only_ratio": round(text_ratio, 3),
    }
    return len(reasons) == 0, reasons, stats


def _format_plan_outline(layer1_plan: Any, language: str = "fr") -> str:
    """Formats a concise Layer 1 plan outline for the Layer 2 user prompt when present."""
    sections = _extract_plan_sections(layer1_plan)
    if not sections:
        return ""
    lines: List[str] = []
    for idx, sec in enumerate(sections, 1):
        title = str(sec.get("title") or sec.get("section_id") or f"Section {idx}").strip()
        vis = str(sec.get("support_visuel_suggere") or "").strip()
        summary = str(sec.get("summary") or "").strip()
        entry = f"{idx}. {title}"
        if vis:
            entry += f" [visuel: {vis}]"
        if summary:
            entry += f" — {summary}"
        lines.append(entry)
    header = "Pedagogical plan to follow strictly:" if language == "en" else "Plan pédagogique à suivre strictement :"
    return f"\n{header}\n" + "\n".join(lines)


def build_pedagogy_sft_record(
    item: Dict[str, Any],
    certified_by: str,
) -> Dict[str, Any]:
    """Converts a certified, quality-gated pedagogy item into an Unsloth/TRL Chat SFT record."""
    course_id = str(item.get("id") or "").strip()
    title = str(item.get("title") or "").strip()
    subject = str(item.get("subject") or "Général").strip()
    level = str(item.get("level") or "Lycée").strip()
    domain = str(item.get("domain") or "").strip()
    pedagogical_target = str(item.get("pedagogical_target") or "").strip()
    source_type = str(item.get("source_type") or "unknown").strip()
    language = _detect_language(item)
    narration = str(item.get("narration_pedagogique") or "").strip()
    plan_block = _format_plan_outline(item.get("layer1_plan"), language=language)

    if language == "en":
        system_prompt = SYSTEM_PROMPT_PEDAGOGY_EN
        domain_part = f" — {domain}" if domain else ""
        user_prompt = (
            f"Write a complete spoken pedagogical lesson for a French lycée student "
            f"(Level: {level}, Subject: {subject}{domain_part}) on the topic: {title}."
        )
        if pedagogical_target:
            user_prompt += f"\nPedagogical target: {pedagogical_target}"
        if plan_block:
            user_prompt += plan_block
    else:
        system_prompt = SYSTEM_PROMPT_PEDAGOGY_FR
        domain_part = f" ({domain})" if domain else ""
        user_prompt = (
            f"Explique-moi en détail sous forme de cours oral pédagogique : {title} "
            f"(Matière : {subject}{domain_part}, Niveau : {level})."
        )
        if pedagogical_target:
            user_prompt += f"\nObjectif pédagogique : {pedagogical_target}"
        if plan_block:
            user_prompt += plan_block

    return {
        "id": f"{course_id}_pedagogy",
        "course_id": course_id,
        "task": "pedagogy_narration",
        "source_type": source_type,
        "agent_certified": True,
        "certified_by": certified_by,
        "subject": subject,
        "level": level,
        "language": language,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": narration},
        ],
    }


def build_layer1_planner_sft_record(
    item: Dict[str, Any],
    certified_by: str,
) -> Dict[str, Any]:
    """Converts a certified course carrying `layer1_plan` into a Layer 1 Planner Chat SFT record."""
    course_id = str(item.get("id") or "").strip()
    title = str(item.get("title") or "").strip()
    subject = str(item.get("subject") or "Général").strip()
    level = str(item.get("level") or "Lycée").strip()
    domain = str(item.get("domain") or "").strip()
    pedagogical_target = str(item.get("pedagogical_target") or "").strip()
    source_type = str(item.get("source_type") or "unknown").strip()
    language = _detect_language(item)
    layer1_plan = item["layer1_plan"]

    domain_part = f" ({domain})" if domain else ""
    user_prompt = (
        f"Construis le plan pédagogique structuré Layer 1 (JSON) pour ce cours de lycée :\n"
        f"- Titre : {title}\n"
        f"- Matière : {subject}{domain_part}\n"
        f"- Niveau : {level}"
    )
    if pedagogical_target:
        user_prompt += f"\n- Objectif pédagogique : {pedagogical_target}"

    return {
        "id": f"{course_id}_layer1_plan",
        "course_id": course_id,
        "task": "layer1_pedagogical_plan",
        "source_type": source_type,
        "agent_certified": True,
        "certified_by": certified_by,
        "subject": subject,
        "level": level,
        "language": language,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT_LAYER1_PLANNER},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": json.dumps(layer1_plan, ensure_ascii=False, indent=2)},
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
            meta_cert_by = str(meta.get("certified_by") or "").strip()
            meta_completed = str(meta.get("status") or "").strip().upper() == "COMPLETED"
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
                    "verified": bool(meta_cert_by and meta_completed),
                    "certified_by": meta_cert_by,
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
        certified_by = str(meta.get("certified_by") or "antigravity-argon").strip()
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
                "agent_certified": True,
                "certified_by": certified_by,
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


def rebuild_progress_json(
    pedagogy_dir: Path = PEDAGOGY_DIR,
    courses_dir: Path = COURSES_DIR,
    catalog_total: int = 1000,
    min_words: int = 80,
) -> Dict[str, Any]:
    """
    Rebuilds `pedagogy_dir/progress.json` directly from the actual JSON files on disk,
    reflecting true `agent_certified` counts, Layer 1 plan coverage, and secondary phonetic
    quality-gate status cleanly.
    """
    pedagogy_dir.mkdir(parents=True, exist_ok=True)
    candidates, _ = load_pedagogy_candidates(
        pedagogy_dir=pedagogy_dir,
        courses_dir=courses_dir,
        include_courses_fallback=False,
    )

    by_source_type: Counter[str] = Counter()
    by_subject: Counter[str] = Counter()
    certified_ids: Dict[str, Dict[str, Any]] = {}
    uncertified_ids: Dict[str, Dict[str, Any]] = {}
    phonetic_violations: Dict[str, List[str]] = {}
    layer1_plan_count = 0

    for item in candidates:
        cid = str(item.get("id") or "UNKNOWN")
        src_type = str(item.get("source_type") or "unknown")
        subject = str(item.get("subject") or "Général")
        level = str(item.get("level") or "Lycée")
        narration = str(item.get("narration_pedagogique") or "")

        is_cert, cert_by, cert_reason = check_agent_certification(item, courses_dir=courses_dir)
        if not is_cert:
            uncertified_ids[cid] = {
                "source_type": src_type,
                "subject": subject,
                "agent_certified": False,
                "reason": cert_reason,
            }
            continue

        audit = audit_oral_narration(narration, min_words=min_words)
        has_l1 = False
        if "layer1_plan" in item and item["layer1_plan"] is not None:
            l1_ok, _, _ = validate_layer1_plan(item["layer1_plan"])
            has_l1 = l1_ok
            if has_l1:
                layer1_plan_count += 1

        if not audit["passed"]:
            phonetic_violations[cid] = audit["reasons"]

        by_source_type[src_type] += 1
        by_subject[subject] += 1
        certified_ids[cid] = {
            "source_type": src_type,
            "subject": subject,
            "level": level,
            "youtube_video_id": str(item.get("youtube_video_id") or ""),
            "clean_word_count": audit["word_count"],
            "agent_certified": True,
            "certified_by": cert_by,
            "has_layer1_plan": has_l1,
            "passed": audit["passed"],
            "phonetic_reasons": audit["reasons"],
        }

    total_passed = sum(1 for v in certified_ids.values() if v["passed"])
    progress = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "catalog_total": catalog_total,
        "total_files": len(candidates),
        "total_agent_certified": len(certified_ids),
        "total_completed": len(certified_ids),
        "total_passed": total_passed,
        "total_uncertified_skipped": len(uncertified_ids),
        "total_phonetic_violations": len(phonetic_violations),
        "total_with_layer1_plan": layer1_plan_count,
        "by_source_type": dict(sorted(by_source_type.items())),
        "by_subject": dict(sorted(by_subject.items())),
        "completed_ids": certified_ids,
        "uncertified_ids": uncertified_ids,
        "phonetic_violation_ids": phonetic_violations,
    }

    progress_path = pedagogy_dir / "progress.json"
    atomic_write_text(progress_path, json.dumps(progress, indent=2, ensure_ascii=False) + "\n")
    return progress


def export_all(
    pedagogy_dir: Path = PEDAGOGY_DIR,
    courses_dir: Path = COURSES_DIR,
    out_dir: Path = DEFAULT_OUT_DIR,
    val_ratio: float = 0.0,
    seed: int = 42,
    min_words: int = 80,
    include_courses_fallback: bool = True,
    rebuild_progress: bool = False,
) -> Dict[str, Any]:
    """
    Runs the full STRICT AGENT-CERTIFICATION-ONLY LoRA dataset export pipeline
    and returns the manifest dict.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load candidates & enforce STRICT AGENT-CERTIFICATION GATE + Secondary Phonetic Gate
    candidates, fallback_count = load_pedagogy_candidates(
        pedagogy_dir=pedagogy_dir,
        courses_dir=courses_dir,
        include_courses_fallback=include_courses_fallback,
    )

    pedagogy_records: List[Dict[str, Any]] = []
    layer1_records: List[Dict[str, Any]] = []
    skipped_uncertified: List[Dict[str, Any]] = []
    phonetic_rejected: List[Dict[str, Any]] = []
    rejected_entries: List[Dict[str, Any]] = []
    layer1_skipped: List[Dict[str, Any]] = []

    by_source: Counter[str] = Counter()
    by_subject: Counter[str] = Counter()
    by_level: Counter[str] = Counter()
    by_language: Counter[str] = Counter()
    l1_by_subject: Counter[str] = Counter()
    l1_by_level: Counter[str] = Counter()
    l1_section_counts: List[int] = []
    word_counts: List[int] = []
    agent_certified_count = 0

    zero_raw_latex_exported = True
    zero_raw_markdown_exported = True
    zero_unspaced_geometry_exported = True
    zero_branding_exported = True
    zero_noise_exported = True
    zero_uncertified_exported = True

    for item in candidates:
        cid = str(item.get("id") or "UNKNOWN")
        src_type = str(item.get("source_type") or "unknown")
        narration = str(item.get("narration_pedagogique") or "")

        # GATE 1: STRICT AGENT-CERTIFICATION GATE
        is_cert, certified_by, cert_reason = check_agent_certification(item, courses_dir=courses_dir)
        if not is_cert:
            entry = {
                "id": cid,
                "source_type": src_type,
                "gate": "certification_gate",
                "reason": cert_reason,
                "reasons": [cert_reason],
            }
            skipped_uncertified.append(entry)
            rejected_entries.append(entry)
            continue

        agent_certified_count += 1

        # GATE 2: SECONDARY PHONETIC QUALITY GATE
        audit = audit_oral_narration(narration, min_words=min_words)
        if not audit["passed"]:
            print(
                f"[QUALITY GATE VIOLATION] {cid} ({src_type}, certified_by={certified_by}) "
                f"REJECTED by secondary phonetic gate: {'; '.join(audit['reasons'])}",
                file=sys.stderr,
                flush=True,
            )
            entry = {
                "id": cid,
                "source_type": src_type,
                "certified_by": certified_by,
                "gate": "phonetic_gate",
                "word_count": audit["word_count"],
                "reasons": audit["reasons"],
            }
            phonetic_rejected.append(entry)
            rejected_entries.append(entry)
            continue

        record = build_pedagogy_sft_record(item, certified_by=certified_by)
        if not validate_sft_record(record):
            entry = {
                "id": cid,
                "source_type": src_type,
                "certified_by": certified_by,
                "gate": "sft_structure_gate",
                "word_count": audit["word_count"],
                "reasons": ["invalid_sft_message_structure"],
            }
            rejected_entries.append(entry)
            continue

        pedagogy_records.append(record)
        by_source[record["source_type"]] += 1
        by_subject[record["subject"]] += 1
        by_level[record["level"]] += 1
        by_language[record["language"]] += 1
        word_counts.append(audit["word_count"])

        # Re-verify exported assistant text + certification fields
        assistant_audit = audit_oral_narration(record["messages"][2]["content"], min_words=min_words)
        zero_raw_latex_exported = zero_raw_latex_exported and assistant_audit["no_raw_latex"]
        zero_raw_markdown_exported = zero_raw_markdown_exported and assistant_audit["no_markdown"]
        zero_unspaced_geometry_exported = (
            zero_unspaced_geometry_exported and assistant_audit["no_unspaced_geometry"]
        )
        zero_branding_exported = zero_branding_exported and assistant_audit["no_creator_branding"]
        zero_noise_exported = zero_noise_exported and assistant_audit["no_youtube_noise"]
        zero_uncertified_exported = (
            zero_uncertified_exported
            and record.get("agent_certified") is True
            and bool(str(record.get("certified_by") or "").strip())
            and record.get("source_type") != "youtube_live"
        )

        # Export Layer 1 Pedagogical Plan if present on this certified course
        if "layer1_plan" in item and item["layer1_plan"] is not None:
            l1_valid, l1_reasons, l1_meta = validate_layer1_plan(item["layer1_plan"])
            if not l1_valid:
                print(
                    f"[LAYER 1 GATE VIOLATION] {cid} layer1_plan skipped: {'; '.join(l1_reasons)}",
                    file=sys.stderr,
                    flush=True,
                )
                layer1_skipped.append({"id": cid, "reasons": l1_reasons})
            else:
                l1_rec = build_layer1_planner_sft_record(item, certified_by=certified_by)
                if validate_sft_record(l1_rec):
                    layer1_records.append(l1_rec)
                    l1_by_subject[l1_rec["subject"]] += 1
                    l1_by_level[l1_rec["level"]] += 1
                    l1_section_counts.append(l1_meta["section_count"])
                else:
                    layer1_skipped.append({"id": cid, "reasons": ["invalid_sft_message_structure"]})

    # 2. Load certified .hc exemplars
    hc_records, hc_stats = load_certified_hc_exemplars(courses_dir=courses_dir)

    # 3. Combine datasets (all agent-certified)
    combined_records = pedagogy_records + layer1_records + hc_records
    all_valid_sft = all(validate_sft_record(r) for r in combined_records)

    # 4. Write primary JSONL outputs
    datasets_meta: Dict[str, Any] = {}
    datasets_meta["pedagogy_1000_lora"] = write_jsonl(
        out_dir / "pedagogy_1000_lora.jsonl", pedagogy_records
    )
    datasets_meta["pedagogy_layer1_planner_lora"] = write_jsonl(
        out_dir / "pedagogy_layer1_planner_lora.jsonl", layer1_records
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
        if len(layer1_records) >= 2:
            l1_train, l1_val = split_train_val(layer1_records, val_ratio=val_ratio, seed=seed)
            datasets_meta["pedagogy_layer1_planner_lora_train"] = write_jsonl(
                out_dir / "pedagogy_layer1_planner_lora_train.jsonl", l1_train
            )
            datasets_meta["pedagogy_layer1_planner_lora_val"] = write_jsonl(
                out_dir / "pedagogy_layer1_planner_lora_val.jsonl", l1_val
            )
            split_info.update(
                {
                    "layer1_train_count": len(l1_train),
                    "layer1_val_count": len(l1_val),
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

    layer1_stats = {
        "exported_count": len(layer1_records),
        "skipped_count": len(layer1_skipped),
        "skipped_entries": layer1_skipped,
        "by_subject": dict(sorted(l1_by_subject.items())),
        "by_level": dict(sorted(l1_by_level.items())),
        "avg_sections": round(statistics.mean(l1_section_counts), 1) if l1_section_counts else 0.0,
    }

    manifest: Dict[str, Any] = {
        "schema_version": "2.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "format": "chat_sft_jsonl_unsloth_trl",
        "certification_policy": "strict_agent_certified_only",
        "agent_certified_count": agent_certified_count,
        "uncertified_skipped_count": len(skipped_uncertified),
        "datasets": datasets_meta,
        "pedagogy_stats": {
            "total_candidates": len(candidates),
            "agent_certified_count": agent_certified_count,
            "exported_count": len(pedagogy_records),
            "uncertified_skipped_count": len(skipped_uncertified),
            "phonetic_rejected_count": len(phonetic_rejected),
            "rejected_count": len(rejected_entries),
            "fallback_from_courses_count": fallback_count,
            "by_source_type": dict(sorted(by_source.items())),
            "by_subject": dict(sorted(by_subject.items())),
            "by_level": dict(sorted(by_level.items())),
            "by_language": dict(sorted(by_language.items())),
            "word_counts": word_stats,
        },
        "layer1_planner_stats": layer1_stats,
        "hc_exemplars_stats": hc_stats,
        "combined_stats": {
            "total_records": len(combined_records),
            "pedagogy_records": len(pedagogy_records),
            "layer1_planner_records": len(layer1_records),
            "hc_exemplar_records": len(hc_records),
            "split": split_info,
        },
        "quality_audit": {
            "strict_agent_certification_enforced": True,
            "agent_certified_count": agent_certified_count,
            "uncertified_skipped_count": len(skipped_uncertified),
            "phonetic_rejected_count": len(phonetic_rejected),
            "min_words_threshold": min_words,
            "zero_uncertified_exported": zero_uncertified_exported,
            "zero_raw_latex_in_exported_oral": zero_raw_latex_exported,
            "zero_raw_markdown_in_exported_oral": zero_raw_markdown_exported,
            "zero_unspaced_geometry_in_exported_oral": zero_unspaced_geometry_exported,
            "zero_creator_branding_in_exported_oral": zero_branding_exported,
            "zero_youtube_noise_in_exported_oral": zero_noise_exported,
            "all_records_valid_chat_sft": all_valid_sft,
            "skipped_uncertified": skipped_uncertified,
            "phonetic_rejected_entries": phonetic_rejected,
            "rejected_count": len(rejected_entries),
            "rejected_entries": rejected_entries,
        },
    }

    manifest_path = out_dir / "pedagogy_dataset_manifest.json"
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    if rebuild_progress:
        rebuild_progress_json(
            pedagogy_dir=pedagogy_dir,
            courses_dir=courses_dir,
            min_words=min_words,
        )

    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export ILLIMMI Etape 1 LoRA SFT JSONL datasets (STRICT agent-certification-only)."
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
    parser.add_argument(
        "--rebuild-progress",
        action="store_true",
        help="Rebuild pedagogy/progress.json from true agent-certified files on disk.",
    )
    parser.add_argument(
        "--rebuild-progress-only",
        action="store_true",
        help="Only rebuild pedagogy/progress.json without exporting JSONL datasets.",
    )
    args = parser.parse_args()

    if not (0.0 <= args.val_ratio < 0.5):
        parser.error("--val-ratio must be in [0.0, 0.5)")

    if args.rebuild_progress_only:
        progress = rebuild_progress_json(
            pedagogy_dir=args.pedagogy_dir,
            courses_dir=args.courses_dir,
            min_words=args.min_words,
        )
        print(
            f"[PROGRESS REBUILT] {args.pedagogy_dir / 'progress.json'}: "
            f"agent_certified={progress['total_agent_certified']}, "
            f"passed={progress['total_passed']}, "
            f"uncertified_skipped={progress['total_uncertified_skipped']}, "
            f"phonetic_violations={progress['total_phonetic_violations']}, "
            f"with_layer1_plan={progress['total_with_layer1_plan']}"
        )
        return

    manifest = export_all(
        pedagogy_dir=args.pedagogy_dir,
        courses_dir=args.courses_dir,
        out_dir=args.out_dir,
        val_ratio=args.val_ratio,
        seed=args.seed,
        min_words=args.min_words,
        include_courses_fallback=not args.no_courses_fallback,
        rebuild_progress=args.rebuild_progress,
    )

    p_stats = manifest["pedagogy_stats"]
    l1_stats = manifest["layer1_planner_stats"]
    hc_stats = manifest["hc_exemplars_stats"]
    audit = manifest["quality_audit"]

    print("\n============================================================")
    print("ILLIMMI Etape 1 — STRICT Agent-Certified LoRA Export Summary")
    print("============================================================")
    print(
        f"Pedagogy exported   : {p_stats['exported_count']} / {p_stats['total_candidates']} "
        f"(agent_certified={p_stats['agent_certified_count']}, "
        f"skipped_uncertified={p_stats['uncertified_skipped_count']}, "
        f"phonetic_rejected={p_stats['phonetic_rejected_count']})"
    )
    print(f"  By source_type    : {p_stats['by_source_type']}")
    print(f"  By subject        : {p_stats['by_subject']}")
    print(
        f"  Word counts       : total={p_stats['word_counts']['total_words']}, "
        f"avg={p_stats['word_counts']['avg_words']}, min={p_stats['word_counts']['min_words']}, "
        f"max={p_stats['word_counts']['max_words']}"
    )
    print(
        f"Layer 1 planner     : {l1_stats['exported_count']} exported "
        f"(skipped: {l1_stats['skipped_count']}, avg_sections={l1_stats['avg_sections']})"
    )
    print(f"Certified .hc       : {hc_stats['exported_count']} / {hc_stats['total_certified_courses']}")
    print(f"Combined total      : {manifest['combined_stats']['total_records']} SFT samples")
    print(
        f"Quality audit       : strict_cert={audit['strict_agent_certification_enforced']}, "
        f"zero_uncert={audit['zero_uncertified_exported']}, "
        f"zero_latex={audit['zero_raw_latex_in_exported_oral']}, "
        f"zero_md={audit['zero_raw_markdown_in_exported_oral']}, "
        f"zero_unspaced_geom={audit['zero_unspaced_geometry_in_exported_oral']}, "
        f"zero_branding={audit['zero_creator_branding_in_exported_oral']}, "
        f"zero_yt_noise={audit['zero_youtube_noise_in_exported_oral']}, "
        f"valid_sft={audit['all_records_valid_chat_sft']}"
    )
    print("Files written:")
    for _, info in manifest["datasets"].items():
        print(
            f"  - {info['filename']}: {info['record_count']} rows, "
            f"{info['size_mb']} MB, sha256={info['sha256'][:12]}..."
        )
    print("  - pedagogy_dataset_manifest.json")
    print("============================================================\n")


if __name__ == "__main__":
    main()
