import 'dart:io';

import 'local_sherpa_aligner.dart';
import 'remote_whisper_aligner.dart';
import 'whispercpp_aligner.dart';
import 'word_aligner.dart';

/// Sélectionne l'implémentation de [WordAligner] via la variable
/// d'environnement `ALIGNER_BACKEND` (`local` | `remote` | `colab` | `whispercpp`).
WordAligner createAligner() {
  final backend = (Platform.environment['ALIGNER_BACKEND'] ?? 'remote').toLowerCase();
  switch (backend) {
    case 'local':
      return LocalSherpaAligner();
    case 'remote':
    case 'colab':
      return RemoteWhisperAligner();
    case 'whispercpp':
      return WhisperCppAligner();
    default:
      throw ArgumentError(
        'ALIGNER_BACKEND invalide: "$backend" (attendu: "local", "remote", "colab" ou "whispercpp")',
      );
  }
}
