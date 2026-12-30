import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:illimmi_app/models/course.dart';
import 'package:illimmi_app/screens/corpus_explorer_dialog.dart';
import 'package:illimmi_app/services/corpus_service.dart';
import 'package:illimmi_app/state/session_controller.dart';
import 'package:path/path.dart' as p;

void main() {
  group('CorpusService Tests', () {
    late CorpusService corpusService;

    setUp(() {
      corpusService = CorpusService();
    });

    test('findCorpusDirectory discovers corpus_illimmi_1000 directory', () {
      final dir = CorpusService.findCorpusDirectory();
      expect(dir, isNotNull);
      expect(dir!.existsSync(), isTrue);
      expect(p.basename(dir.path), equals('corpus_illimmi_1000'));
    });

    test(
      'getCorpusCourses retrieves all certified courses (MATH_001 to MATH_005)',
      () async {
        final tempDir = Directory.systemTemp.createTempSync(
          'illimmi_corpus_test_',
        );
        addTearDown(() => tempDir.deleteSync(recursive: true));

        final catalogDir = Directory(p.join(tempDir.path, 'catalog'))
          ..createSync(recursive: true);
        final coursesDir = Directory(p.join(tempDir.path, 'courses'))
          ..createSync(recursive: true);

        final fixtureCourses = <String, Map<String, dynamic>>{
          'MATH_001': {
            'title': 'Intervalles et encadrements de réels',
            'duration': 1077.97,
            'words': 3018,
            'scenes': 7,
          },
          'MATH_002': {
            'title': 'Vecteurs du plan',
            'duration': 350.0,
            'words': 910,
            'scenes': 4,
          },
          'MATH_003': {
            'title': 'Équations de droites',
            'duration': 420.0,
            'words': 1132,
            'scenes': 3,
          },
          'MATH_004': {
            'title': 'Fonctions affines',
            'duration': 580.0,
            'words': 1640,
            'scenes': 5,
          },
          'MATH_005': {
            'title': 'Statistiques descriptives',
            'duration': 240.0,
            'words': 665,
            'scenes': 2,
          },
        };

        final completedCourses = <String, dynamic>{};
        final catalogList = <Map<String, dynamic>>[];

        for (final entry in fixtureCourses.entries) {
          final cid = entry.key;
          final data = entry.value;
          completedCourses[cid] = {
            'title': data['title'],
            'duration_seconds': data['duration'],
            'word_count': data['words'],
            'rendered_scenes': data['scenes'],
            'status': 'READY',
          };
          catalogList.add({
            'id': cid,
            'title': data['title'],
            'subject': 'Mathématiques',
            'level': 'Seconde',
            'domain': 'Algèbre',
          });

          final courseDir = Directory(p.join(coursesDir.path, cid))
            ..createSync(recursive: true);
          File(p.join(courseDir.path, 'course.hc')).writeAsStringSync(
            'name "${data['title']}"\naudio "narration.wav"\n',
          );
          File(
            p.join(courseDir.path, 'narration.wav'),
          ).writeAsBytesSync(const [0, 1, 2, 3]);
          final rendersDir = Directory(p.join(courseDir.path, 'renders'))
            ..createSync(recursive: true);
          final sceneCount = data['scenes'] as int;
          for (int i = 1; i <= sceneCount; i++) {
            File(
              p.join(rendersDir.path, 'scene_$i.png'),
            ).writeAsBytesSync(const [0]);
          }
        }

        File(p.join(catalogDir.path, 'progress.json')).writeAsStringSync(
          jsonEncode({'completed_courses': completedCourses}),
        );
        File(
          p.join(catalogDir.path, 'corpus_1000_full.json'),
        ).writeAsStringSync(jsonEncode(catalogList));

        final isolatedService = CorpusService(corpusDir: tempDir);
        final courses = await isolatedService.getCorpusCourses(
          forceRefresh: true,
        );
        expect(courses.length, greaterThanOrEqualTo(5));

        final math001 = courses.firstWhere((c) => c.id == 'MATH_001');
        expect(math001.title, contains('Intervalles et encadrements de réels'));
        expect(math001.durationSeconds, greaterThan(1000.0));
        expect(math001.wordCount, equals(3018));
        expect(math001.renderedScenes, equals(7));
        expect(math001.hasAudio, isTrue);
        expect(math001.hasScript, isTrue);
        expect(math001.scenePngPaths.length, equals(7));

        final math002 = courses.firstWhere((c) => c.id == 'MATH_002');
        expect(math002.durationSeconds, greaterThan(300.0));
        expect(math002.wordCount, equals(910));
        expect(math002.renderedScenes, equals(4));

        final math003 = courses.firstWhere((c) => c.id == 'MATH_003');
        expect(math003.durationSeconds, greaterThan(390.0));
        expect(math003.wordCount, equals(1132));

        final math004 = courses.firstWhere((c) => c.id == 'MATH_004');
        expect(math004.durationSeconds, greaterThan(540.0));
        expect(math004.wordCount, equals(1640));

        final math005 = courses.firstWhere((c) => c.id == 'MATH_005');
        expect(math005.durationSeconds, greaterThan(200.0));
        expect(math005.wordCount, equals(665));
      },
    );

    test(
      'loadCourse parses course.hc and resolves audio path correctly',
      () async {
        final tempDir = Directory.systemTemp.createTempSync(
          'illimmi_load_test_',
        );
        addTearDown(() => tempDir.deleteSync(recursive: true));

        final courseDir = Directory(p.join(tempDir.path, 'courses', 'MATH_001'))
          ..createSync(recursive: true);
        final hcFile = File(p.join(courseDir.path, 'course.hc'));
        final audioFile = File(p.join(courseDir.path, 'narration.wav'));
        audioFile.writeAsBytesSync(const [0, 1, 2, 3]);
        hcFile.writeAsStringSync('''
course "Intervalles et encadrements de réels" id 1 idgap 1000 for 10.0s audio "narration.wav" {
  text id 10 start 0.5s at (4.0, 7.5) ''[bold]Introduction aux intervalles[/bold]'' ;
}
''');

        final math001 = CorpusCourse(
          id: 'MATH_001',
          title: 'Intervalles et encadrements de réels',
          subject: 'Mathématiques',
          level: 'Seconde',
          domain: 'Algèbre',
          durationSeconds: 10.0,
          wordCount: 3,
          worldModelScore: 10.0,
          renderedScenes: 0,
          status: 'READY',
          courseDirPath: courseDir.path,
          hcPath: hcFile.path,
          audioPath: audioFile.path,
          scenePngPaths: const [],
        );

        final Course parsed = await corpusService.loadCourse(math001);
        expect(parsed.name, contains('Intervalles et encadrements de réels'));
        expect(parsed.config.audioPath, isNotNull);
        expect(File(parsed.config.audioPath!).existsSync(), isTrue);
        expect(parsed.globalRegistry.isNotEmpty, isTrue);
      },
    );
  });

  group('SessionController Dev Role Tests', () {
    test('isDev identifies developer and AI engineer roles', () {
      final controller = SessionController();
      expect(controller.isDev, isFalse);

      controller.role = 'ai_engineer';
      expect(controller.isDev, isTrue);

      controller.role = 'dev';
      expect(controller.isDev, isTrue);

      controller.role = 'user';
      controller.email = 'ai.engineer@illimmi.ai';
      expect(controller.isDev, isFalse);

      controller.email = 'dev@illimmi.dev';
      expect(controller.isDev, isFalse);

      controller.email = 'student@example.com';
      controller.role = 'user';
      expect(controller.isDev, isFalse);
    });

    test(
      'loginAsDev does not fall back to forged local token when backend is unreachable',
      () async {
        final controller = SessionController();
        await expectLater(
          () => controller.loginAsDev(
            email: 'ai.engineer@illimmi.ai',
            password: 'test-password',
          ),
          throwsException,
        );
        expect(controller.isLoggedIn, isFalse);
        expect(controller.isDev, isFalse);
      },
    );
  });

  group('CorpusExplorerDialog Widget Tests', () {
    testWidgets(
      'Renders corpus explorer dialog with certified courses and filters',
      (tester) async {
        tester.view.physicalSize = const Size(1280, 800);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() => tester.view.resetPhysicalSize());

        final corpusService = CorpusService();
        // Précharge le cache pour que le rendu synchrone soit immédiat
        await corpusService.getCorpusCourses();
        CorpusCourse? selectedCourse;

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: CorpusExplorerDialog(
                corpusService: corpusService,
                onPlayCourse: (course) => selectedCourse = course,
              ),
            ),
          ),
        );

        // Permet à l'initialisation asynchrone de s'exécuter
        await tester.runAsync(() async {
          await Future.delayed(const Duration(milliseconds: 100));
        });
        await tester.pumpAndSettle();

        // Vérifie l'en-tête et les badges
        expect(find.text('Laboratoire Corpus ILLIMMI'), findsOneWidget);
        expect(find.text('AI ENGINEER / DEV'), findsOneWidget);

        // Vérifie la présence des cours certifiés
        expect(find.text('MATH_001'), findsOneWidget);
        expect(find.text('MATH_002'), findsOneWidget);

        // Test de recherche par filtre
        await tester.enterText(find.byType(TextField), 'MATH_001');
        await tester.pumpAndSettle();

        // Il y a 'MATH_001' dans le TextField et dans la carte du cours filtré
        expect(find.text('MATH_001'), findsNWidgets(2));
        expect(find.text('MATH_002'), findsNothing);

        // Test de sélection du cours pour le player
        final playBtn = find
            .widgetWithText(FilledButton, 'Lire le cours')
            .first;
        await tester.tap(playBtn);
        await tester.pump();

        expect(selectedCourse, isNotNull);
        expect(selectedCourse!.id, equals('MATH_001'));
      },
    );
  });
}
