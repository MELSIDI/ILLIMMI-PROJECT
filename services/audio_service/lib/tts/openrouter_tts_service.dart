import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:path/path.dart' as p;

import 'tts_engine.dart';

/// Service de synthèse vocale utilisant une API Text-to-Speech compatible OpenAI/OpenRouter.
/// Par défaut : `POST https://openrouter.ai/api/v1/audio/speech`
/// Ou serveur Colab 100 % Qwen (`Qwen3-TTS`) via `TTS_BASE_URL=https://<tunnel>.trycloudflare.com`.
class OpenRouterTtsService implements TtsEngine {
  static const String _defaultOpenRouterModel = 'deepgram/aura-2';
  static const String _defaultOpenRouterVoice = 'aura-2-agathe-fr';
  static const String _defaultColabModel = 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice';
  static const String _defaultColabVoice = 'Ryan';
  static const String _defaultEndpoint = 'https://openrouter.ai/api/v1/audio/speech';

  @override
  final String outputDir;

  final String? _baseUrlOverride;
  final String? _apiKeyOverride;
  final String? _modelOverride;
  final String? _voiceOverride;
  final String? _instructOverride;
  final String? _formatOverride;

  static String resolveSpeechEndpoint(String? rawBaseUrl) {
    final trimmed = (rawBaseUrl ?? '').trim();
    if (trimmed.isEmpty) return _defaultEndpoint;
    final clean = trimmed.endsWith('/')
        ? trimmed.substring(0, trimmed.length - 1)
        : trimmed;
    if (clean.endsWith('/audio/speech')) return clean;
    if (clean.endsWith('/v1')) return '$clean/audio/speech';
    return '$clean/v1/audio/speech';
  }

  String? get _configuredBaseUrl =>
      _baseUrlOverride ?? Platform.environment['TTS_BASE_URL'];

  bool get isCustomEndpoint => (_configuredBaseUrl ?? '').trim().isNotEmpty;

  String get endpoint => resolveSpeechEndpoint(_configuredBaseUrl);

  String get model =>
      _modelOverride ??
      Platform.environment['TTS_MODEL'] ??
      Platform.environment['OPENROUTER_TTS_MODEL'] ??
      (isCustomEndpoint ? _defaultColabModel : _defaultOpenRouterModel);

  String get voice =>
      _voiceOverride ??
      Platform.environment['TTS_VOICE'] ??
      Platform.environment['OPENROUTER_TTS_VOICE'] ??
      (isCustomEndpoint ? _defaultColabVoice : _defaultOpenRouterVoice);

  String? get instruct {
    final val = (_instructOverride ?? Platform.environment['TTS_INSTRUCT'] ?? '').trim();
    return val.isEmpty ? null : val;
  }

  String get responseFormat =>
      (_formatOverride ??
              Platform.environment['TTS_RESPONSE_FORMAT'] ??
              (isCustomEndpoint ? 'wav' : 'mp3'))
          .toLowerCase();

  String? get apiKey =>
      _apiKeyOverride ??
      Platform.environment['TTS_API_KEY'] ??
      Platform.environment['OPENROUTER_API_KEY'];

  OpenRouterTtsService({
    String? outputDir,
    String? baseUrl,
    String? apiKey,
    String? model,
    String? voice,
    String? instruct,
    String? responseFormat,
  })  : _baseUrlOverride = baseUrl,
        _apiKeyOverride = apiKey,
        _modelOverride = model,
        _voiceOverride = voice,
        _instructOverride = instruct,
        _formatOverride = responseFormat,
        outputDir = outputDir ??
            Platform.environment['AUDIO_OUTPUT_DIR'] ??
            p.join(Directory.current.path, 'speaker', 'audios') {
    Directory(this.outputDir).createSync(recursive: true);
  }

  /// Découpe un long texte en blocs de phrases <= [maxChars] caractères
  /// pour éviter le timeout HTTP 100s de Cloudflare Quick Tunnel sur les longs cours
  /// et garantir que 100 % de la voix provient bien du TTS distant (Qwen3-TTS).
  static List<String> splitTextIntoChunks(String text, {int maxChars = 750}) {
    final cleaned = text.replaceAll(RegExp(r'\s+'), ' ').trim();
    if (cleaned.isEmpty) return const [];
    if (cleaned.length <= maxChars) return [cleaned];

    final sentences = cleaned.split(RegExp(r'(?<=[.!?])\s+'));
    final chunks = <String>[];
    final buf = StringBuffer();

    for (final rawSent in sentences) {
      final sent = rawSent.trim();
      if (sent.isEmpty) continue;
      if (buf.isEmpty) {
        buf.write(sent);
      } else if (buf.length + 1 + sent.length <= maxChars) {
        buf.write(' ');
        buf.write(sent);
      } else {
        chunks.add(buf.toString());
        buf.clear();
        buf.write(sent);
      }
    }
    if (buf.isNotEmpty) {
      chunks.add(buf.toString());
    }
    return chunks;
  }

