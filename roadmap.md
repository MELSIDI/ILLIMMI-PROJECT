# Roadmap ILLIMMI — Modèle Pédagogique LoRA & Démo Google Colab (`dsl_dev`)

## Objectif & Philosophie
Utiliser **les vrais professeurs** comme base pédagogique (plutôt que du texte synthétique générique), entraîner un **LoRA** dédié à la pédagogie orale, puis monter une **stack complète sur Google Colab (LLM fine-tuné + TTS humain)** pour les tests et la **vidéo démonstrative** de l'application.

> **Distinction Démo vs Production**
> - **Google Colab** : idéal pour l'entraînement LoRA, les tests et la vidéo démonstrative en direct.
> - **Production élèves finale** : viendra ultérieurement sur un hébergement d'inférence GPU dédié (avec les mêmes poids LoRA validés).

---

## Étape 1 — Pipeline rapide des 1 000 narrations pédagogiques (sans `.hc` ni images)
> **Statut actuel** : **100 / 1 000 cours 100 % certifiés par agents IA** (`45` cours certifiés `MATH_001..045` + `55` cours réécrits & audités indépendamment à partir de vrais cours YouTube — `83` Mathématiques, `14` Physique-Chimie, `3` Français ; `154 790` mots propres, moyenne `1 547,9` mots/cours ; **200 exemples SFT** au total : `100` narrations orales + `55` plans Layer 1 + `45` scripts `.hc` certifiés) — **0 raccourci regex-only** (`strict_agent_certified_only`). Synchronisés sur Google Drive (`ILLIMMI_LoRA_Datasets`). **Cadence quotidienne cible : 50 cours/jour** (18 jours pour atteindre 1 000 / 1 000) via `raw_transcript_ingester.py` + auteurs/certificateur IA + `export_pedagogy_lora.py --val-ratio 0.05 --rebuild-progress`.

- **Base existante** : s'appuyer sur `corpus_illimmi_1000/tools/` (`raw_transcript_ingester.py`, `export_pedagogy_lora.py`, `sync_pedagogy_drive.py`, `test_pedagogy_pipeline.py`) et le catalogue `corpus_illimmi_1000/catalog/corpus_1000_full.json`.
- **Mode « Pédagogie seule » (Certification IA Stricte)** :
  - [x] Acquisition résiliente des transcriptions brutes YouTube des professeurs (`corpus_illimmi_1000/tools/raw_transcript_ingester.py` — 3 niveaux : `yt-dlp`, `youtube_transcript_api`, fallback audio `[language^=fr]` + Whisper local avec détection anti-boucle ; reprise incrémentale).
  - [x] Réécriture pédagogique complète & certification indépendante par agents IA selon `layer1_planner_system.md`, `layer2_audio_system.md` (Règles 1–8 dont épellation géométrique `A B C D`, `triangle A B C`, `segment A B`, ancrages visuels explicites, exemples concrets avant définitions, pièges `erreur_frequente`) et `course_authoring_rules.md` — zéro LaTeX/Markdown/bruit YouTube/nom de créateur.
  - [x] Double verrou qualité strict (`agent_certified: true` + `certified_by` obligatoire, rejet automatique de tout fichier `youtube_live`/non certifié + filet phonétique secondaire anti-clusters géométriques non espacés) vérifié par `corpus_illimmi_1000/tools/test_pedagogy_pipeline.py` — **16/16 tests verts**.
  - [x] Export des datasets JSONL Unsloth/TRL (`pedagogy_1000_lora.jsonl`, `pedagogy_layer1_planner_lora.jsonl`, `certified_hc_exemplars_lora.jsonl`, `illimmi_lora_combined.jsonl`, splits train/val `5 %` et `pedagogy_dataset_manifest.json` avec SHA-256 via `corpus_illimmi_1000/tools/export_pedagogy_lora.py`).
  - [x] Sauvegarde des datasets sur **Google Drive** (`corpus_illimmi_1000/tools/sync_pedagogy_drive.py` — dossier `ILLIMMI_LoRA_Datasets`, jalons 25/50/75/100 %).
  - [ ] Poursuite de la montée en charge vers **1 000 / 1 000 cours certifiés IA** à la cadence de **50 cours/jour** (`100 / 1 000` atteints).

---

