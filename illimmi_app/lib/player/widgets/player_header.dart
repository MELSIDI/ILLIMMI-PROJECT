import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../theme/app_theme.dart';
import '../../theme/board_theme.dart';

/// En-tête flottant du lecteur avec titre du cours, redémarrage, copie et thème.
class PlayerHeader extends StatelessWidget {
  final String title;
  final BoardTheme boardTheme;
  final VoidCallback onRestart;
  final ValueChanged<BoardTheme> onThemeSelected;

  const PlayerHeader({
    super.key,
    required this.title,
    required this.boardTheme,
    required this.onRestart,
    required this.onThemeSelected,
  });

  @override
  Widget build(BuildContext context) {
    final displayTitle =
        title.isNotEmpty ? title : 'Cours interactif ILLIMMI';

    return LayoutBuilder(
      builder: (context, constraints) {
        // Espace réservé à gauche pour les boutons [← Retour] et [ILLIMMI ⌄] de la Sidebar
        final isMobile = constraints.maxWidth < 600;
        final isCompact = constraints.maxWidth < 900;
        final leftReservedWidth = isMobile ? 116.0 : (isCompact ? 268.0 : 255.0);
        final rightBalanceWidth = isMobile ? 8.0 : (isCompact ? 70.0 : 105.0);

        return Container(
          height: 56,
          padding: EdgeInsets.symmetric(horizontal: isMobile ? 8 : 16),
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: [Colors.black.withValues(alpha: 0.7), Colors.transparent],
            ),
          ),
          child: Row(
            children: [
              // Espace réservé pour éviter toute superposition avec la navigation Sidebar
              SizedBox(width: leftReservedWidth),
              Expanded(
                child: Text(
                  displayTitle,
                  textAlign: TextAlign.center,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: const Color(0xFFF2F6F3),
                    fontSize: isMobile ? 14 : 18,
                    fontWeight: FontWeight.w600,
                    letterSpacing: 0.3,
                    shadows: const [
                      Shadow(color: Colors.black54, blurRadius: 6),
                    ],
                  ),
                ),
              ),
              IconButton(
                icon: const Icon(
                  Icons.restart_alt_rounded,
                  color: Color(0xFFF2F6F3),
                ),
                tooltip: 'Recommencer le cours',
                visualDensity: isMobile
                    ? VisualDensity.compact
                    : VisualDensity.standard,
                constraints: isMobile
                    ? const BoxConstraints(minWidth: 36, minHeight: 36)
                    : null,
                onPressed: onRestart,
              ),
              IconButton(
                icon: const Icon(
                  Icons.copy_rounded,
                  color: Color(0xFFF2F6F3),
                  size: 19,
                ),
                tooltip: 'Copier le titre du cours',
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: displayTitle));
                  ScaffoldMessenger.of(context).showSnackBar(
                    const SnackBar(
                      content: Text('Titre du cours copié !'),
                      duration: Duration(seconds: 2),
                    ),
                  );
                },
              ),
              const SizedBox(width: 8),
              PopupMenuButton<BoardTheme>(
                icon: const Icon(
                  Icons.palette_outlined,
                  color: Color(0xFFF2F6F3),
                ),
                tooltip: 'Thème du tableau',
                color: const Color(0xFF1B382B),
                elevation: 8,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(16),
                  side: const BorderSide(color: Color(0x33FFFFFF)),
                ),
                initialValue: boardTheme,
                onSelected: onThemeSelected,
                itemBuilder: (context) => BoardTheme.all.map((t) {
                  final isSelected = boardTheme.type == t.type;
                  return PopupMenuItem<BoardTheme>(
                    value: t,
                    child: Row(
                      children: [
                        Container(
                          width: 18,
                          height: 18,
                          decoration: BoxDecoration(
                            color: t.backgroundColor,
                            shape: BoxShape.circle,
                            border: Border.all(
                              color: isSelected
                                  ? AppTheme.chalkBlue
                                  : Colors.white60,
                              width: isSelected ? 2.0 : 1.2,
                            ),
                          ),
                        ),
                        const SizedBox(width: 12),
                        Text(
                          t.label,
                          style: TextStyle(
                            color: isSelected
                                ? AppTheme.chalkBlue
                                : const Color(0xFFF2F6F3),
                            fontWeight: isSelected
                                ? FontWeight.bold
                                : FontWeight.normal,
                          ),
                        ),
                      ],
                    ),
                  );
                }).toList(),
              ),
              // Équilibrage visuel pour que le titre reste centré sur l'écran
              SizedBox(width: rightBalanceWidth),
            ],
          ),
        );
      },
    );
  }
}
