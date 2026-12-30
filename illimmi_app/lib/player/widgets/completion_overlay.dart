import 'package:flutter/material.dart';

import '../../theme/app_theme.dart';

/// Overlay de célébration affiché à la fin d'un cours.
class CompletionOverlay extends StatelessWidget {
  final bool isCompleted;
  final String formattedDuration;
  final VoidCallback onReplay;
  final VoidCallback onBack;

  const CompletionOverlay({
    super.key,
    required this.isCompleted,
    required this.formattedDuration,
    required this.onReplay,
    required this.onBack,
  });

  @override
  Widget build(BuildContext context) {
    if (!isCompleted) {
      return const SizedBox.shrink();
    }

    return Center(
      child: FittedBox(
        fit: BoxFit.scaleDown,
        child: Container(
          margin: const EdgeInsets.all(24),
          padding: const EdgeInsets.symmetric(horizontal: 32, vertical: 24),
          decoration: BoxDecoration(
            color: const Color(0xFF142B20).withValues(alpha: 0.95),
            borderRadius: BorderRadius.circular(24),
            border: Border.all(
              color: AppTheme.chalkBlue.withValues(alpha: 0.6),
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
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.check_circle_outline_rounded,
                color: AppTheme.chalkGreen,
                size: 56,
              ),
              const SizedBox(height: 12),
              const Text(
                'Cours terminé !',
                style: TextStyle(
                  color: AppTheme.chalkWhite,
                  fontSize: 22,
                  fontWeight: FontWeight.bold,
                ),
              ),
              const SizedBox(height: 6),
              Text(
                'Durée totale : $formattedDuration',
                style: const TextStyle(color: AppTheme.chalkDust, fontSize: 13),
              ),
              const SizedBox(height: 20),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  FilledButton.icon(
                    onPressed: onReplay,
                    icon: const Icon(Icons.replay_rounded),
                    label: const Text('Revoir le cours'),
                    style: FilledButton.styleFrom(
                      backgroundColor: AppTheme.chalkBlue,
                      foregroundColor: AppTheme.chalkboardGreenDeep,
                    ),
                  ),
                  const SizedBox(width: 12),
                  OutlinedButton.icon(
                    onPressed: onBack,
                    icon: const Icon(Icons.home_rounded),
                    label: const Text('Nouveau cours'),
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppTheme.chalkWhite,
                      side: const BorderSide(color: Colors.white38),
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