## Étape 2 — Notebook Colab 1 : Fine-tuning LoRA
- Préparer un notebook `.ipynb` prêt à exécuter sur Google Colab (avec **Unsloth** pour compatibilité T4 / L4 / A100 et rapidité d'entraînement) :
  - [ ] Montage de Google Drive et chargement du dataset des 1 000 cours.
  - [ ] Fine-tuning LoRA d'un modèle open-source francophone performant (ex. **Qwen 2.5 / Qwen 3** ou **Gemma 3**).
  - [ ] Sauvegarde de l'adaptateur LoRA sur Google Drive.

---

## Étape 3 — Notebook Colab 2 : Serveur de démo (LLM LoRA + TTS humain)
- Préparer un second notebook `.ipynb` pour les tests et la vidéo démonstrative :
  - [x] Pipeline Colab 3-en-1 opérationnel (`colab/illimmi_qwen_colab_server.ipynb` + `colab/illimmi_qwen_gateway.py`) : **Qwen4-35B-A3B** (128k ctx via Ollama) + **Qwen3-TTS (`Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice`, voix verrouillée `aiden`)** + **Whisper GPU (`openai/whisper-large-v3-turbo`)**, exposé via tunnel HTTPS `cloudflared` et relié en direct à `illimmi_app`.
  - [x] **Validation voix** : `Qwen3-TTS` (`aiden`) validé en conditions réelles (**voix jugée exceptionnelle**, cohérente et naturelle sur tout le cours).
  - [ ] Chargement de l'**adaptateur LoRA fine-tuné** sur le LLM depuis Google Drive (une fois l'Étape 2 terminée) pour comparaison avant/après.

---

## Problèmes Majeurs Identifiés (Backlog Produit — Tests Live du 20/12/2026)

### 🔴 Problème #1 [IMMÉDIAT — Bloquant Qualité] : Rendu visuel au tableau médiocre avec les modèles distants
- **Constat** : Contrairement au workflow agentique local Antigravity (qui exploite toute la richesse du DSL HyperCourse et produit des cours exceptionnels), les modèles distants utilisés par `generation_orchestrator` (**Gemini** comme **Qwen4-35B-A3B** brut) génèrent des visuels très pauvres.
- **Exemple observé en test live** : Sur un cours complet sur les intégrales, le modèle n'a produit qu'**une seule scène**, n'a **tracé aucune figure / courbe**, et n'a affiché que **3 blocs de texte** du début jusqu'à la fin du cours, sans exploiter les primitives graphiques ni la chorégraphie multi-scènes du DSL.
- **Note voix vs visuel** : La voix `Qwen3-TTS` est déjà au niveau produit (**exceptionnelle**), le maillon faible immédiat est donc **exclusivement la génération visuelle (Layer 2 / tableau)**.
- **Pistes de résolution à travailler en priorité** :
  1. **Revoir la méthode de génération visuelle** dans `services/generation_orchestrator` (auditer pourquoi les modèles distants ignorent les primitives graphiques et restent bloqués sur 1 scène / 3 textes : génération one-shot trop lourde vs génération scène par scène guidée par un plan visuel explicite, contraintes de diversité de primitives et de transitions de scènes).
  2. **Intégrer le visuel dans le fine-tuning** : évaluer combien d'exemples `.hc` visuellement certifiés (au-delà des 45 actuels, potentiellement jusqu'aux 1 000 cours ou un sous-ensemble dense + refonte du pipeline) sont nécessaires pour atteindre en inférence distante la qualité de l'agent local.

### 🟡 Problème #2 [DIFFÉRÉ — Après résolution du #1] : Latence / temps total de génération trop long
- **Constat** : Générer un cours de **8 à 10 minutes** prend actuellement **20 à 30 minutes** de bout en bout (~2,5 à 3× la durée du cours).
- **Priorité** : **Non immédiat** — ne pas sacrifier la qualité pour la vitesse tant que le Problème #1 n'est pas résolu. Une fois un rendu visuel de niveau produit atteint (même lentement), attaquer la latence de front.
- **Postes identifiés à optimiser ultérieurement** :
  - **TTS (`Qwen3-TTS`)** : synthèse actuellement séquentielle par blocs de ~750 caractères (`~38–45 s/bloc`, RTF ~0.80) → activer `flash-attn`, `torch.compile`, batching/streaming progressif ou inférence multi-worker GPU.
  - **Alignement (`Whisper GPU`)** : découpage séquentiel en tranches de 90 s (`~22 s/tranche`) → parallélisation / runtime CUDA natif optimisé.
  - **Boucle de correction visuelle** : déjà contrôlable via le slider **« Effort correction » (`0..10`)** dans `illimmi_app`, à accélérer ensuite (rendu + vérification incrémentale par scène).
