#!/usr/bin/env python3
"""
Automated Verification Test Suite for ILLIMMI Étape 1
=====================================================
Covers:
1. TranscriptSanitizer (creator scrubbing, YouTube noise, math phonetics, LaTeX/Markdown zero-leak, quality audit)
2. Pedagogy-Only Pipeline (schema contract, harvesting priority, resume/cache, quality gate, real pedagogy/*.json audit)
3. LoRA JSONL Exporter (Chat SFT format, strict quality gate, 45/45 certified .hc exemplars, manifest & SHA-256 integrity)
4. Google Drive Sync (--dry-run mode, no secret/credential leaks, graceful auth failure, milestone reporting)

Run with:
    python -m unittest corpus_illimmi_1000/tools/test_pedagogy_pipeline.py -v
or:
    pytest corpus_illimmi_1000/tools/test_pedagogy_pipeline.py -v
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
CORPUS_DIR = TOOLS_DIR.parent
REPO_ROOT = CORPUS_DIR.parent
PEDAGOGY_DIR = CORPUS_DIR / "pedagogy"
COURSES_DIR = CORPUS_DIR / "courses"
TRAINING_DIR = CORPUS_DIR / "training_data"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import export_pedagogy_lora as exporter
import pedagogy_pipeline as pipeline
import sync_pedagogy_drive as drive_sync
from transcript_sanitizer import TranscriptSanitizer


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _make_clean_pedagogy_prose(word_target: int = 160, language: str = "fr") -> str:
    if language == "en":
        para1 = (
            "Today we are going to study the present perfect tense in English and understand "
            "why it connects past actions to the present moment. First of all, let us look at "
            "a simple concrete example: when you say I have lived in Lyon for five years, the "
            "action started in the past and continues right now. Notice that we form this tense "
            "with the auxiliary have or has followed by the past participle of the main verb."
        )
        para2 = (
            "Now let us compare it with the simple past tense to avoid the most common mistake "
            "made by French learners. If you mention a finished time expression such as yesterday "
            "or in 2019, you must use the simple past instead. For example, we say I visited "
            "London last summer, never I have visited London last summer. In conclusion, always "
            "ask yourself whether the time frame is completely closed or still open today."
        )
    else:
        para1 = (
            "Aujourd'hui nous allons étudier en détail la notion de fonction affine en classe de "
            "seconde et comprendre sa représentation graphique. Tout d'abord, rappelons qu'une "
            "fonction affine associe à tout nombre réel x le nombre a fois x plus b, où a est "
            "le coefficient directeur et b est l'ordonnée à l'origine. Prenons un exemple concret "
            "pour bien visualiser cette relation : si f de x égal 2 fois x plus 3, alors l'image "
            "de zéro vaut trois et la droite monte lorsque x augmente."
        )
        para2 = (
            "Ensuite, regardons comment déterminer graphiquement le coefficient directeur à partir "
            "de deux points distincts de la droite. Lorsque l'on avance d'une unité vers la droite "
            "sur l'axe des abscisses, la variation verticale correspond exactement à la valeur de a. "
            "Attention toutefois au signe du coefficient directeur : s'il est négatif, la fonction "
            "est strictement décroissante sur l'ensemble des réels. En conclusion, maîtriser ces "
            "deux paramètres permet de tracer et d'interpréter n'importe quelle droite rapidement."
        )
    text = f"{para1}\n\n{para2}"
    while len(text.split()) < word_target:
        text += f"\n\n{para2}"
    return text


# ===========================================================================
# 1. TranscriptSanitizer Tests
# ===========================================================================
class TestTranscriptSanitizer(unittest.TestCase):
    def test_removes_youtuber_names_and_brandings(self) -> None:
        raw = (
            "Bonjour à tous c'est Yvan Monka de m@ths-et-tiques ! "
            "Avec Florence Raffin, Romain Bourdel, Paul Olivier et Amélie Vioux de commentairecomposé.fr, "
            "ainsi que Hedacademy et Mathrix, nous étudions les suites numériques. "
            "Rappelons la définition d'une suite arithmétique : chaque terme s'obtient en ajoutant une raison constante."
        )
        cleaned = TranscriptSanitizer.sanitize(raw, course_title="Suites", level="Première")
        lower = cleaned.lower()
        for forbidden in (
            "yvan monka",
            "m@ths",
            "maths-et-tiques",
            "florence raffin",
            "romain bourdel",
            "paul olivier",
            "amélie vioux",
            "commentairecomposé",
            "hedacademy",
            "mathrix",
        ):
            self.assertNotIn(forbidden, lower, f"Creator branding leaked: {forbidden}")
        self.assertIn("suite arithmétique", lower)
        self.assertIn("raison constante", lower)

    def test_removes_youtube_promo_noise_fr_and_en(self) -> None:
        raw_fr = (
            "[Musique] Bienvenue sur ma chaîne YouTube ! Dans cette vidéo nous résolvons une équation "
            "du second degré étape par étape. N'hésitez pas à vous abonner, activez la petite cloche "
            "des notifications et mettez un gros pouce bleu ! Le lien est dans la description pour "
            "télécharger la fiche gratuite et merci à notre sponsor. Calculons d'abord le discriminant."
        )
        cleaned_fr = TranscriptSanitizer.sanitize(raw_fr, language="fr")
        lower_fr = cleaned_fr.lower()
        for noise in ("abonner", "cloche", "pouce bleu", "description", "sponsor", "chaîne", "[musique]", "cette vidéo"):
            self.assertNotIn(noise, lower_fr, f"FR YouTube noise leaked: {noise}")
        self.assertIn("dans ce cours", lower_fr)
        self.assertIn("discriminant", lower_fr)

        raw_en = (
            "[Music] Welcome back to my YouTube channel! In this video I'm Emma from mmmEnglish. "
            "Don't forget to subscribe to my channel, hit the notification bell, give this video "
            "a thumbs up, and let me know in the comments below. Today we learn conditional clauses."
        )
        cleaned_en = TranscriptSanitizer.sanitize(raw_en, language="en")
        lower_en = cleaned_en.lower()
        for noise in ("mmmenglish", "subscribe", "notification bell", "thumbs up", "comments", "youtube channel"):
            self.assertNotIn(noise, lower_en, f"EN YouTube noise leaked: {noise}")
        self.assertIn("in this lesson", lower_en)
        self.assertIn("conditional clauses", lower_en)

    def test_math_phonetics_and_zero_latex_or_markdown_leaks(self) -> None:
        raw = (
            "# Cours sur les suites\n"
            "On étudie **très attentivement** la suite définie par $u_{n+1} = 0,5 u_n + 3$ "
            "avec $u_0 = 1$ et l'expression $\\frac{x^2 + 1}{2} + \\sqrt{x+1}$. "
            "Considérons aussi $\\vec{AB}$, $\\lim_{x \\to +\\infty} f(x)$, $f'(x)$, $f''(x)$, "
            "$x \\in \\mathbb{R}$, $x \\le 5$, $a \\iff b$, $\\ln(x)$ et $e^x$. "
            "Voici `inline_code`, ```python\nx=1\n```, __souligné__ et [la fiche](https://example.com/pdf)."
        )
        cleaned = TranscriptSanitizer.sanitize(raw, language="fr")

        # Expected phonetic conversions
        self.assertIn("u indice n plus 1", cleaned)
        self.assertIn("0 virgule 5", cleaned)
        self.assertIn("u indice n", cleaned)
        self.assertIn("u zéro", cleaned)
        self.assertIn("x au carré", cleaned)
        self.assertIn("sur 2", cleaned)
        self.assertIn("racine carrée de", cleaned)
        self.assertIn("vecteur AB", cleaned)
        self.assertIn("la limite quand x tend vers plus l'infini", cleaned)
        self.assertIn("f de x", cleaned)
        self.assertIn("f prime de x", cleaned)
        self.assertIn("f seconde de x", cleaned)
        self.assertIn("l'ensemble des réels", cleaned)
        self.assertIn("inférieur ou égal à", cleaned)
        self.assertIn("ce qui équivaut à", cleaned)
        self.assertIn("logarithme népérien", cleaned)
        self.assertTrue(
            "exponentielle de x" in cleaned or "e puissance x" in cleaned,
            f"Expected spoken exponential in: {cleaned}",
        )

        # Markdown link label preserved cleanly without broken `[la fiche](`
        self.assertIn("la fiche", cleaned)
        self.assertNotIn("[la fiche](", cleaned)
        self.assertNotIn("https://", cleaned)

        # Zero raw LaTeX or Markdown leaks
        for forbidden in ("$", "\\", "**", "__", "`", "```"):
            self.assertNotIn(forbidden, cleaned, f"Raw symbol leaked: {forbidden!r}")

        audit = TranscriptSanitizer.quality_audit(cleaned, language="fr", min_words=20)
        self.assertTrue(audit["no_raw_latex"])
        self.assertTrue(audit["no_markdown"])
        self.assertTrue(audit["no_creator_branding"])
        self.assertTrue(audit["no_youtube_noise"])

    def test_inline_latex_starting_with_digit_not_corrupted_to_dollars(self) -> None:
        raw = (
            "On résout l'équation $2x + 3 = 7$ puis on calcule $0,5 u_n + 3$ "
            "et $10^3$ pour $n \\ge 0$. Le manuel scolaire coûte $50."
        )
        cleaned = TranscriptSanitizer.sanitize(raw, language="fr")
        self.assertNotIn("dollarsx", cleaned.lower())
        self.assertNotIn("0 virgule 5 dollars", cleaned.lower())
        self.assertNotIn("10 dollars", cleaned.lower())
        self.assertIn("50 dollars", cleaned.lower())
        self.assertNotIn("$", cleaned)

    def test_preserves_full_authentic_pedagogy_without_truncation(self) -> None:
        long_raw = _make_clean_pedagogy_prose(word_target=650, language="fr")
        cleaned = TranscriptSanitizer.sanitize(long_raw, language="fr")
        self.assertGreaterEqual(len(cleaned.split()), 600)
        self.assertGreaterEqual(len([p for p in cleaned.split("\n\n") if p.strip()]), 3)

    def test_quality_audit_catches_violations(self) -> None:
        good = _make_clean_pedagogy_prose(word_target=160, language="fr")
        self.assertTrue(TranscriptSanitizer.quality_audit(good)["passed"])

        self.assertFalse(TranscriptSanitizer.quality_audit(good + " $\\frac{1}{2}$")["no_raw_latex"])
        self.assertFalse(TranscriptSanitizer.quality_audit(good + " **important**")["no_markdown"])
        self.assertFalse(TranscriptSanitizer.quality_audit(good + " Yvan Monka")["no_creator_branding"])
        self.assertFalse(TranscriptSanitizer.quality_audit(good + " Mettez un pouce bleu")["no_youtube_noise"])
        self.assertFalse(TranscriptSanitizer.quality_audit("Trop court.")["min_word_count_ok"])


# ===========================================================================
# 2. Pedagogy Pipeline Tests
# ===========================================================================
class TestPedagogyPipeline(unittest.TestCase):
    REQUIRED_SCHEMA_KEYS = {
        "id",
        "title",
        "subject",
        "level",
        "domain",
        "pedagogical_target",
        "language",
        "source_type",
        "youtube_video_id",
        "youtube_url",
        "youtube_channel",
        "youtube_video_title",
        "raw_word_count",
        "clean_word_count",
        "narration_pedagogique",
        "quality_checks",
        "created_at",
    }

    def test_cache_harvest_schema_resume_and_quality_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = root / "catalog.json"
            courses_dir = root / "courses"
            raw_dir = root / "raw"
            proc_dir = root / "processed"
            out_dir = root / "pedagogy"

            catalog = [
                {
                    "id": "MATH_T1",
                    "title": "Fonctions affines",
                    "subject": "Mathématiques",
                    "level": "Seconde",
                    "domain": "Fonctions",
                    "author": "Yvan Monka",
                },
                {
                    "id": "LANG_EN_T1",
                    "title": "Present Perfect",
                    "subject": "Anglais",
                    "level": "Première",
                    "domain": "Grammaire Anglaise",
                    "author": "mmmEnglish",
                },
                {
                    "id": "PHYS_SHORT",
                    "title": "Cours trop court",
                    "subject": "Physique-Chimie",
                    "level": "Seconde",
                    "domain": "Mécanique",
                    "author": "Florence Raffin",
                },
            ]
            catalog_path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")

            # 1. Certified course
            c1 = courses_dir / "MATH_T1"
            c1.mkdir(parents=True)
            (c1 / "narration.txt").write_text(_make_clean_pedagogy_prose(180, "fr"), encoding="utf-8")
            (c1 / "metadata.json").write_text(
                json.dumps(
                    {
                        "id": "MATH_T1",
                        "pedagogical_target": "Maîtriser f de x égal ax plus b.",
                        "source_video": {"video_id": "abcDEF12345", "channel": "Yvan Monka", "title": "Fonctions"},
                    }
                ),
                encoding="utf-8",
            )

            # 2. Cached raw transcript (English, with creator + YouTube noise to sanitize)
            raw_dir.mkdir(parents=True)
            en_raw = (
                "Welcome back to my YouTube channel! I'm Emma from mmmEnglish. "
                "Don't forget to subscribe to my channel and hit the notification bell. "
                + _make_clean_pedagogy_prose(180, "en")
            )
            (raw_dir / "LANG_EN_T1_xyz98765432.txt").write_text(en_raw, encoding="utf-8")

            # 3. Cached transcript that passes >=60 raw words check but fails MIN_CLEAN_WORD_COUNT=80 after noise removal
            short_raw = (
                "Bonjour c'est Yvan Monka abonnez-vous à la chaîne activez la petite cloche "
                "mettez un pouce bleu le lien est dans la description "
                + " ".join(["mot"] * 50)
            )
            (raw_dir / "PHYS_SHORT_short123456.txt").write_text(short_raw, encoding="utf-8")

            # Run 1: --from-cache-only
            res1 = pipeline.run_pipeline(
                catalog_path=catalog_path,
                output_dir=out_dir,
                courses_dir=courses_dir,
                raw_dir=raw_dir,
                processed_dir=proc_dir,
                from_cache_only=True,
                workers=2,
            )
            self.assertEqual(res1["succeeded"], 2)
            self.assertEqual(res1["failed"], 1)
            self.assertFalse((out_dir / "PHYS_SHORT.json").exists(), "Failed quality-gate course should not be written")

            # Validate schema on MATH_T1 & LANG_EN_T1
            m1 = json.loads((out_dir / "MATH_T1.json").read_text(encoding="utf-8"))
            self.assertTrue(self.REQUIRED_SCHEMA_KEYS.issubset(m1.keys()))
            self.assertEqual(m1["source_type"], "certified_course")
            self.assertEqual(m1["language"], "fr")
            self.assertEqual(m1["youtube_video_id"], "abcDEF12345")
            self.assertTrue(m1["quality_checks"]["passed"])

            e1 = json.loads((out_dir / "LANG_EN_T1.json").read_text(encoding="utf-8"))
            self.assertTrue(self.REQUIRED_SCHEMA_KEYS.issubset(e1.keys()))
            self.assertEqual(e1["source_type"], "cached_transcript")
            self.assertEqual(e1["language"], "en")
            self.assertEqual(e1["youtube_video_id"], "xyz98765432")
            self.assertTrue(e1["quality_checks"]["passed"])
            self.assertNotIn("mmmenglish", e1["narration_pedagogique"].lower())

            # Run 2: --resume should skip the 2 valid files
            res2 = pipeline.run_pipeline(
                catalog_path=catalog_path,
                output_dir=out_dir,
                courses_dir=courses_dir,
                raw_dir=raw_dir,
                processed_dir=proc_dir,
                from_cache_only=True,
                resume=True,
                workers=2,
            )
            self.assertEqual(res2["skipped"], 2)
            self.assertEqual(res2["attempted"], 1)  # only PHYS_SHORT retried
            self.assertTrue((out_dir / "progress.json").exists())

    def test_real_pedagogy_directory_artifacts(self) -> None:
        self.assertTrue(PEDAGOGY_DIR.exists(), "corpus_illimmi_1000/pedagogy/ must exist")
        course_files = sorted(p for p in PEDAGOGY_DIR.glob("*.json") if p.name != "progress.json")
        self.assertGreaterEqual(len(course_files), 45, "Expected at least all 45 certified courses in pedagogy/")

        core_keys = {
            "id",
            "title",
            "subject",
            "level",
            "domain",
            "pedagogical_target",
            "language",
            "source_type",
            "narration_pedagogique",
            "created_at",
        }
        valid_source_types = {
            "certified_course",
            "agent_authored_from_youtube",
            "cached_transcript",
            "youtube_live",
        }
        for jf in course_files:
            data = json.loads(jf.read_text(encoding="utf-8"))
            self.assertTrue(
                core_keys.issubset(data.keys()),
                f"{jf.name} missing core schema keys: {core_keys - set(data.keys())}",
            )
            self.assertIn(data["source_type"], valid_source_types)
            self.assertIn(data["language"], {"fr", "en"})
            text = str(data["narration_pedagogique"] or "")
            self.assertTrue(text.strip(), f"Empty narration in {jf.name}")
            if "clean_word_count" in data and data["source_type"] != "agent_authored_from_youtube":
                self.assertEqual(data["clean_word_count"], len(text.split()), f"word count mismatch in {jf.name}")

            # Every explicitly agent-certified file must pass the strict oral phonetic audit
            if data.get("agent_certified") is True:
                self.assertTrue(
                    str(data.get("certified_by") or "").strip(),
                    f"agent_certified=True without certified_by in {jf.name}",
                )
                re_audit = exporter.audit_oral_narration(text, min_words=80)
                self.assertTrue(
                    re_audit["passed"],
                    f"Strict phonetic audit failed on agent-certified {jf.name}: {re_audit['reasons']}",
                )

        progress_path = PEDAGOGY_DIR / "progress.json"
        self.assertTrue(progress_path.exists())
        progress = json.loads(progress_path.read_text(encoding="utf-8"))
        self.assertIn("total_completed", progress)
        self.assertIn("total_passed", progress)


# ===========================================================================
# 3. LoRA JSONL Exporter Tests (STRICT Agent-Certification + Phonetic Gate)
# ===========================================================================
def _make_sample_layer1_plan() -> dict:
    return {
        "subject": "Mathématiques",
        "level": "Seconde",
        "domain": "Géométrie",
        "duration_target": 240,
        "ton": "pédagogique, bienveillant et rigoureux",
        "concepts_cles": ["parallélogramme", "vecteur", "translation"],
        "plan_pedagogique": [
            {
                "section_id": "sec_1",
                "type": "accroche",
                "title": "1. Accroche concrète",
                "summary": "Découverte d'une translation sur un quadrillage.",
                "support_visuel_suggere": "draw polygone + draw arrow",
                "concepts_cles": ["translation", "déplacement"],
            },
            {
                "section_id": "sec_2",
                "type": "exemple_concret",
                "title": "2. Exemple sur un parallélogramme A B C D",
                "summary": "Construction pas à pas d'un parallélogramme et égalité de vecteurs.",
                "support_visuel_suggere": "draw polygone + draw arrow",
                "concepts_cles": ["parallélogramme A B C D", "vecteur A B"],
            },
            {
                "section_id": "sec_3",
                "type": "definition_formelle",
                "title": "3. Définition formelle",
                "summary": "Énoncé rigoureux de l'égalité vectorielle.",
                "support_visuel_suggere": "text",
                "concepts_cles": ["direction", "sens", "norme"],
            },
            {
                "section_id": "sec_4",
                "type": "erreur_frequente",
                "title": "4. Piège classique sur l'ordre des sommets",
                "summary": "Ne pas confondre parallélogramme A B C D et A B D C.",
                "support_visuel_suggere": "draw polygone + mouse move",
                "concepts_cles": ["ordre des sommets"],
            },
        ],
    }


class TestExportPedagogyLora(unittest.TestCase):
    def test_strict_agent_certification_gate_rejects_uncertified_and_regex_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ped_dir = root / "pedagogy"
            courses_dir = root / "courses"
            out_dir = root / "out"
            ped_dir.mkdir()
            courses_dir.mkdir()

            base_prose = (
                _make_clean_pedagogy_prose(150, "fr")
                + "\n\nTraçons le parallélogramme A B C D et le triangle A B C, puis "
                "observons le segment A B et la droite A B ainsi que le vecteur A B."
            )

            records = [
                # MUST PASS: explicitly agent-certified with certified_by + layer1_plan
                {
                    "id": "MATH_CERT_01",
                    "title": "Vecteurs et parallélogrammes",
                    "subject": "Mathématiques",
                    "level": "Seconde",
                    "domain": "Géométrie",
                    "pedagogical_target": "Maîtriser le lien entre vecteurs et parallélogrammes.",
                    "language": "fr",
                    "source_type": "agent_authored_from_youtube",
                    "authored_by": "author-1",
                    "agent_certified": True,
                    "certified_by": "certifier",
                    "layer1_plan": _make_sample_layer1_plan(),
                    "narration_pedagogique": base_prose,
                },
                # MUST REJECT: regex-only youtube_live (no certification)
                {
                    "id": "YT_REGEX_01",
                    "title": "Cours regex brut",
                    "subject": "Mathématiques",
                    "level": "Seconde",
                    "language": "fr",
                    "source_type": "youtube_live",
                    "narration_pedagogique": base_prose,
                },
                # MUST REJECT: youtube_live even if agent_certified were erroneously true
                {
                    "id": "YT_REGEX_FAKE_CERT",
                    "title": "Cours regex faussement marqué",
                    "subject": "Mathématiques",
                    "level": "Seconde",
                    "language": "fr",
                    "source_type": "youtube_live",
                    "agent_certified": True,
                    "certified_by": "someone",
                    "narration_pedagogique": base_prose,
                },
                # MUST REJECT: agent_authored_from_youtube awaiting certifier (agent_certified=False)
                {
                    "id": "AUTHORED_PENDING_01",
                    "title": "Cours en attente de certification",
                    "subject": "Mathématiques",
                    "level": "Seconde",
                    "language": "fr",
                    "source_type": "agent_authored_from_youtube",
                    "authored_by": "author-2",
                    "agent_certified": False,
                    "layer1_plan": _make_sample_layer1_plan(),
                    "narration_pedagogique": base_prose,
                },
                # MUST REJECT: agent_certified=True but certified_by is empty
                {
                    "id": "CERT_NO_SIGNER",
                    "title": "Cours sans signataire",
                    "subject": "Mathématiques",
                    "level": "Seconde",
                    "language": "fr",
                    "source_type": "agent_authored_from_youtube",
                    "agent_certified": True,
                    "certified_by": "",
                    "narration_pedagogique": base_prose,
                },
                # MUST REJECT: cached_transcript without agent certification
                {
                    "id": "CACHED_UNCERT_01",
                    "title": "Cache non certifié",
                    "subject": "Physique-Chimie",
                    "level": "Première",
                    "language": "fr",
                    "source_type": "cached_transcript",
                    "narration_pedagogique": base_prose,
                },
                # MUST REJECT: certified_course with agent_certified=False
                {
                    "id": "CERT_COURSE_REVOKED",
                    "title": "Cours certifié révoqué",
                    "subject": "Mathématiques",
                    "level": "Seconde",
                    "language": "fr",
                    "source_type": "certified_course",
                    "agent_certified": False,
                    "narration_pedagogique": base_prose,
                },
            ]
            for rec in records:
                (ped_dir / f"{rec['id']}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

            manifest = exporter.export_all(
                pedagogy_dir=ped_dir,
                courses_dir=courses_dir,
                out_dir=out_dir,
                val_ratio=0.0,
                min_words=80,
                include_courses_fallback=False,
                rebuild_progress=True,
            )

            self.assertEqual(manifest["agent_certified_count"], 1)
            self.assertEqual(manifest["uncertified_skipped_count"], 6)
            self.assertEqual(manifest["pedagogy_stats"]["exported_count"], 1)
            self.assertEqual(manifest["pedagogy_stats"]["uncertified_skipped_count"], 6)
            self.assertEqual(manifest["layer1_planner_stats"]["exported_count"], 1)
            self.assertTrue(manifest["quality_audit"]["strict_agent_certification_enforced"])
            self.assertTrue(manifest["quality_audit"]["zero_uncertified_exported"])
            self.assertTrue(manifest["quality_audit"]["zero_unspaced_geometry_in_exported_oral"])

            skipped_ids = {e["id"] for e in manifest["quality_audit"]["skipped_uncertified"]}
            self.assertEqual(
                skipped_ids,
                {
                    "YT_REGEX_01",
                    "YT_REGEX_FAKE_CERT",
                    "AUTHORED_PENDING_01",
                    "CERT_NO_SIGNER",
                    "CACHED_UNCERT_01",
                    "CERT_COURSE_REVOKED",
                },
            )

            # Verify progress.json rebuilt cleanly from true agent-certified files
            progress = json.loads((ped_dir / "progress.json").read_text(encoding="utf-8"))
            self.assertEqual(progress["total_agent_certified"], 1)
            self.assertEqual(progress["total_passed"], 1)
            self.assertEqual(progress["total_uncertified_skipped"], 6)
            self.assertEqual(progress["total_with_layer1_plan"], 1)
            self.assertIn("MATH_CERT_01", progress["completed_ids"])
            self.assertNotIn("YT_REGEX_01", progress["completed_ids"])

    def test_secondary_phonetic_gate_catches_unspaced_geometry_and_passes_spaced(self) -> None:
        base = _make_clean_pedagogy_prose(120, "fr")

        # Spaced geometry letters MUST PASS cleanly
        spaced_good = (
            f"{base}\n\nConsidérons le parallélogramme A B C D, le triangle A B C, "
            "le segment A B, la droite A B et le vecteur A B ainsi que le repère O I J."
        )
        good_audit = exporter.audit_oral_narration(spaced_good, min_words=80)
        self.assertTrue(good_audit["passed"], f"Spaced geometry should pass: {good_audit}")
        self.assertTrue(good_audit["no_unspaced_geometry"])

        # Unspaced geometry clusters MUST BE CAUGHT
        bad_cases = [
            ("ABCD", f"{base} Considérons le parallélogramme ABCD."),
            ("triangle ABC", f"{base} Traçons le triangle ABC rectangle en A."),
            ("[AB]", f"{base} Le milieu du segment [AB] est le point I."),
            ("(AB)", f"{base} La droite (AB) est parallèle à l'axe."),
            ("segment AB", f"{base} Mesurons la longueur du segment AB."),
            ("vecteur AB", f"{base} Le vecteur AB représente la translation."),
            ("EFGH", f"{base} Soit le quadrilatère EFGH."),
            ("IJKL", f"{base} Construisons le carré IJKL."),
            ("MNPQ", f"{base} Observons le losange MNPQ."),
            ("raw_op", f"{base} On obtient x <= 5 dans ce cas."),
            ("raw_caret", f"{base} On calcule x^2 plus 1."),
            ("raw_sub", f"{base} La suite u_n est croissante."),
            ("yt_video", f"{base} Dans cette vidéo nous allons étudier les fonctions."),
        ]
        for label, text in bad_cases:
            audit = exporter.audit_oral_narration(text, min_words=80)
            self.assertFalse(audit["passed"], f"Secondary phonetic gate missed violation '{label}'")
            if label not in ("raw_op", "raw_caret", "raw_sub", "yt_video"):
                self.assertFalse(
                    audit["no_unspaced_geometry"],
                    f"no_unspaced_geometry should be False for '{label}': {audit}",
                )

    def test_exporter_quality_gate_and_splits_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ped_dir = root / "pedagogy"
            courses_dir = root / "courses"
            out_dir = root / "out"
            ped_dir.mkdir()
            courses_dir.mkdir()

            # 2 valid agent-certified records (FR with spaced geometry + layer1_plan, EN)
            # + 4 invalid certified records (LaTeX, Markdown, unspaced ABCD, too short)
            # + 1 uncertified youtube_live record
            valid_fr = {
                "id": "MATH_001",
                "title": "Fonctions affines et géométrie",
                "subject": "Mathématiques",
                "level": "Seconde",
                "domain": "Fonctions",
                "pedagogical_target": "Maîtriser les fonctions affines",
                "language": "fr",
                "source_type": "agent_authored_from_youtube",
                "authored_by": "author-1",
                "agent_certified": True,
                "certified_by": "certifier",
                "layer1_plan": _make_sample_layer1_plan(),
                "narration_pedagogique": (
                    _make_clean_pedagogy_prose(160, "fr")
                    + " Traçons le parallélogramme A B C D et le segment A B."
                ),
            }
            valid_en = {
                "id": "LANG_EN_001",
                "title": "Present Perfect",
                "subject": "Anglais",
                "level": "Première",
                "domain": "Grammar",
                "pedagogical_target": "Master present perfect",
                "language": "en",
                "source_type": "agent_authored_from_youtube",
                "authored_by": "author-2",
                "agent_certified": True,
                "certified_by": "certifier",
                "narration_pedagogique": _make_clean_pedagogy_prose(160, "en"),
            }
            bad_latex = dict(valid_fr, id="BAD_LATEX", narration_pedagogique=_make_clean_pedagogy_prose(160) + " $\\frac{1}{2}$")
            bad_md = dict(valid_fr, id="BAD_MD", narration_pedagogique=_make_clean_pedagogy_prose(160) + " **gras**")
            bad_geom = dict(valid_fr, id="BAD_GEOM", narration_pedagogique=_make_clean_pedagogy_prose(160) + " Le triangle ABC et [AB].")
            bad_short = dict(valid_fr, id="BAD_SHORT", narration_pedagogique="Bonjour, cours trop court.")
            uncert_yt = {
                "id": "UNCERT_YT",
                "title": "Non certifié",
                "subject": "Mathématiques",
                "level": "Seconde",
                "language": "fr",
                "source_type": "youtube_live",
                "narration_pedagogique": _make_clean_pedagogy_prose(160, "fr"),
            }

            for rec in (valid_fr, valid_en, bad_latex, bad_md, bad_geom, bad_short, uncert_yt):
                (ped_dir / f"{rec['id']}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
            # Ensure progress.json is ignored
            (ped_dir / "progress.json").write_text(json.dumps({"total_completed": 7}), encoding="utf-8")

            # One certified .hc course
            cdir = courses_dir / "MATH_001"
            cdir.mkdir()
            (cdir / "metadata.json").write_text(
                json.dumps(
                    {
                        "id": "MATH_001",
                        "title": "Fonctions",
                        "subject": "Mathématiques",
                        "level": "Seconde",
                        "duration_seconds": 120.0,
                        "certified_by": "antigravity-argon",
                        "status": "COMPLETED",
                    }
                ),
                encoding="utf-8",
            )
            (cdir / "user_prompt.txt").write_text("Explique les fonctions affines.", encoding="utf-8")
            (cdir / "narration.txt").write_text(_make_clean_pedagogy_prose(160, "fr"), encoding="utf-8")
            (cdir / "course.hc").write_text('course "Fonctions" {\n  idgap = 100;\n}\n', encoding="utf-8")

            manifest = exporter.export_all(
                pedagogy_dir=ped_dir,
                courses_dir=courses_dir,
                out_dir=out_dir,
                val_ratio=0.25,
                seed=42,
                min_words=80,
                include_courses_fallback=False,
            )

            self.assertEqual(manifest["pedagogy_stats"]["agent_certified_count"], 6)
            self.assertEqual(manifest["pedagogy_stats"]["uncertified_skipped_count"], 1)
            self.assertEqual(manifest["pedagogy_stats"]["phonetic_rejected_count"], 4)
            self.assertEqual(manifest["pedagogy_stats"]["exported_count"], 2)
            self.assertEqual(manifest["pedagogy_stats"]["rejected_count"], 5)
            self.assertEqual(manifest["layer1_planner_stats"]["exported_count"], 1)
            self.assertEqual(manifest["hc_exemplars_stats"]["exported_count"], 1)
            self.assertEqual(manifest["combined_stats"]["total_records"], 4)
            self.assertTrue(manifest["quality_audit"]["strict_agent_certification_enforced"])
            self.assertTrue(manifest["quality_audit"]["zero_uncertified_exported"])
            self.assertTrue(manifest["quality_audit"]["zero_raw_latex_in_exported_oral"])
            self.assertTrue(manifest["quality_audit"]["zero_raw_markdown_in_exported_oral"])
            self.assertTrue(manifest["quality_audit"]["zero_unspaced_geometry_in_exported_oral"])
            self.assertTrue(manifest["quality_audit"]["all_records_valid_chat_sft"])

            # Verify system prompt alignment with layer2_audio_system.md Rules 7-8
            ped_rows = [
                json.loads(ln)
                for ln in (out_dir / "pedagogy_1000_lora.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            fr_row = next(r for r in ped_rows if r["course_id"] == "MATH_001")
            self.assertIn("parallélogramme A B C D", fr_row["messages"][0]["content"])
            self.assertIn("triangle A B C", fr_row["messages"][0]["content"])

            # Verify Layer 1 planner JSONL has valid parseable JSON assistant output
            l1_rows = [
                json.loads(ln)
                for ln in (out_dir / "pedagogy_layer1_planner_lora.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            self.assertEqual(len(l1_rows), 1)
            parsed_l1 = json.loads(l1_rows[0]["messages"][2]["content"])
            self.assertGreaterEqual(len(parsed_l1["plan_pedagogique"]), 3)

            # Verify split counts sum to total
            comb_train = manifest["combined_stats"]["split"]["combined_train_count"]
            comb_val = manifest["combined_stats"]["split"]["combined_val_count"]
            self.assertEqual(comb_train + comb_val, 4)
            self.assertGreaterEqual(comb_val, 1)

            # Verify SHA-256 checksums match written files
            for ds_info in manifest["datasets"].values():
                fp = out_dir / ds_info["filename"]
                self.assertTrue(fp.exists())
                self.assertEqual(_sha256(fp), ds_info["sha256"])

    def test_real_generated_lora_datasets_and_manifest(self) -> None:
        manifest_path = TRAINING_DIR / "pedagogy_dataset_manifest.json"
        self.assertTrue(manifest_path.exists(), "pedagogy_dataset_manifest.json must exist")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        ped_jsonl = TRAINING_DIR / "pedagogy_1000_lora.jsonl"
        l1_jsonl = TRAINING_DIR / "pedagogy_layer1_planner_lora.jsonl"
        hc_jsonl = TRAINING_DIR / "certified_hc_exemplars_lora.jsonl"
        comb_jsonl = TRAINING_DIR / "illimmi_lora_combined.jsonl"
        for p in (ped_jsonl, l1_jsonl, hc_jsonl, comb_jsonl):
            self.assertTrue(p.exists(), f"Missing generated JSONL: {p}")

        # Verify strict certification manifest metadata
        self.assertIn("agent_certified_count", manifest)
        self.assertIn("uncertified_skipped_count", manifest)
        self.assertTrue(manifest["quality_audit"]["strict_agent_certification_enforced"])
        self.assertTrue(manifest["quality_audit"]["zero_uncertified_exported"])
        self.assertTrue(manifest["quality_audit"]["zero_unspaced_geometry_in_exported_oral"])

        # Verify every dataset checksum & row count recorded in manifest
        for _, info in manifest["datasets"].items():
            fp = TRAINING_DIR / info["filename"]
            self.assertTrue(fp.exists(), f"Manifest dataset missing: {fp}")
            self.assertEqual(_sha256(fp), info["sha256"], f"SHA-256 mismatch for {info['filename']}")
            lines = [ln for ln in fp.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), info["record_count"], f"Row count mismatch for {info['filename']}")

            for idx, ln in enumerate(lines):
                rec = json.loads(ln)
                self.assertTrue(exporter.validate_sft_record(rec), f"Invalid SFT record at {info['filename']}:{idx + 1}")
                self.assertEqual([m["role"] for m in rec["messages"]], ["system", "user", "assistant"])
                for m in rec["messages"]:
                    self.assertTrue(m["content"].strip())

                # Oral pedagogy records must be agent-certified & pass strict phonetic audit
                if rec.get("task") == "pedagogy_narration":
                    self.assertTrue(rec.get("agent_certified"), f"Uncertified record exported: {rec.get('id')}")
                    self.assertTrue(str(rec.get("certified_by") or "").strip(), f"Missing certified_by: {rec.get('id')}")
                    self.assertNotEqual(rec.get("source_type"), "youtube_live", f"Regex-only youtube_live leaked: {rec.get('id')}")
                    assistant_text = rec["messages"][2]["content"]
                    audit = exporter.audit_oral_narration(assistant_text, min_words=80)
                    self.assertTrue(audit["passed"], f"Oral audit failed on {rec.get('id')}: {audit['reasons']}")

                # Layer 1 planner records must have valid JSON assistant content
                if rec.get("task") == "layer1_pedagogical_plan":
                    self.assertTrue(rec.get("agent_certified"), f"Uncertified layer1 record exported: {rec.get('id')}")
                    parsed = json.loads(rec["messages"][2]["content"])
                    self.assertIsInstance(parsed, dict)

        # All 45 certified .hc courses must be included in certified_hc_exemplars_lora.jsonl
        certified_dirs = sorted(d.name for d in COURSES_DIR.iterdir() if d.is_dir())
        self.assertEqual(len(certified_dirs), 45)
        hc_rows = [json.loads(ln) for ln in hc_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(hc_rows), 45)
        hc_course_ids = sorted(r["course_id"] for r in hc_rows)
        self.assertEqual(hc_course_ids, certified_dirs)
        for r in hc_rows:
            hc_body = r["messages"][2]["content"]
            self.assertRegex(hc_body, r'(?m)^\s*course\s+"')

        # Combined count == pedagogy + layer1 + hc
        ped_rows = [json.loads(ln) for ln in ped_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
        l1_rows = [json.loads(ln) for ln in l1_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
        comb_rows = [json.loads(ln) for ln in comb_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(comb_rows), len(ped_rows) + len(l1_rows) + len(hc_rows))
        self.assertTrue(manifest["quality_audit"]["zero_raw_latex_in_exported_oral"])
        self.assertTrue(manifest["quality_audit"]["zero_raw_markdown_in_exported_oral"])
        self.assertTrue(manifest["quality_audit"]["all_records_valid_chat_sft"])


# ===========================================================================
# 4. Google Drive Sync Tests
# ===========================================================================
class TestSyncPedagogyDrive(unittest.TestCase):
    def test_no_hardcoded_secrets_or_env_reads(self) -> None:
        src = (TOOLS_DIR / "sync_pedagogy_drive.py").read_text(encoding="utf-8")
        # Must not embed Google API keys, OAuth client secrets, refresh tokens, or read .env/credentials.json
        forbidden_patterns = [
            r"AIza[0-9A-Za-z\-_]{20,}",
            r"GOCSPX-[0-9A-Za-z\-_]+",
            r"ya29\.[0-9A-Za-z\-_]+",
            r"1//[0-9A-Za-z\-_]+",
            r"BEGIN\s+PRIVATE\s+KEY",
            r"load_dotenv\(",
            r"open\([^)]*\.env",
            r"client_secret\.json",
        ]
        for pat in forbidden_patterns:
            self.assertIsNone(re.search(pat, src), f"Unsafe credential pattern found in sync_pedagogy_drive.py: {pat}")

    def test_dry_run_mode_cli_and_api_never_mutates_drive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp)
            (src_dir / "pedagogy_1000_lora.jsonl").write_text('{"id":"1"}\n', encoding="utf-8")
            (src_dir / "pedagogy_dataset_manifest.json").write_text('{"schema_version":"1.0"}\n', encoding="utf-8")

            with mock.patch.object(drive_sync, "find_gdrive_bin", return_value="gdrive"), \
                 mock.patch.object(drive_sync, "check_gdrive_auth", return_value=(True, "OK")), \
                 mock.patch.object(drive_sync, "upsert_to_drive") as mock_upsert, \
                 mock.patch.object(drive_sync, "find_or_create_drive_folder") as mock_mkdir:
                res = drive_sync.sync_datasets(
                    source_dir=src_dir,
                    folder_name="ILLIMMI_LoRA_Datasets",
                    dry_run=True,
                )
                self.assertTrue(res["ok"])
                self.assertTrue(res["dry_run"])
                self.assertTrue(res["auth_ready"])
                self.assertEqual(res["total_files"], 2)
                mock_upsert.assert_not_called()
                mock_mkdir.assert_not_called()

        # Real CLI --dry-run against training_data (non-mutating)
        proc = subprocess.run(
            [
                sys.executable,
                str(TOOLS_DIR / "sync_pedagogy_drive.py"),
                "--dry-run",
                "--only-pedagogy",
                "--folder-name",
                "ILLIMMI_LoRA_Datasets",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        self.assertEqual(proc.returncode, 0, f"--dry-run CLI failed: {proc.stderr}\n{proc.stdout}")
        self.assertIn("DRY-RUN", proc.stdout)
        self.assertIn("pedagogy_1000_lora.jsonl", proc.stdout)
        self.assertIn("pedagogy_dataset_manifest.json", proc.stdout)

    def test_auth_failure_fails_gracefully_without_hanging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp)
            (src_dir / "pedagogy_1000_lora.jsonl").write_text('{"id":"1"}\n', encoding="utf-8")
            prog_file = src_dir / ".pedagogy_sync_progress.json"

            with mock.patch.object(drive_sync, "find_gdrive_bin", return_value="gdrive"), \
                 mock.patch.object(drive_sync, "check_gdrive_auth", return_value=(False, "OAuth token expired")):
                res = drive_sync.sync_datasets(
                    source_dir=src_dir,
                    folder_name="ILLIMMI_LoRA_Datasets",
                    dry_run=False,
                    progress_file=prog_file,
                )
                self.assertFalse(res["ok"])
                self.assertFalse(res["auth_ready"])
                self.assertIn("expired", res["error"].lower())
                self.assertTrue(prog_file.exists())
                prog = json.loads(prog_file.read_text(encoding="utf-8"))
                self.assertFalse(prog["completed"])
                self.assertIn("expired", prog["error"].lower())

    def test_milestones_and_status_file_on_mocked_upload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp)
            for name in (
                "pedagogy_1000_lora.jsonl",
                "certified_hc_exemplars_lora.jsonl",
                "illimmi_lora_combined.jsonl",
                "pedagogy_dataset_manifest.json",
            ):
                (src_dir / name).write_text('{"ok": true}\n', encoding="utf-8")

            prog_file = src_dir / ".pedagogy_sync_progress.json"
            status_file = src_dir / "pedagogy_drive_sync_status.json"

            with mock.patch.object(drive_sync, "find_gdrive_bin", return_value="gdrive"), \
                 mock.patch.object(drive_sync, "check_gdrive_auth", return_value=(True, "OK")), \
                 mock.patch.object(drive_sync, "find_or_create_drive_folder", return_value="FOLDER123"), \
                 mock.patch.object(drive_sync, "list_drive_folder", return_value={}), \
                 mock.patch.object(drive_sync, "upsert_to_drive", side_effect=[
                     ("F1", "uploaded"),
                     ("F2", "uploaded"),
                     ("F3", "uploaded"),
                     ("F4", "uploaded"),
                 ]):
                res = drive_sync.sync_datasets(
                    source_dir=src_dir,
                    folder_name="ILLIMMI_LoRA_Datasets",
                    dry_run=False,
                    only_pedagogy=True,
                    progress_file=prog_file,
                    status_file=status_file,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["total_files"], 4)
                self.assertEqual(res["folder_id"], "FOLDER123")
                self.assertTrue(status_file.exists())
                prog = json.loads(prog_file.read_text(encoding="utf-8"))
                self.assertTrue(prog["completed"])
                self.assertEqual(prog["last_milestone"], 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
