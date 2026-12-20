import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../models.dart';
import 'word_aligner.dart';

/// Alignement mot-par-mot à distance, compatible OpenAI Whisper API
/// (`POST /v1/audio/transcriptions`, `timestamp_granularities=word`).
///
/// Supporte :
/// - OpenAI officiel par défaut (`OPENAI_API_KEY`)
/// - Serveur Colab GPU (`faster-whisper large-v3-turbo`) via `WHISPER_BASE_URL`
///   (ou `TTS_BASE_URL` / `OPENAI_BASE_URL` quand `ALIGNER_BACKEND=colab`).
class RemoteWhisperAligner implements WordAligner {
  static const String _defaultEndpoint =
      'https://api.openai.com/v1/audio/transcriptions';

  final String? _baseUrlOverride;
  final String? _apiKeyOverride;
  final String? _modelOverride;

  RemoteWhisperAligner({
    String? baseUrl,
    String? apiKey,
    String? model,
  })  : _baseUrlOverride = baseUrl,
        _apiKeyOverride = apiKey,
        _modelOverride = model;

  static String resolveTranscriptionsEndpoint(String? rawBaseUrl) {
    final trimmed = (rawBaseUrl ?? '').trim();
    if (trimmed.isEmpty) return _defaultEndpoint;
    final clean = trimmed.endsWith('/')
        ? trimmed.substring(0, trimmed.length - 1)
        : trimmed;
    if (clean.endsWith('/audio/transcriptions')) return clean;
    if (clean.endsWith('/v1')) return '$clean/audio/transcriptions';
    return '$clean/v1/audio/transcriptions';
  }

  String? get _configuredBaseUrl =>
      _baseUrlOverride ??
      Platform.environment['WHISPER_BASE_URL'] ??
      (Platform.environment['ALIGNER_BACKEND']?.toLowerCase() == 'colab'
          ? (Platform.environment['TTS_BASE_URL'] ??
              Platform.environment['OPENAI_BASE_URL'])
          : null);

  bool get isCustomEndpoint => (_configuredBaseUrl ?? '').trim().isNotEmpty;

  String get endpoint => resolveTranscriptionsEndpoint(_configuredBaseUrl);

  String get model =>
      _modelOverride ??
      Platform.environment['WHISPER_MODEL'] ??
      (isCustomEndpoint ? 'large-v3-turbo' : 'whisper-1');

  String? get _apiKey =>
      _apiKeyOverride ??
      Platform.environment['WHISPER_API_KEY'] ??
      Platform.environment['OPENAI_API_KEY'];

  Future<double> _probeDurationSeconds(String audioPath) async {
    final res = await Process.run('ffprobe', [
      '-v',
      'error',
      '-show_entries',
      'format=duration',
      '-of',
      'default=noprint_wrappers=1:nokey=1',
      audioPath,
    ]);
    if (res.exitCode == 0) {
      final parsed = double.tryParse((res.stdout as String).trim());
      if (parsed != null && parsed > 0) return parsed;
    }
    return 0.0;
  }

  Future<List<WordTimestamp>> _alignSingleFile(
    String filePath, {
    required String? key,
    double timeOffset = 0.0,
  }) async {
    final request = http.MultipartRequest('POST', Uri.parse(endpoint))
      ..fields['model'] = model
      ..fields['language'] = Platform.environment['WHISPER_LANGUAGE'] ?? 'fr'
      ..fields['response_format'] = 'verbose_json'
      ..fields['timestamp_granularities[]'] = 'word'
      ..files.add(await http.MultipartFile.fromPath('file', filePath));

    if (key != null && key.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $key';
    }

    final streamedResponse = await request.send();
    final response = await http.Response.fromStream(streamedResponse);

    if (response.statusCode != 200) {
      throw Exception(
        'Erreur API Whisper ($endpoint -> ${response.statusCode}): ${response.body}',
      );
    }

    final body = jsonDecode(response.body) as Map<String, dynamic>;
    final words = body['words'] as List? ?? [];

    return words
        .map(
          (w) => WordTimestamp(
            word: w['word'] as String,
            start: (w['start'] as num).toDouble() + timeOffset,
            end: (w['end'] as num).toDouble() + timeOffset,
          ),
        )
        .toList();
  }

