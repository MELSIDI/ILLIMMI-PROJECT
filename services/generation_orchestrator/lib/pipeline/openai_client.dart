import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import 'llm_client.dart';

/// Client HTTP brut pour l'API Chat Completions compatible OpenAI
/// (OpenAI officiel, serveur Colab Qwen4-35B-A3B, vLLM, Ollama) — implémente [LlmClient].
class OpenAiClient implements LlmClient {
  static const String _defaultOpenAiModel = 'gpt-4o';
  static const String _defaultCustomModel = 'qwen4:35b-a3b-q4_K_M';
  static const String _defaultEndpoint =
      'https://api.openai.com/v1/chat/completions';

  final String? _baseUrlOverride;
  final String? _apiKeyOverride;
  final String? _modelOverride;
  final String? _reasoningEffortOverride;

  OpenAiClient({
    String? baseUrl,
    String? apiKey,
    String? model,
    String? reasoningEffort,
  })  : _baseUrlOverride = baseUrl,
        _apiKeyOverride = apiKey,
        _modelOverride = model,
        _reasoningEffortOverride = reasoningEffort;

  static String resolveChatCompletionsEndpoint(String? rawBaseUrl) {
    final trimmed = (rawBaseUrl ?? '').trim();
    if (trimmed.isEmpty) return _defaultEndpoint;
    final clean = trimmed.endsWith('/')
        ? trimmed.substring(0, trimmed.length - 1)
        : trimmed;
    if (clean.endsWith('/chat/completions')) return clean;
    if (clean.endsWith('/v1')) return '$clean/chat/completions';
    return '$clean/v1/chat/completions';
  }

  String? get _configuredBaseUrl =>
      _baseUrlOverride ?? Platform.environment['OPENAI_BASE_URL'];

  bool get isCustomEndpoint => (_configuredBaseUrl ?? '').trim().isNotEmpty;

  String get endpoint => resolveChatCompletionsEndpoint(_configuredBaseUrl);

  String get model =>
      _modelOverride ??
      Platform.environment['OPENAI_MODEL'] ??
      (isCustomEndpoint ? _defaultCustomModel : _defaultOpenAiModel);

  String? get reasoningEffort {
    final val = (_reasoningEffortOverride ??
            Platform.environment['OPENAI_REASONING_EFFORT'] ??
            '')
        .trim();
    return val.isEmpty ? null : val;
  }

  String? get jsonReasoningEffort {
    final val = (Platform.environment['OPENAI_JSON_REASONING_EFFORT'] ?? '').trim();
    if (val.isNotEmpty) return val;
    return reasoningEffort;
  }

  String get _apiKey {
    final key = _apiKeyOverride ?? Platform.environment['OPENAI_API_KEY'];
    if (key != null && key.isNotEmpty) return key;
    if (isCustomEndpoint) return 'EMPTY';
    throw Exception(
      'OPENAI_API_KEY n\'est pas définie. '
      'Exporte-la dans ton environnement avant de lancer le service : '
      'export OPENAI_API_KEY="sk-..."',
    );
  }

  Map<String, String> get _headers => {
    'Content-Type': 'application/json',
    'Authorization': 'Bearer $_apiKey',
  };

  Map<String, dynamic> _buildPayload(Map<String, dynamic> base, {bool isJson = false}) {
    final effort = isJson ? jsonReasoningEffort : reasoningEffort;
    if (effort != null) {
      base['reasoning_effort'] = effort;
    }
    return base;
  }

  /// Parse un flux SSE OpenAI (`data: {...}`) et concatène uniquement `delta.content`.
  static Future<String> collectSseContent(Stream<String> lines) async {
    final buffer = StringBuffer();
    await for (final rawLine in lines) {
      final line = rawLine.trim();
      if (!line.startsWith('data:')) continue;
      final data = line.substring(5).trim();
      if (data.isEmpty || data == '[DONE]') continue;
      final chunk = jsonDecode(data) as Map<String, dynamic>;
      final choices = chunk['choices'] as List?;
      if (choices == null || choices.isEmpty) continue;
      final delta = (choices.first as Map<String, dynamic>)['delta'] as Map<String, dynamic>?;
      final piece = delta?['content'] as String?;
      if (piece != null) {
        buffer.write(piece);
      }
    }
    return buffer.toString();
  }

