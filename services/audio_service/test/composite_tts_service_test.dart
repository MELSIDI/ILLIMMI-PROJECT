import 'dart:io';

import 'package:audio_service/align/remote_whisper_aligner.dart';
import 'package:audio_service/tts/composite_tts_service.dart';
import 'package:audio_service/tts/openrouter_tts_service.dart';
import 'package:audio_service/tts/piper_service.dart';
import 'package:test/test.dart';

class FakePiperService extends PiperServices {
  int callCount = 0;
  @override
  Future<TtsResults?> tts({
    required String text,
    required String dirName,
    required String fileName,
    String? preferredProvider,
  }) async {
    callCount++;
    return TtsResults(file: File('fake_piper.wav'), duration: 5.0);
  }
}

class FakeFailingOpenRouterService extends OpenRouterTtsService {
  int callCount = 0;
  @override
  Future<TtsResults?> tts({
    required String text,
    required String dirName,
    required String fileName,
    String? preferredProvider,
  }) async {
    callCount++;
    throw Exception('Simulated OpenRouter network or quota error');
  }
}

class FakeSuccessOpenRouterService extends OpenRouterTtsService {
  int callCount = 0;
  @override
  Future<TtsResults?> tts({
    required String text,
    required String dirName,
    required String fileName,
    String? preferredProvider,
  }) async {
    callCount++;
    return TtsResults(file: File('fake_openrouter.wav'), duration: 8.0);
  }
}

void main() {
  group('CompositeTtsService', () {
    test('utilise le TTS local quand le provider demandé est local ou piper', () async {
      final fakePiper = FakePiperService();
      final fakeOpenRouter = FakeSuccessOpenRouterService();
      final composite = CompositeTtsService(
        localPiper: fakePiper,
        openRouter: fakeOpenRouter,
      );

      final res = await composite.tts(
        text: 'Test',
        dirName: 'test_dir',
        fileName: 'audio',
        preferredProvider: 'local',
      );

      expect(res, isNotNull);
      expect(fakePiper.callCount, equals(1));
      expect(fakeOpenRouter.callCount, equals(0));
      expect(res!.file!.path, contains('fake_piper.wav'));
    });

    test('utilise OpenRouter quand disponible en mode openrouter', () async {
      final fakePiper = FakePiperService();
      final fakeOpenRouter = FakeSuccessOpenRouterService();
      final composite = CompositeTtsService(
        localPiper: fakePiper,
        openRouter: fakeOpenRouter,
      );

      final res = await composite.tts(
        text: 'Test',
        dirName: 'test_dir',
        fileName: 'audio',
        preferredProvider: 'openrouter',
      );

      expect(res, isNotNull);
      expect(fakeOpenRouter.callCount, equals(1));
      expect(fakePiper.callCount, equals(0));
      expect(res!.file!.path, contains('fake_openrouter.wav'));
    });

    test('bascule automatiquement sur Piper local en cas d\'erreur OpenRouter', () async {
      final fakePiper = FakePiperService();
      final fakeFailingOpenRouter = FakeFailingOpenRouterService();
      final composite = CompositeTtsService(
        localPiper: fakePiper,
        openRouter: fakeFailingOpenRouter,
      );

      final res = await composite.tts(
        text: 'Test',
        dirName: 'test_dir',
        fileName: 'audio',
        preferredProvider: 'openrouter',
      );

      expect(res, isNotNull);
      // A bien tenté OpenRouter
      expect(fakeFailingOpenRouter.callCount, equals(1));
      // Et a basculé automatiquement sur le fallback local
      expect(fakePiper.callCount, equals(1));
      expect(res!.file!.path, contains('fake_piper.wav'));
    });

    test('normalise correctement TTS_BASE_URL et configure Qwen3-TTS en mode Colab', () {
      expect(
        OpenRouterTtsService.resolveSpeechEndpoint(null),
        equals('https://openrouter.ai/api/v1/audio/speech'),
      );
      expect(
        OpenRouterTtsService.resolveSpeechEndpoint('https://demo.trycloudflare.com'),
        equals('https://demo.trycloudflare.com/v1/audio/speech'),
      );
      expect(
        OpenRouterTtsService.resolveSpeechEndpoint('https://demo.trycloudflare.com/v1'),
        equals('https://demo.trycloudflare.com/v1/audio/speech'),
      );

      final colabTts = OpenRouterTtsService(
        baseUrl: 'https://demo.trycloudflare.com',
        outputDir: Directory.systemTemp.path,
      );
      expect(colabTts.isCustomEndpoint, isTrue);
      expect(colabTts.model, equals('Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice'));
      expect(colabTts.responseFormat, equals('wav'));
    });

    test('découpe les longs textes en blocs courts pour éviter le timeout Cloudflare TTS', () {
      final longText = List.generate(
        20,
        (i) => 'Voici la phrase numéro $i de notre cours de mathématiques sur les vecteurs.',
      ).join(' ');
      final chunks = OpenRouterTtsService.splitTextIntoChunks(longText, maxChars: 250);
      expect(chunks.length, greaterThan(4));
      for (final c in chunks) {
        expect(c.length, lessThanOrEqualTo(250));
      }
      expect(chunks.join(' '), equals(longText));
    });

    test('normalise correctement WHISPER_BASE_URL pour RemoteWhisperAligner Colab GPU', () {
      expect(
        RemoteWhisperAligner.resolveTranscriptionsEndpoint(null),
        equals('https://api.openai.com/v1/audio/transcriptions'),
      );
      expect(
        RemoteWhisperAligner.resolveTranscriptionsEndpoint('https://demo.trycloudflare.com'),
        equals('https://demo.trycloudflare.com/v1/audio/transcriptions'),
      );
      final aligner = RemoteWhisperAligner(baseUrl: 'https://demo.trycloudflare.com');
      expect(aligner.isCustomEndpoint, isTrue);
      expect(aligner.model, equals('large-v3-turbo'));
    });

    test('ne bascule PAS silencieusement sur Piper en mode colab en cas d\'erreur', () async {
      final fakePiper = FakePiperService();
      final fakeFailingRemote = FakeFailingOpenRouterService();
      final composite = CompositeTtsService(
        localPiper: fakePiper,
        openRouter: fakeFailingRemote,
      );

      await expectLater(
        () => composite.tts(
          text: 'Test',
          dirName: 'test_dir',
          fileName: 'audio',
          preferredProvider: 'colab',
        ),
        throwsA(isA<Exception>()),
      );
      expect(fakeFailingRemote.callCount, equals(1));
      expect(fakePiper.callCount, equals(0));
    });
  });
}
