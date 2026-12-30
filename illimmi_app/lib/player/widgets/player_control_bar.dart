import 'package:flutter/material.dart';

import '../../theme/app_theme.dart';

/// Barre de contrôle flottante du lecteur (lecture, progression, volume, vitesse, Q&A).
class PlayerControlBar extends StatelessWidget {
  static const int _skipSeconds = 10;

  final double currentTimeSeconds;
  final double totalTimeSeconds;
  final String Function(double) formatDuration;
  final bool isPlaying;
  final double volume;
  final bool showVolumeSlider;
  final double playbackSpeed;
  final bool isFullscreen;
  final TextEditingController questionController;
  final FocusNode questionFocusNode;
  final ValueChanged<double> onSeek;
  final ValueChanged<int> onSkip;
  final VoidCallback onTogglePlayPause;
  final VoidCallback onToggleVolumeSlider;
  final ValueChanged<double> onVolumeChanged;
  final ValueChanged<double> onSpeedSelected;
  final VoidCallback onToggleFullscreen;
  final VoidCallback onSubmitQuestion;
  final VoidCallback onInteractionPause;

  const PlayerControlBar({
    super.key,
    required this.currentTimeSeconds,
    required this.totalTimeSeconds,
    required this.formatDuration,
    required this.isPlaying,
    required this.volume,
    required this.showVolumeSlider,
    required this.playbackSpeed,
    required this.isFullscreen,
    required this.questionController,
    required this.questionFocusNode,
    required this.onSeek,
    required this.onSkip,
    required this.onTogglePlayPause,
    required this.onToggleVolumeSlider,
    required this.onVolumeChanged,
    required this.onSpeedSelected,
    required this.onToggleFullscreen,
    required this.onSubmitQuestion,
    required this.onInteractionPause,
  });

