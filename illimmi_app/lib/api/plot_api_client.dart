import 'dart:convert';
import 'package:http/http.dart' as http;
import '../config/app_config.dart';

/// Exception levée lorsque le service de tracé interactif renvoie un code d'erreur HTTP.
class PlotApiException implements Exception {
  final int statusCode;
  const PlotApiException(this.statusCode);
}

/// Client API pour le service de tracé interactif Python.
class PlotApiClient {
  static Future<String> fetchInteractivePlotHtml(String code) async {
    final response = await http
        .post(
          Uri.parse('${AppConfig.plotServiceUrl}/plot_interactive'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'code': code}),
        )
        .timeout(const Duration(seconds: 15));

    if (response.statusCode == 200) {
      return response.body;
    }
    throw PlotApiException(response.statusCode);
  }
}
