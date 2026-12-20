import 'dart:async';
import 'dart:io';

import '../http/audio_service_client.dart';
import '../http/board_render_service_client.dart';
import '../http/user_service_client.dart';
import '../parsers/hypercourse_parser.dart';
import '../pipeline/claude_client.dart';
import '../pipeline/course_assembler.dart';
import '../pipeline/gcp_vertex_gemini_client.dart';
import '../pipeline/gemini_client.dart';
import '../pipeline/layer1_audio.dart';
import '../pipeline/layer2_visual_verifier.dart';
import '../pipeline/layer2_visuals.dart';
import '../pipeline/llm_client.dart';
import '../pipeline/models.dart';
import '../pipeline/openai_client.dart';
import '../pipeline/openrouter_client.dart';
import '../models/course.dart';
import 'generation_job.dart';

/// Registre en mémoire des jobs de génération + boucle d'orchestration
/// pure 2-Couches : Layer 1 (Audio / Voix) → Layer 2 (Visuals / Tableau) → validation.
class JobStore {
  final Map<String, GenerationJob> _jobs = {};
  int _nextId = 1;

  final Layer1AudioGenerator _layer1;
  final Layer2VisualGenerator _layer2;
  final Layer2VisualVerifier _visualVerifier;
  final UserServiceClient _userServiceClient;

  static LlmClient _resolveDefaultClient() {
    final provider = Platform.environment['LLM_PROVIDER']?.toLowerCase();

    if (provider == 'openai' || provider == 'colab' || provider == 'qwen') {
      return OpenAiClient();
    }

    if (provider == 'openrouter') {
      return OpenRouterClient();
    }

    final hasGcp = (Platform.environment.containsKey('GCP_PROJECT_ID') ||
            Platform.environment.containsKey('BIGQUERY_PROJECT_ID')) &&
        provider != 'gemini';
    return hasGcp ? GcpVertexGeminiClient() : GeminiClient();
  }

  JobStore({
    LlmClient? llmClient,
    ClaudeClient? claudeClient,
    AudioServiceClient? audioServiceClient,
    UserServiceClient? userServiceClient,
    BoardRenderServiceClient? boardRenderServiceClient,
  })  : _layer1 = Layer1AudioGenerator(
          client: llmClient ?? claudeClient ?? _resolveDefaultClient(),
          audioClient: audioServiceClient,
        ),
        _layer2 = Layer2VisualGenerator(
          client: llmClient ?? claudeClient ?? _resolveDefaultClient(),
        ),
        _visualVerifier = Layer2VisualVerifier(
          client: llmClient ?? claudeClient ?? _resolveDefaultClient(),
          renderClient: boardRenderServiceClient,
        ),
        _userServiceClient = userServiceClient ?? UserServiceClient();

  GenerationJob? get(String jobId) => _jobs[jobId];

  /// [userId]/[authToken] sont renseignés uniquement si `courses_routes.dart`
  /// a pu vérifier un token Bearer valide — sinon le job tourne en mode
  /// invité exactement comme avant (pas de persistance d'historique).
  ///
  /// [visualEffort] contrôle le nombre maximal de passes de correction visuelle
  /// (`0` = aucune vérification visuelle, mode rapide ; `1..10` = nombre de passes).
  /// Même si des défauts visuels subsistent après les passes demandées, le cours
  /// n'est jamais rejeté : la meilleure version compilée est livrée à l'utilisateur.
  String startJob(
    String prompt, {
    String? level,
    String? language,
    int? visualEffort,
    String? userId,
    String? authToken,
  }) {
    final defaultEffort =
        int.tryParse(Platform.environment['DEFAULT_VISUAL_EFFORT'] ?? '') ?? 1;
    final effectiveEffort = (visualEffort ?? defaultEffort).clamp(0, 10);

    final job = GenerationJob(
      id: 'job_${_nextId++}',
      message: 'Génération de la narration et de l\'audio...',
      userId: userId,
      authToken: authToken,
    );
    _jobs[job.id] = job;
    // Fire-and-forget : le job avance en tâche de fond, le statut est
    // consultable via GET /courses/<jobId>/status.
    _run(
      job,
      prompt,
      level: level,
      language: language,
      visualEffort: effectiveEffort,
    );
    return job.id;
  }

  Future<({Course course, String script, String visualsText, int idGap})>
      _parseWithSyntaxCorrection({
    required GenerationJob job,
    required int courseId,
    required String prompt,
    required String? level,
    required TranscriptResult transcript,
    required String visualsText,
    required int idGap,
  }) async {
    var currentVisuals = visualsText;
    var currentIdGap = idGap;
    var script = assembleCourseScript(
      courseId: courseId,
      idGap: currentIdGap,
      subject: prompt,
      transcript: transcript,
      visualsText: currentVisuals,
    );

    const maxSyntaxRetries = 3;
    for (var syntaxAttempt = 1; syntaxAttempt <= maxSyntaxRetries; syntaxAttempt++) {
      try {
        final course = await HypercourseParser(script).parse();
        return (
          course: course,
          script: script,
          visualsText: currentVisuals,
          idGap: currentIdGap,
        );
      } catch (syntaxError) {
        print('[SYNTAX CORRECTION] Tentative $syntaxAttempt/$maxSyntaxRetries : $syntaxError');
        if (syntaxAttempt == maxSyntaxRetries) {
          rethrow;
        }
        job.status = 'correcting_syntax';
        job.message =
            'Correction de la syntaxe DSL (tentative $syntaxAttempt/$maxSyntaxRetries)...';

        final correctedResult = await _layer2.correctSyntax(
          brokenScript: script,
          syntaxError: syntaxError.toString(),
          transcript: transcript,
          subject: prompt,
          level: level,
        );

        currentVisuals = correctedResult.visualsText;
        currentIdGap = correctedResult.idGap;
        script = assembleCourseScript(
          courseId: courseId,
          idGap: currentIdGap,
          subject: prompt,
          transcript: transcript,
          visualsText: currentVisuals,
        );
      }
    }
    throw StateError('Boucle de correction syntaxique interrompue de manière inattendue.');
  }

