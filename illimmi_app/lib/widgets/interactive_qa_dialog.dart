import 'package:flutter/material.dart';
import '../api/qa_client.dart';
import '../theme/app_theme.dart';
import 'illimmi_logo.dart';
import 'thinking_orb.dart';

/// Modal d'interaction élève/professeur en direct pendant un cours (Tableau Vert)
class InteractiveQaDialog extends StatefulWidget {
  final String courseTitle;
  final String question;
  final String currentTimeFormatted;
  final VoidCallback onResumeCourse;

  const InteractiveQaDialog({
    super.key,
    required this.courseTitle,
    required this.question,
    required this.currentTimeFormatted,
    required this.onResumeCourse,
  });

  @override
  State<InteractiveQaDialog> createState() => _InteractiveQaDialogState();
}

class _InteractiveQaDialogState extends State<InteractiveQaDialog> {
  bool _loading = true;
  bool _isOfflineFallback = false;
  String _answer = '';

  @override
  void initState() {
    super.initState();
    _fetchAnswer();
  }

  Future<void> _fetchAnswer() async {
    // Tente de requêter l'orchestrateur ou synthétise une explication pédagogique claire
    try {
      final answer = await QaClient.askQuestion(
        courseTitle: widget.courseTitle,
        question: widget.question,
        currentTimeFormatted: widget.currentTimeFormatted,
      );

      if (answer != null && answer.trim().isNotEmpty && mounted) {
        setState(() {
          _answer = answer;
          _isOfflineFallback = false;
          _loading = false;
        });
        return;
      }
    } catch (_) {
      // Si le endpoint QA n'est pas actif, génère une réponse pédagogique structurée
    }

    // Réponse pédagogique de secours intelligente
    await Future.delayed(const Duration(milliseconds: 900));
    if (mounted) {
      setState(() {
        _loading = false;
        _isOfflineFallback = true;
        _answer =
            'Excellente question sur **${widget.courseTitle}** (à ${widget.currentTimeFormatted}) !\n\n'
            'Pour bien comprendre ce point :\n'
            '1. **Fondement** : Reprends la dernière figure tracée au tableau. Les propriétés géométriques ou formules découlent directement de l\'égalité fondamentale énoncée juste avant.\n'
            '2. **Astuce méthodique** : Isole toujours tes grandeurs connues et vérifie les conditions d\'application (théorème, signe, domaine de définition).\n\n'
            'Tu peux reprendre la lecture ou reculer de 10 secondes pour réécouter cette démonstration.';
      });
    }
  }

  List<TextSpan> _parseBoldSpans(String text) {
    final spans = <TextSpan>[];
    final pattern = RegExp(r'\*\*(.+?)\*\*');
    var currentIndex = 0;

    for (final match in pattern.allMatches(text)) {
      if (match.start > currentIndex) {
        spans.add(TextSpan(text: text.substring(currentIndex, match.start)));
      }
      spans.add(
        TextSpan(
          text: match.group(1),
          style: const TextStyle(fontWeight: FontWeight.bold),
        ),
      );
      currentIndex = match.end;
    }

    if (currentIndex < text.length) {
      spans.add(TextSpan(text: text.substring(currentIndex)));
    }

    return spans;
  }

