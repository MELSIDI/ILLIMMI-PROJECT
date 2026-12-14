# ILLIMMI

> Plateforme open-source de génération et de rendu déterministe de cours interactifs synchronisés sur tableau blanc vectoriel.

[Wiki](https://github.com/MELSIDI/ILLIMMI-PROJECT/wiki) · [Documentation](./docs/) · [Roadmap](./roadmap.md) · [Licence MIT](./LICENSE)

---

## Présentation

ILLIMMI transforme une question d'élève (*« Explique-moi les dérivées »*) en une leçon complète combinant :

1. **Narration orale pédagogique** générée en français parlé naturel (sans LaTeX brut, phonétique adaptée au TTS).
2. **Synthèse vocale locale et alignement mot-à-mot** via Piper TTS et `whisper.cpp`.
3. **Script déclaratif Hypercourse (`.hc`)** décrivant les formules KaTeX, courbes, figures géométriques et transitions d'effacement (`erase`) dans un repère 16:9 normalisé.
4. **Vérification visuelle automatisée (*Pre-Erase*)** sur captures réelles du moteur Flutter avant diffusion à 60 FPS dans `illimmi_app`.

---

## Documentation

| Ressource | Description |
| :--- | :--- |
| [Wiki du projet](https://github.com/MELSIDI/ILLIMMI-PROJECT/wiki) | Vue synthétique et navigation guidée (Architecture, DSL, Corpus LoRA, Démarrage, Roadmap). |
| [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) | Architecture microservices, diagrammes de séquence, ports et communication inter-services. |
| [docs/HYPERCOURSE_DSL.md](./docs/HYPERCOURSE_DSL.md) | Spécification complète du langage Hypercourse (`.hc`), repère 16:9 et primitives graphiques. |
| [docs/AI_PIPELINE.md](./docs/AI_PIPELINE.md) | Pipeline IA, intégration `LlmClient` et vérification visuelle multimodale *Pre-Erase*. |
| [docs/LOCAL_AUDIO_SETUP.md](./docs/LOCAL_AUDIO_SETUP.md) | Guide complet d'installation locale de FFmpeg, Piper TTS et `whisper.cpp`. |
| [docs/DEVELOPMENT_GUIDE.md](./docs/DEVELOPMENT_GUIDE.md) | Guide de développement local, variables d'environnement et exécution des tests. |
| [roadmap.md](./roadmap.md) | Feuille de route du corpus certifié (`100 / 1 000` cours) et du fine-tuning LoRA sur Google Colab. |

---

## Installation de Whisper local (`whisper.cpp`)

Le service `services/audio_service` utilise `whisper.cpp` en local pour l'alignement acoustique mot-à-mot (hors ligne, sans coût d'API).

### Arborescence attendue

```text
services/audio_service/speaker/whispercpp/
├── Release/
│   ├── whisper-cli.exe
│   └── *.dll (whisper.dll, ggml.dll, ggml-base.dll, ggml-cpu-*.dll, SDL2.dll)
└── models/
    └── ggml-small.bin
```

### 1. Télécharger les binaires Windows (`whisper-cli.exe` + DLLs)

- **Archive prête à l'emploi (Windows x64, bundle exact utilisé en local, ~4,2 Mo)** :
  [Télécharger `whispercpp_win64_bin.zip` sur Google Drive (lecture/téléchargement seul)](https://drive.google.com/file/d/1pmrFs-YmT8CEQl1x3w7CwJkRi5egHpIw/view?usp=sharing)
  *(SHA-256 : `020cdc5ef3028fd6a02cae1e79f6b459ddbfd4edade30c8072146d5daa2a0b09`)*
- Extrayez l'archive directement dans `services/audio_service/speaker/` : le dossier `whispercpp/Release/` est alors prêt à l'emploi.
- *(Alternative Linux / macOS ou compilation manuelle : téléchargez depuis les [releases officielles ggerganov/whisper.cpp](https://github.com/ggerganov/whisper.cpp/releases).)*

### 2. Télécharger le modèle `ggml-small.bin` (~465 Mo)

Téléchargez le modèle officiel sur Hugging Face :
[https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin](https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin)

Ou en une commande PowerShell depuis la racine du dépôt :

```powershell
New-Item -ItemType Directory -Force "services\audio_service\speaker\whispercpp\models" | Out-Null
Invoke-WebRequest -Uri "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin" `
  -OutFile "services\audio_service\speaker\whispercpp\models\ggml-small.bin"
```

Pour **FFmpeg** (`winget install Gyan.FFmpeg`) et **Piper TTS** (`fr_FR-siwis-medium.onnx`), consultez [docs/LOCAL_AUDIO_SETUP.md](./docs/LOCAL_AUDIO_SETUP.md).

---

## Démarrage rapide

### Lancement automatisé (Windows)

```powershell
.\start.ps1
```

*(ou double-cliquez sur `start.bat`)*

Le script vérifie l'environnement, installe les dépendances Dart si nécessaire, démarre `audio_service` (`:8082`) et `user_service` (`:8081`) en natif, puis lance `generation_orchestrator` (`:8080`), `plot_service` (`:5000`) et `board_render_service` (`:5001`) via Docker Compose.

### Lancement manuel

1. **Variables d'environnement** (copiez `.env.example` en `.env`) :

```powershell
$env:GEMINI_API_KEY="votre_cle_gemini"
$env:AUTH_JWT_SECRET="change_moi_en_production"
```

2. **Services natifs** (`audio_service` et `user_service`) :

```powershell
# Terminal 1 — audio_service (:8082)
cd services/audio_service ; dart pub get ; dart run bin/server.dart

# Terminal 2 — user_service (:8081)
cd services/user_service ; dart pub get ; dart run bin/server.dart
```

3. **Stack Docker** (`generation_orchestrator`, `plot_service`, `board_render_service`) :

```powershell
docker compose up --build
```

4. **Client Flutter (`illimmi_app`)** :

```powershell
cd illimmi_app
flutter pub get
flutter run -d windows
```

---

## Vérification et tests

### Healthchecks des services

```bash
curl http://localhost:8080/health   # generation_orchestrator
curl http://localhost:8081/health   # user_service
curl http://localhost:8082/health   # audio_service
curl http://localhost:5000/health   # plot_service
curl http://localhost:5001/health   # board_render_service
```

### Suites de tests

```powershell
# Pipeline corpus pédagogique & export LoRA (Python)
python -m unittest corpus_illimmi_1000/tools/test_pedagogy_pipeline.py -v

# Tests audio local (Piper + whisper.cpp)
cd services/audio_service ; dart test

# Tests de l'orchestrateur
cd services/generation_orchestrator ; dart test

# Tests du client Flutter
cd illimmi_app ; flutter test
```

---

## Licence

Distribué sous licence **MIT**. Voir [LICENSE](./LICENSE) pour plus d'informations.