  /// Exécute un appel Chat Completions. Sur endpoint custom (Colab / tunnel Cloudflare),
  /// active le streaming SSE (`stream: true`) pour éliminer les timeouts Cloudflare 524 (100s).
  Future<String> _sendChatCompletion(Map<String, dynamic> payload) async {
    if (!isCustomEndpoint) {
      final response = await http.post(
        Uri.parse(endpoint),
        headers: _headers,
        body: jsonEncode(payload),
      );
      final body = _decodeOrThrow(response);
      return _extractText(body);
    }

    final streamPayload = Map<String, dynamic>.from(payload)..['stream'] = true;
    final client = http.Client();
    try {
      final req = http.Request('POST', Uri.parse(endpoint))
        ..headers.addAll(_headers)
        ..body = jsonEncode(streamPayload);
      final streamed = await client.send(req);
      if (streamed.statusCode != 200) {
        final errBody = await streamed.stream.bytesToString();
        throw Exception(
          'Erreur API OpenAI (${streamed.statusCode}): $errBody',
        );
      }
      final lines = streamed.stream
          .transform(utf8.decoder)
          .transform(const LineSplitter());
      final text = await collectSseContent(lines);
      if (text.trim().isEmpty) {
        throw Exception('Réponse SSE vide reçue de $endpoint');
      }
      return text;
    } finally {
      client.close();
    }
  }

  /// Complétion texte simple (pas de sortie JSON contrainte).
  @override
  Future<String> complete({
    required String system,
    required String userMessage,
    int maxTokens = 4096,
  }) async {
    return _sendChatCompletion(_buildPayload({
      'model': model,
      'max_tokens': maxTokens,
      'messages': [
        {'role': 'system', 'content': system},
        {'role': 'user', 'content': userMessage},
      ],
    }));
  }

  /// Complétion contrainte par un schéma JSON (`response_format.json_schema`,
  /// mode strict) — garantit une sortie JSON valide et conforme au schéma.
  @override
  Future<Map<String, dynamic>> completeJson({
    required String system,
    required String userMessage,
    required Map<String, dynamic> schema,
    int maxTokens = 8192,
  }) async {
    final text = await _sendChatCompletion(_buildPayload({
      'model': model,
      'max_tokens': maxTokens,
      'messages': [
        {'role': 'system', 'content': system},
        {'role': 'user', 'content': userMessage},
      ],
      'response_format': {
        'type': 'json_schema',
        'json_schema': {'name': 'response', 'schema': schema, 'strict': true},
      },
    }, isJson: true));
    return _parseJson(text);
  }

  /// Complétion multimodale (texte + images) contrainte par un schéma JSON —
  /// chaque [ImageBlock] devient un bloc `image_url` (data URI base64),
  /// chaque [TextBlock] un bloc `text`, dans l'ordre reçu.
  @override
  Future<Map<String, dynamic>> completeMultimodalJson({
    required String system,
    required List<ContentBlock> content,
    required Map<String, dynamic> schema,
    int maxTokens = 8192,
  }) async {
    final text = await _sendChatCompletion(_buildPayload({
      'model': model,
      'max_tokens': maxTokens,
      'messages': [
        {'role': 'system', 'content': system},
        {'role': 'user', 'content': content.map(_partFor).toList()},
      ],
      'response_format': {
        'type': 'json_schema',
        'json_schema': {'name': 'response', 'schema': schema, 'strict': true},
      },
    }, isJson: true));
    return _parseJson(text);
  }

  Map<String, dynamic> _parseJson(String rawText) {
    var cleaned = rawText.trim();
    if (cleaned.startsWith('```json')) {
      cleaned = cleaned.substring(7);
    } else if (cleaned.startsWith('```')) {
      cleaned = cleaned.substring(3);
    }
    if (cleaned.endsWith('```')) {
      cleaned = cleaned.substring(0, cleaned.length - 3);
    }
    cleaned = cleaned.trim();
    try {
      return jsonDecode(cleaned) as Map<String, dynamic>;
    } catch (e) {
      throw FormatException(
        'JSON invalide renvoyé par OpenAI ($e). Texte reçu: $cleaned',
      );
    }
  }

  Map<String, dynamic> _partFor(ContentBlock block) => switch (block) {
    TextBlock() => {'type': 'text', 'text': block.text},
    ImageBlock() => {
      'type': 'image_url',
      'image_url': {'url': 'data:${block.mediaType};base64,${base64Encode(block.bytes)}'},
    },
  };

  Map<String, dynamic> _decodeOrThrow(http.Response response) {
    if (response.statusCode != 200) {
      throw Exception(
        'Erreur API OpenAI (${response.statusCode}): ${response.body}',
      );
    }
    return jsonDecode(response.body) as Map<String, dynamic>;
  }

  String _extractText(Map<String, dynamic> body) {
    final choices = body['choices'] as List?;
    if (choices == null || choices.isEmpty) {
      throw Exception('Aucun choix dans la réponse OpenAI: $body');
    }
    final message = (choices.first as Map<String, dynamic>)['message'] as Map<String, dynamic>?;
    final text = message?['content'] as String?;
    if (text == null) {
      throw Exception('Aucun contenu texte dans la réponse OpenAI: $body');
    }
    return text;
  }
}