  @override
  Future<List<WordTimestamp>> align({
    required String wavPath,
    String? narrationText,
    String? narrationPath,
  }) async {
    final key = _apiKey;
    if (!isCustomEndpoint && (key == null || key.isEmpty)) {
      throw Exception(
        'OPENAI_API_KEY n\'est pas définie. '
        'Exporte-la dans ton environnement (ou configure WHISPER_BASE_URL pour Colab GPU).',
      );
    }

    const chunkSeconds = 90;
    final duration = await _probeDurationSeconds(wavPath);
    final tempFiles = <File>[];

    try {
      // Pour les audios > 90s sur endpoint custom (tunnel Cloudflare 100s),
      // on découpe en tranches MP3 32 kbps de 90s (~360 Ko chacune) et on décale les timestamps.
      if (isCustomEndpoint && duration > chunkSeconds + 5) {
        final totalChunks = (duration / chunkSeconds).ceil();
        final allWords = <WordTimestamp>[];
        print(
          '[ALIGNER] Découpage Whisper GPU : ${duration.toStringAsFixed(1)}s '
          'en $totalChunks tranches de ${chunkSeconds}s via $endpoint ($model)...',
        );

        for (var i = 0; i < totalChunks; i++) {
          final offset = i * chunkSeconds;
          final chunkPath = '$wavPath.whisper_chunk_$i.mp3';
          final ff = await Process.run('ffmpeg', [
            '-y',
            '-ss',
            '$offset',
            '-t',
            '$chunkSeconds',
            '-i',
            wavPath,
            '-ar',
            '16000',
            '-ac',
            '1',
            '-c:a',
            'libmp3lame',
            '-b:a',
            '32k',
            chunkPath,
          ]);
          if (ff.exitCode != 0 || !await File(chunkPath).exists()) {
            throw Exception('Erreur ffmpeg découpage tranche $i: ${ff.stderr}');
          }
          final chunkFile = File(chunkPath);
          tempFiles.add(chunkFile);

          print(
            '[ALIGNER] Tranche ${i + 1}/$totalChunks '
            '(t=${offset}s, ${chunkFile.lengthSync() ~/ 1024} Ko)...',
          );
          final chunkWords = await _alignSingleFile(
            chunkPath,
            key: key,
            timeOffset: offset.toDouble(),
          );
          allWords.addAll(chunkWords);
        }

        print('[ALIGNER] ✅ ${allWords.length} mots alignés sur $totalChunks tranches GPU.');
        return allWords;
      }

      // Cas court (<= 95s) : compression MP3 si > 1 Mo puis appel direct
      var uploadPath = wavPath;
      final wavFile = File(wavPath);
      if (await wavFile.exists() && await wavFile.length() > 1024 * 1024) {
        final mp3Path = '$wavPath.upload.mp3';
        final ff = await Process.run('ffmpeg', [
          '-y',
          '-i',
          wavPath,
          '-ar',
          '16000',
          '-ac',
          '1',
          '-c:a',
          'libmp3lame',
          '-b:a',
          '32k',
          mp3Path,
        ]);
        if (ff.exitCode == 0 && await File(mp3Path).exists()) {
          tempFiles.add(File(mp3Path));
          uploadPath = mp3Path;
        }
      }

      print(
        '[ALIGNER] Alignement mot-à-mot GPU distant via $endpoint '
        '($model, fichier: ${File(uploadPath).lengthSync() ~/ 1024} Ko)...',
      );
      final words = await _alignSingleFile(uploadPath, key: key);
      print('[ALIGNER] ✅ ${words.length} mots alignés via $endpoint.');
      return words;
    } finally {
      for (final f in tempFiles) {
        if (await f.exists()) {
          try {
            await f.delete();
          } catch (_) {}
        }
      }
    }
  }
}