  Widget _buildVolumeControl() {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        IconButton(
          icon: Icon(
            volume == 0 ? Icons.volume_off_rounded : Icons.volume_up_rounded,
            color: const Color(0xFFF2F6F3),
            size: 20,
          ),
          tooltip: 'Volume',
          onPressed: onToggleVolumeSlider,
        ),
        if (showVolumeSlider)
          SizedBox(
            width: 80,
            child: Slider(
              min: 0.0,
              max: 1.0,
              value: volume,
              activeColor: const Color(0xFFF2F6F3),
              inactiveColor: Colors.white.withValues(alpha: 0.25),
              onChanged: onVolumeChanged,
            ),
          ),
      ],
    );
  }

  Widget _buildSpeedControl() {
    const speeds = [0.75, 1.0, 1.25, 1.5, 2.0];

    return PopupMenuButton<double>(
      initialValue: playbackSpeed,
      tooltip: 'Vitesse de lecture',
      color: const Color(0xFF1B382B),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: const BorderSide(color: Color(0x33FFFFFF)),
      ),
      onSelected: onSpeedSelected,
      itemBuilder: (context) => speeds
          .map(
            (s) => PopupMenuItem<double>(
              value: s,
              child: Text(
                '${s}x',
                style: TextStyle(
                  color: playbackSpeed == s
                      ? AppTheme.chalkBlue
                      : const Color(0xFFF2F6F3),
                  fontWeight: playbackSpeed == s
                      ? FontWeight.bold
                      : FontWeight.normal,
                ),
              ),
            ),
          )
          .toList(),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: Colors.white.withValues(alpha: 0.3)),
          color: Colors.white.withValues(alpha: 0.08),
        ),
        child: Text(
          '${playbackSpeed == 1.0 ? '1' : playbackSpeed}x',
          style: const TextStyle(
            color: Color(0xFFF2F6F3),
            fontSize: 12,
            fontWeight: FontWeight.bold,
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final total = totalTimeSeconds;
    final current = currentTimeSeconds.clamp(0.0, total > 0 ? total : 0.0);

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      decoration: BoxDecoration(
        color: Colors.black.withValues(alpha: 0.65),
        borderRadius: BorderRadius.circular(24),
        border: Border.all(
          color: Colors.white.withValues(alpha: 0.35),
          width: 1.2,
        ),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.45),
            blurRadius: 20,
            offset: const Offset(0, 6),
          ),
        ],
      ),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final isMobile = constraints.maxWidth < 600;
          final sliderWidget = Expanded(
            child: SliderTheme(
              data: SliderTheme.of(context).copyWith(
                trackHeight: 3,
                activeTrackColor: const Color(0xFFF2F6F3),
                inactiveTrackColor: Colors.white.withValues(alpha: 0.25),
                thumbColor: const Color(0xFFF2F6F3),
                thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 6),
                overlayShape: const RoundSliderOverlayShape(overlayRadius: 12),
              ),
              child: Slider(
                min: 0.0,
                max: total > 0 ? total : 1.0,
                value: current,
                onChanged: total > 0 ? onSeek : null,
              ),
            ),
          );

          final fullscreenButton = IconButton(
            icon: Icon(
              isFullscreen
                  ? Icons.fullscreen_exit_rounded
                  : Icons.fullscreen_rounded,
              color: const Color(0xFFF2F6F3),
            ),
            onPressed: onToggleFullscreen,
            tooltip: isFullscreen ? 'Quitter le plein écran' : 'Plein écran',
          );

          return Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (isMobile) ...[
                // Mobile Row 1 : timestamps + slider
                Row(
                  children: [
                    Text(
                      formatDuration(current),
                      style: const TextStyle(
                        color: Color(0xFFF2F6F3),
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                    sliderWidget,
                    Text(
                      formatDuration(total),
                      style: const TextStyle(
                        color: Color(0xFFF2F6F3),
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                  ],
                ),
                // Mobile Row 2 : Skip -10s, Play/Pause, Skip +10s, Speed, Fullscreen
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                  children: [
                    IconButton(
                      icon: const Icon(
                        Icons.replay_10_rounded,
                        color: Color(0xFFF2F6F3),
                      ),
                      onPressed: () => onSkip(-_skipSeconds),
                      tooltip: 'Reculer de 10s',
                    ),
                    IconButton(
                      icon: Icon(
                        isPlaying
                            ? Icons.pause_rounded
                            : Icons.play_arrow_rounded,
                        color: const Color(0xFFF2F6F3),
                        size: 28,
                      ),
                      onPressed: onTogglePlayPause,
                      tooltip: isPlaying ? 'Pause' : 'Lecture',
                    ),
                    IconButton(
                      icon: const Icon(
                        Icons.forward_10_rounded,
                        color: Color(0xFFF2F6F3),
                      ),
                      onPressed: () => onSkip(_skipSeconds),
                      tooltip: 'Avancer de 10s',
                    ),
                    _buildSpeedControl(),
                    fullscreenButton,
                  ],
                ),
              ] else
                // Desktop / Tablet Row 1 : contrôles de lecture + slide de progression
                Row(
                  children: [
                    IconButton(
                      icon: const Icon(
                        Icons.replay_10_rounded,
                        color: Color(0xFFF2F6F3),
                      ),
                      onPressed: () => onSkip(-_skipSeconds),
                      tooltip: 'Reculer de 10s',
                    ),
                    IconButton(
                      icon: Icon(
                        isPlaying
                            ? Icons.pause_rounded
                            : Icons.play_arrow_rounded,
                        color: const Color(0xFFF2F6F3),
                        size: 28,
                      ),
                      onPressed: onTogglePlayPause,
                      tooltip: isPlaying ? 'Pause' : 'Lecture',
                    ),
                    IconButton(
                      icon: const Icon(
                        Icons.forward_10_rounded,
                        color: Color(0xFFF2F6F3),
                      ),
                      onPressed: () => onSkip(_skipSeconds),
                      tooltip: 'Avancer de 10s',
                    ),
                    const SizedBox(width: 8),
                    Text(
                      formatDuration(current),
                      style: const TextStyle(
                        color: Color(0xFFF2F6F3),
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                    sliderWidget,
                    Text(
                      formatDuration(total),
                      style: const TextStyle(
                        color: Color(0xFFF2F6F3),
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                    const SizedBox(width: 8),
                    _buildVolumeControl(),
                    const SizedBox(width: 6),
                    _buildSpeedControl(),
                    const SizedBox(width: 4),
                    fullscreenButton,
                  ],
                ),
              Divider(height: 8, color: Colors.white.withValues(alpha: 0.15)),
              // Rangée 2 : interaction / question
              Row(
                children: [
                  // Bouton Interaction (pause pour poser question)
                  IconButton(
                    icon: const Icon(
                      Icons.front_hand_outlined,
                      color: Color(0xFFF2F6F3),
                      size: 20,
                    ),
                    onPressed: onInteractionPause,
                    tooltip: 'Pause pour interaction',
                  ),
                  const SizedBox(width: 4),
                  // Champ de saisie pour question
                  Expanded(
                    child: TextField(
                      controller: questionController,
                      focusNode: questionFocusNode,
                      style: const TextStyle(
                        color: Color(0xFFF2F6F3),
                        fontSize: 14,
                      ),
                      decoration: const InputDecoration(
                        hintText: "Posez une question...",
                        hintStyle: TextStyle(
                          color: Color(0xFF7E978A),
                          fontSize: 13,
                        ),
                        border: InputBorder.none,
                        enabledBorder: InputBorder.none,
                        focusedBorder: InputBorder.none,
                        filled: false,
                        contentPadding: EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 8,
                        ),
                      ),
                      onSubmitted: (_) => onSubmitQuestion(),
                    ),
                  ),
                  // Bouton Envoyer question (blanc)
                  IconButton(
                    icon: const Icon(
                      Icons.send_rounded,
                      color: Color(0xFFF2F6F3),
                      size: 20,
                    ),
                    onPressed: onSubmitQuestion,
                    tooltip: 'Envoyer la question',
                  ),
                  // Bouton Micro (blanc)
                  IconButton(
                    icon: const Icon(
                      Icons.mic_none_rounded,
                      color: Color(0xFFF2F6F3),
                      size: 20,
                    ),
                    onPressed: () {
                      ScaffoldMessenger.of(context).showSnackBar(
                        const SnackBar(
                          content: Text(
                            'Reconnaissance vocale bientôt disponible',
                          ),
                          duration: Duration(seconds: 2),
                        ),
                      );
                    },
                    tooltip: 'Reconnaissance vocale',
                  ),
                ],
              ),
            ],
          );
        },
      ),
    );
  }
}
