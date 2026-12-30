/// Configuration centralisée des URLs des microservices via `--dart-define`.
class AppConfig {
  static const String userServiceUrl = String.fromEnvironment(
    'USER_SERVICE_URL',
    defaultValue: 'http://localhost:8081',
  );

  static const String orchestratorUrl = String.fromEnvironment(
    'ORCHESTRATOR_URL',
    defaultValue: 'http://localhost:8080',
  );

  static const String plotServiceUrl = String.fromEnvironment(
    'PLOT_SERVICE_URL',
    defaultValue: 'http://127.0.0.1:5000',
  );
}
