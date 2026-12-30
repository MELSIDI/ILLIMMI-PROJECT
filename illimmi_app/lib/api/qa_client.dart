import 'dart:convert';
import 'package:http/http.dart' as http;
import '../config/app_config.dart';

/// Client API pour le service Q&A interactif de l'orchestrateur.
class QaClient {
  static Future<String?> askQuestion({
    required String courseTitle,
    required String question,
    required String currentTimeFormatted,
  }) async {
    final response = await http
        .post(
          Uri.parse('${AppConfig.orchestratorUrl}/qa/ask'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({
            'course': courseTitle,
            'question': question,
            'timestamp': currentTimeFormatted,
          }),
        )
        .timeout(const Duration(seconds: 10));

    if (response.statusCode == 200) {
      final data = jsonDecode(response.body);
      if (data is Map<String, dynamic>) {
        return data['answer'] as String? ?? '';
      }
    }
    return null;
  }
}