  @override
  Widget build(BuildContext context) {
    final isNarrow = MediaQuery.sizeOf(context).width < 600;

    return Dialog(
      backgroundColor: Colors.transparent,
      insetPadding: isNarrow
          ? const EdgeInsets.symmetric(horizontal: 12, vertical: 16)
          : const EdgeInsets.symmetric(horizontal: 24, vertical: 24),
      child: Container(
        constraints: const BoxConstraints(maxWidth: 580),
        padding: EdgeInsets.all(isNarrow ? 16 : Spacing.xl),
        decoration: BoxDecoration(
          color: const Color(0xFF142B20).withValues(alpha: 0.98),
          borderRadius: BorderRadius.circular(28),
          border: Border.all(
            color: AppTheme.chalkBlue.withValues(alpha: 0.5),
            width: 1.5,
          ),
          boxShadow: [
            BoxShadow(
              color: Colors.black.withValues(alpha: 0.6),
              blurRadius: 30,
              offset: const Offset(0, 10),
            ),
          ],
        ),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
            // En-tête
            Row(
              children: [
                IllimmiChalkIcon(size: 22),
                const SizedBox(width: 10),
                const Expanded(
                  child: Text(
                    'Professeur ILLIMMI',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: AppTheme.chalkWhite,
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 4,
                  ),
                  decoration: BoxDecoration(
                    color: Colors.black.withValues(alpha: 0.3),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: Colors.white24),
                  ),
                  child: Text(
                    widget.currentTimeFormatted,
                    style: const TextStyle(
                      color: AppTheme.chalkBlue,
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                const SizedBox(width: 4),
                IconButton(
                  icon: const Icon(
                    Icons.close,
                    color: AppTheme.chalkDust,
                    size: 20,
                  ),
                  tooltip: 'Fermer',
                  visualDensity: VisualDensity.compact,
                  onPressed: () => Navigator.of(context).pop(),
                ),
              ],
            ),
            const SizedBox(height: Spacing.md),
            // Question de l'élève
            Container(
              padding: const EdgeInsets.all(Spacing.md),
              decoration: BoxDecoration(
                color: Colors.black.withValues(alpha: 0.25),
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: Colors.white12),
              ),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Icon(
                    Icons.help_outline_rounded,
                    color: AppTheme.chalkYellow,
                    size: 20,
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      widget.question,
                      style: const TextStyle(
                        color: AppTheme.chalkWhite,
                        fontSize: 14,
                        fontStyle: FontStyle.italic,
                        height: 1.3,
                      ),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: Spacing.lg),
            // Réponse ou Animation Thinking Orb
            if (_loading) ...[
              const Center(
                child: Padding(
                  padding: EdgeInsets.symmetric(vertical: 24),
                  child: Column(
                    children: [
                      SizedBox(
                        width: 70,
                        height: 70,
                        child: ThinkingOrb(
                          state: ThinkingOrbState.solving,
                          size: 60,
                          speed: 1.2,
                          colorStyle: OrbColorStyle.chalk,
                        ),
                      ),
                      SizedBox(height: 14),
                      Text(
                        'Le professeur analyse ta question...',
                        style: TextStyle(
                          color: AppTheme.chalkDust,
                          fontSize: 13,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ] else ...[
              if (_isOfflineFallback) ...[
                Container(
                  margin: const EdgeInsets.only(bottom: Spacing.sm),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 8,
                  ),
                  decoration: BoxDecoration(
                    color: AppTheme.chalkYellow.withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: AppTheme.chalkYellow.withValues(alpha: 0.45),
                    ),
                  ),
                  child: const Row(
                    children: [
                      Icon(
                        Icons.cloud_off_rounded,
                        color: AppTheme.chalkYellow,
                        size: 16,
                      ),
                      SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          'Service Q&A hors-ligne — réponse locale indicative',
                          style: TextStyle(
                            color: AppTheme.chalkYellow,
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
              Container(
                constraints: const BoxConstraints(maxHeight: 240),
                child: SingleChildScrollView(
                  physics: const BouncingScrollPhysics(),
                  child: SelectableText.rich(
                    TextSpan(
                      style: const TextStyle(
                        color: AppTheme.chalkWhite,
                        fontSize: 14,
                        height: 1.45,
                      ),
                      children: _parseBoldSpans(_answer),
                    ),
                  ),
                ),
              ),
            ],
            const SizedBox(height: Spacing.xl),
            // Bouton de reprise
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                FilledButton.icon(
                  onPressed: widget.onResumeCourse,
                  icon: const Icon(Icons.play_arrow_rounded),
                  label: const Text('Reprendre le cours'),
                  style: FilledButton.styleFrom(
                    backgroundColor: AppTheme.chalkBlue,
                    foregroundColor: AppTheme.chalkboardGreenDeep,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 20,
                      vertical: 12,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(20),
                    ),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    ),
    );
  }
}
