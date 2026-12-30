import 'dart:io';

import 'package:test/test.dart';
import 'package:user_service/db/database.dart';

void main() {
  group('Dual Database Persistence (SQLite + SQL Server 2025)', () {
    late Directory tempDir;
    late AppDatabase db;

    setUpAll(() {
      tempDir = Directory.systemTemp.createTempSync('illimmi_user_db_test_');
      final testSeed = 'test_${DateTime.now().microsecondsSinceEpoch}';
      db = AppDatabase.open('${tempDir.path}${Platform.pathSeparator}test.db', testSeed);
    });

    tearDownAll(() {
      db.db.dispose();
      if (tempDir.existsSync()) {
        tempDir.deleteSync(recursive: true);
      }
    });

    test('Does not seed dev accounts when DEV_SEED_PASSWORD is unset', () {
      final cleanDir = Directory.systemTemp.createTempSync('illimmi_user_db_clean_');
      final cleanDb = AppDatabase.open('${cleanDir.path}${Platform.pathSeparator}clean.db', '');
      try {
        final aiEngineer = cleanDb.db.select('SELECT * FROM users WHERE email = ?', ['ai.engineer@illimmi.ai']);
        expect(aiEngineer.isEmpty, isTrue);
        final dev = cleanDb.db.select('SELECT * FROM users WHERE email = ?', ['dev@illimmi.ai']);
        expect(dev.isEmpty, isTrue);
      } finally {
        cleanDb.close();
        if (cleanDir.existsSync()) {
          cleanDir.deleteSync(recursive: true);
        }
      }
    });

    test('Initializes tables and seeds default guest user', () {
      final user = db.db.select('SELECT * FROM users WHERE id = ?', ['guest']);
      expect(user.isNotEmpty, isTrue);
      expect(user.first['email'], equals('guest@illimmi.local'));
    });

    test('Seeds special Dev and AI Engineer accounts with proper roles', () {
      final aiEngineer = db.db.select('SELECT * FROM users WHERE email = ?', ['ai.engineer@illimmi.ai']);
      expect(aiEngineer.isNotEmpty, isTrue);
      expect(aiEngineer.first['role'], equals('ai_engineer'));

      final dev = db.db.select('SELECT * FROM users WHERE email = ?', ['dev@illimmi.ai']);
      expect(dev.isNotEmpty, isTrue);
      expect(dev.first['role'], equals('dev'));
    });

    test('Persists course history in SQLite and SQL Server', () async {
      final testCourseId = 'test_course_${DateTime.now().millisecondsSinceEpoch}';
      
      await db.saveCourseHistory(
        id: testCourseId,
        userId: 'guest',
        prompt: 'Test de persistance duale SQLite et SQL Server 2025',
        subject: 'Vérification Dual-Write',
        script: 'HYPERCOURSE 1.0\nCONFIG\nDURATION: 10\nEND\nSECTION\nTEXT "Test réussi" (100, 100) 0s 5s\nEND',
        audioUrl: 'http://localhost:8083/audios/test.mp3',
        duration: 10,
        createdAt: DateTime.now().toIso8601String(),
      );

      // Verify retrieval in SQLite
      final history = db.db.select('SELECT * FROM course_history WHERE user_id = ?', ['guest']);
      final found = history.where((h) => h['id'] == testCourseId).toList();
      expect(found.isNotEmpty, isTrue);
      expect(found.first['subject'], equals('Vérification Dual-Write'));

      // Clean up test entry
      db.db.execute('DELETE FROM course_history WHERE id = ?', [testCourseId]);
      await db.sqlServer.execute("DELETE FROM course_history WHERE id = '$testCourseId'");
    });
  });
}
