# Roadmap ILLIMMI — Modèle Pédagogique LoRA & Démo Google Colab (`dsl_dev`)

## Objectif & Philosophie
Utiliser **les vrais professeurs** comme base pédagogique (plutôt que du texte synthétique générique), entraîner un **LoRA** dédié à la pédagogie orale, puis monter une **stack complète sur Google Colab (LLM fine-tuné + TTS humain)** pour les tests et la **vidéo démonstrative** de l'application.

> **Distinction Démo vs Production**
> - **Google Colab** : idéal pour l'entraînement LoRA, les tests et la vidéo démonstrative en direct.
> - **Production élèves finale** : viendra ultérieurement sur un hébergement d'inférence GPU dédié (avec les mêmes poids LoRA validés).

---

## Étape 1 — Pipeline rapide des 1 000 narrations pédagogiques (sans `.hc` ni images)
> **Statut actuel** : 57 / 1 000 cours déjà traités (45 certifiés + 12 YouTube live, 102 exemples SFT au total) et synchronisés sur Google Drive (`ILLIMMI_LoRA_Datasets`) ; pipeline prêt pour compléter les 1 000 cours via `python corpus_illimmi_1000/tools/pedagogy_pipeline.py --resume --workers 2 --delay 4.0`.

- **Base existante** : s'appuyer sur `corpus_illimmi_1000/tools/` (`fetch_transcripts.py`, `transcript_sanitizer.py`) et le catalogue `corpus_illimmi_1000/catalog/corpus_1000_full.json`.
- **Mode « Pédagogie seule »** :
  - [x] Récupération des transcriptions YouTube des professeurs (`corpus_illimmi_1000/tools/pedagogy_pipeline.py`, reprise via `--resume`, rate-limiter & circuit breaker).
  - [x] Nettoyage (suppression des noms de chaînes, « abonnez-vous », tics oraux, conversion phonétique des formules mathématiques via `corpus_illimmi_1000/tools/transcript_sanitizer.py`, zéro LaTeX/Markdown brut).
  - [x] Correction et structuration légère **en préservant la pédagogie et les exemples du professeur** (vérifié par `corpus_illimmi_1000/tools/test_pedagogy_pipeline.py` — 14/14 tests verts).
  - [x] Export d'un dataset JSONL propre (`pedagogy_1000_lora.jsonl`) + intégration des **45 cours `.hc` déjà certifiés** (`certified_hc_exemplars_lora.jsonl`, `illimmi_lora_combined.jsonl`, splits train/val et `pedagogy_dataset_manifest.json` via `corpus_illimmi_1000/tools/export_pedagogy_lora.py`).
  - [x] Sauvegarde des datasets sur **Google Drive** (`corpus_illimmi_1000/tools/sync_pedagogy_drive.py` — 8/8 fichiers synchronisés dans `ILLIMMI_LoRA_Datasets`).

---

## Étape 2 — Notebook Colab 1 : Fine-tuning LoRA
- Préparer un notebook `.ipynb` prêt à exécuter sur Google Colab (avec **Unsloth** pour compatibilité T4 / L4 / A100 et rapidité d'entraînement) :
  - [ ] Montage de Google Drive et chargement du dataset des 1 000 cours.
  - [ ] Fine-tuning LoRA d'un modèle open-source francophone performant (ex. **Qwen 2.5 / Qwen 3** ou **Gemma 3**).
  - [ ] Sauvegarde de l'adaptateur LoRA sur Google Drive.

---

## Étape 3 — Notebook Colab 2 : Serveur de démo (LLM LoRA + TTS humain)
- Préparer un second notebook `.ipynb` pour les tests et la vidéo démonstrative :
  - [ ] Chargement du **LLM + adaptateur LoRA** depuis Google Drive.
  - [ ] Benchmark rapide et chargement d'un **TTS français naturel/humain** sur GPU (ex. **Fish Speech**, **Chatterbox** ou **XTTS-v2** sur des phrases de mathématiques).
  - [ ] Exposition d'une API FastAPI + tunnel HTTPS temporaire (`cloudflared` / `ngrok`) pour que `illimmi_app` appelle directement le modèle fine-tuné et la voix sur Colab pendant la démo.