  Future<void> _run(
    GenerationJob job,
    String prompt, {
    String? level,
    String? language,
    required int visualEffort,
  }) async {
    try {
      job.status = 'narrating';
      job.message = 'Génération de la narration et de l\'audio...';
      final transcript = await _layer1.generate(
        prompt,
        level: level,
        language: language ?? 'français',
      );

      final courseId = _calculateCourseId(job.userId, job.id);

      // 1. Génération initiale des appuis visuels (Layer 2) + validation syntaxique
      job.status = 'generating_visuals';
      job.message = 'Génération des appuis visuels...';
      final initialLayer2 = await _layer2.generate(
        transcript,
        subject: prompt,
        level: level,
      );

      var best = await _parseWithSyntaxCorrection(
        job: job,
        courseId: courseId,
        prompt: prompt,
        level: level,
        transcript: transcript,
        visualsText: initialLayer2.visualsText,
        idGap: initialLayer2.idGap,
      );

      // 2. Boucle de correction visuelle pilotée par visualEffort (0 = désactivée)
      // On ne rejette JAMAIS un cours compilable après épuisement des passes :
      // on livre toujours la meilleure version valide.
      for (var pass = 1; pass <= visualEffort; pass++) {
        job.status = 'checking_visuals';
        job.message =
            'Vérification visuelle du tableau (passe $pass/$visualEffort)...';
        final verification = await _visualVerifier.verify(
          course: best.course,
          script: best.script,
        );

        if (verification.ok) {
          print('[VISUAL] Validation réussie à la passe $pass/$visualEffort.');
          break;
        }

        print(
          '[VISUAL] Passe $pass/$visualEffort : ${verification.issueDescription ?? "ajustement demandé"}',
        );

        final hasDirectFix = verification.correctedVisualsText != null &&
            verification.correctedVisualsText!.trim().isNotEmpty;

        String candidateVisuals;
        int candidateIdGap;

        if (hasDirectFix) {
          candidateVisuals = verification.correctedVisualsText!;
          candidateIdGap = verification.idGap ?? best.idGap;
        } else if (pass < visualEffort) {
          job.status = 'correcting_visuals';
          job.message =
              'Correction des appuis visuels (passe $pass/$visualEffort)...';
          final regenerated = await _layer2.generate(
            transcript,
            subject: prompt,
            level: level,
            previousAttempt: best.script,
            previousError:
                verification.issueDescription ?? 'Anomalie visuelle détectée',
          );
          candidateVisuals = regenerated.visualsText;
          candidateIdGap = regenerated.idGap;
        } else {
          // Dernière passe sans correction directe proposée : on garde le meilleur cours valide
          print(
            '[VISUAL] Limite de $visualEffort passe(s) atteinte — livraison de la meilleure version valide.',
          );
          break;
        }

        try {
          best = await _parseWithSyntaxCorrection(
            job: job,
            courseId: courseId,
            prompt: prompt,
            level: level,
            transcript: transcript,
            visualsText: candidateVisuals,
            idGap: candidateIdGap,
          );
        } catch (parseErr) {
          print(
            '[VISUAL] Correction passe $pass invalide au parsing ($parseErr) — conservation de la version valide précédente.',
          );
        }
      }

      job.status = 'done';
      job.message = 'Terminé';
      job.script = best.script;
      job.audioUrl = transcript.audioFile;
      job.duration = transcript.duration;

      // Sauvegarde automatique et inconditionnelle en base de données (SQLite / SQL Server)
      unawaited(_persistHistory(job, prompt, transcript.subject));
    } catch (e) {
      job.status = 'error';
      job.message = e.toString();
      job.error = e.toString();
    }
  }

  /// Persistance de l'historique auprès de `user-service` (sauvegarde SQLite + SQL Server).
  /// Fonctionne pour les utilisateurs connectés ainsi que pour le mode invité.
  Future<void> _persistHistory(GenerationJob job, String prompt, String subject) async {
    try {
      await _userServiceClient
          .postHistory(
            token: job.authToken,
            userId: job.userId ?? 'guest',
            prompt: prompt,
            subject: subject,
            script: job.script!,
            audioUrl: job.audioUrl!,
            duration: job.duration!,
          )
          .timeout(const Duration(seconds: 10));
      print('Cours ${job.id} sauvegardé avec succès dans la base de données (user: ${job.userId ?? "guest"})');
    } catch (e) {
      print('user-service persistance warning pour ${job.id}: $e');
    }
  }

  /// Calcule l'ID du cours à partir du userId et du jobId.
  int _calculateCourseId(String? userId, String jobId) {
    if (userId != null && userId.isNotEmpty) {
      return (userId.hashCode.abs() % 900000) + 100000;
    }
    return (jobId.hashCode.abs() % 900000) + 100000;
  }
}