  Future<List<int>> _synthesizeSingleChunk(
    String chunkText,
    Map<String, String> headers,
  ) async {
    final payload = <String, dynamic>{
      'model': model,
      'input': chunkText,
      'voice': voice,
      'response_format': responseFormat,
    };
    if (instruct != null) {
      payload['instruct'] = instruct;
    }

    final response = await http.post(
      Uri.parse(endpoint),
      headers: headers,
      body: jsonEncode(payload),
    );

    if (response.statusCode != 200) {
      throw Exception(
        'Erreur TTS distant ($endpoint -> ${response.statusCode}): ${response.body}',
      );
    }
    return response.bodyBytes;
  }

  @override
  Future<TtsResults?> tts({
    required String text,
    required String dirName,
    required String fileName,
    String? preferredProvider,
  }) async {
    final key = apiKey;
    if (!isCustomEndpoint && (key == null || key.isEmpty)) {
      throw Exception('OPENROUTER_API_KEY non configurée pour OpenRouter TTS.');
    }

    final fullDirectoryPath = p.join(outputDir, dirName);
    final wavPath = p.join(fullDirectoryPath, '$fileName.wav');
    final wavFile = File(wavPath);

    if (await wavFile.exists()) {
      return TtsResults(
        file: wavFile,
        duration: await readWavDurationSeconds(wavFile),
      );
    }

    await Directory(fullDirectoryPath).create(recursive: true);

    final headers = <String, String>{
      'Content-Type': 'application/json',
      'HTTP-Referer': 'https://illimmi.app',
      'X-Title': 'ILLIMMI',
    };
    if (key != null && key.isNotEmpty) {
      headers['Authorization'] = 'Bearer $key';
    }

    final chunks = isCustomEndpoint
        ? splitTextIntoChunks(text, maxChars: 750)
        : [text];
    final ext = responseFormat == 'wav' ? 'wav' : 'mp3';
    final tempFiles = <File>[];
    File? concatListFile;

    try {
      for (var i = 0; i < chunks.length; i++) {
        if (chunks.length > 1) {
          print(
            '[TTS Distant] Synthèse bloc ${i + 1}/${chunks.length} '
            '(${chunks[i].length} cars) via $model...',
          );
        }
        final bytes = await _synthesizeSingleChunk(chunks[i], headers);
        final chunkFile = File(
          p.join(fullDirectoryPath, '$fileName.chunk_$i.$ext'),
        );
        await chunkFile.writeAsBytes(bytes);
        tempFiles.add(chunkFile);
      }

      final ProcessResult ffmpegResult;
      if (tempFiles.length == 1) {
        ffmpegResult = await Process.run('ffmpeg', [
          '-y',
          '-i',
          tempFiles.first.path,
          '-ar',
          '16000',
          '-ac',
          '1',
          '-c:a',
          'pcm_s16le',
          wavPath,
        ]);
      } else {
        concatListFile = File(
          p.join(fullDirectoryPath, '$fileName.concat.txt'),
        );
        final listContent = tempFiles
            .map((f) => "file '${f.path.replaceAll('\\', '/').replaceAll("'", "'\\''")}'")
            .join('\n');
        await concatListFile.writeAsString(listContent);

        ffmpegResult = await Process.run('ffmpeg', [
          '-y',
          '-f',
          'concat',
          '-safe',
          '0',
          '-i',
          concatListFile.path,
          '-ar',
          '16000',
          '-ac',
          '1',
          '-c:a',
          'pcm_s16le',
          wavPath,
        ]);
      }

      if (ffmpegResult.exitCode != 0) {
        throw Exception('Erreur ffmpeg lors de la conversion audio: ${ffmpegResult.stderr}');
      }
    } finally {
      for (final f in tempFiles) {
        if (await f.exists()) {
          try {
            await f.delete();
          } catch (_) {}
        }
      }
      if (concatListFile != null && await concatListFile.exists()) {
        try {
          await concatListFile.delete();
        } catch (_) {}
      }
    }

    final finalWav = File(wavPath);
    if (!await finalWav.exists()) {
      throw Exception('Fichier audio WAV non généré : $wavPath');
    }

    final duration = await readWavDurationSeconds(finalWav);
    return TtsResults(file: finalWav, duration: duration);
  }
}
