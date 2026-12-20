import 'package:generation_orchestrator/pipeline/openai_client.dart';
import 'package:test/test.dart';

void main() {
  group('OpenAiClient endpoint and Colab Qwen configuration', () {
    test('normalise correctement OPENAI_BASE_URL (racine, /v1, ou complet)', () {
      expect(
        OpenAiClient.resolveChatCompletionsEndpoint(null),
        equals('https://api.openai.com/v1/chat/completions'),
      );
      expect(
        OpenAiClient.resolveChatCompletionsEndpoint('https://demo.trycloudflare.com'),
        equals('https://demo.trycloudflare.com/v1/chat/completions'),
      );
      expect(
        OpenAiClient.resolveChatCompletionsEndpoint('https://demo.trycloudflare.com/'),
        equals('https://demo.trycloudflare.com/v1/chat/completions'),
      );
      expect(
        OpenAiClient.resolveChatCompletionsEndpoint('https://demo.trycloudflare.com/v1'),
        equals('https://demo.trycloudflare.com/v1/chat/completions'),
      );
      expect(
        OpenAiClient.resolveChatCompletionsEndpoint(
          'https://demo.trycloudflare.com/v1/chat/completions',
        ),
        equals('https://demo.trycloudflare.com/v1/chat/completions'),
      );
    });

    test('utilise qwen4:35b-a3b-q4_K_M par défaut avec un endpoint custom Colab', () {
      final client = OpenAiClient(
        baseUrl: 'https://demo.trycloudflare.com',
        reasoningEffort: 'none',
      );
      expect(client.isCustomEndpoint, isTrue);
      expect(client.endpoint, equals('https://demo.trycloudflare.com/v1/chat/completions'));
      expect(client.model, equals('qwen4:35b-a3b-q4_K_M'));
      expect(client.reasoningEffort, equals('none'));
    });

    test('collecte proprement un flux SSE (delta.content) en ignorant reasoning', () async {
      final sseLines = Stream<String>.fromIterable([
        'data: {"choices":[{"delta":{"reasoning":"reflexion interne"}}]}',
        'data: {"choices":[{"delta":{"content":"Bonjour "}}]}',
        'data: {"choices":[{"delta":{"content":"les élèves !"}}]}',
        'data: [DONE]',
      ]);
      final text = await OpenAiClient.collectSseContent(sseLines);
      expect(text, equals('Bonjour les élèves !'));
    });
  });
}
