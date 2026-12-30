// course_player.dart

import 'dart:async';

import 'dart:io';

import 'package:path/path.dart' as p;

import 'package:flutter/material.dart';

import '../board_painter/board_layout_metrics.dart';

import '../services/corpus_service.dart';

import 'package:audioplayers/audioplayers.dart';

import '../models/hyper_element.dart';

import '../models/basic_elements/text_element.dart';

import '../models/basic_elements/plot_element.dart';

import '../models/basic_elements/mouse_event_element.dart';

import '../board_painter/board_painter.dart';

import '../board_writter/latex_widget.dart';

import '../board_plotter/plot_widget.dart';

import '../models/course.dart';


import '../theme/board_theme.dart';

import '../widgets/chalkboard_frame.dart';

import 'package:flutter/services.dart';

import '../widgets/interactive_qa_dialog.dart';
import 'widgets/completion_overlay.dart';
import 'widgets/player_control_bar.dart';
import 'widgets/player_header.dart';

class CoursePlayer extends StatefulWidget {
  final Course course;

  final double totalDuration;

  final VoidCallback onBack;

  const CoursePlayer({
    super.key,

    required this.course,

    required this.totalDuration,

    required this.onBack,
  });

  @override
  CoursePlayerState createState() => CoursePlayerState();
}

class CoursePlayerState extends State<CoursePlayer>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {

  late AnimationController _controller;

  final AudioPlayer _audioPlayer = AudioPlayer();

  final TextEditingController _questionController = TextEditingController();

  final FocusNode _questionFocusNode = FocusNode();

  List<HyperElement> _dynamicElements = [];

  List<HyperElement> _staticElements = [];

  // Nouveau format ILLIMMI : audio unique et externe déclaré dans le header du cours.

  late final bool _hasCourseAudio;

  // Horloge réelle basée sur l'audio (mode _hasCourseAudio uniquement).

  Duration _audioPosition = Duration.zero;

  Duration _audioDuration = Duration.zero;

  bool _isPlaying = false;

  bool _isCompleted = false;

  // Thème actif du tableau

  BoardTheme _boardTheme = BoardTheme.green;

  // Contrôles en overlay (style YouTube)

  bool _controlsVisible = true;

  Timer? _hideControlsTimer;

  StreamSubscription<Duration>? _durationSub;

  StreamSubscription<Duration>? _positionSub;

  StreamSubscription<void>? _completeSub;

  StreamSubscription<PlayerState>? _playerStateSub;

  // Volume

  double _volume = 1.0;

  bool _showVolumeSlider = false;

  // Vitesse de lecture
  double _playbackSpeed = 1.0;

  // Plein écran / Paysage
  bool _isFullscreen = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);

    _questionFocusNode.addListener(() {
      if (_questionFocusNode.hasFocus) {
        _onUserActivity();
      }
    });

    _hasCourseAudio =
        widget.course.config.audioPath != null &&
        widget.course.config.audioPath!.isNotEmpty;

    // Calculer la vraie durée max depuis les éléments

    double maxTime =
        widget.course.config.duration; // la durée calculer dans le parseur

    /*for (var element in widget.elements) {

      final endTime = element.startTime + element.duration;

      if (endTime > maxTime) {

        maxTime = endTime;

      }

    }*/

    final actualDuration = maxTime > widget.totalDuration
        ? maxTime
        : widget.totalDuration;

    debugPrint('📊 === DURÉE DU COURS ===');

    debugPrint('📊 Durée fournie: ${widget.totalDuration}s');

    debugPrint('📊 Durée calculée: ${maxTime.toStringAsFixed(2)}s');

    debugPrint('📊 Durée utilisée: ${actualDuration.toStringAsFixed(2)}s');

    debugPrint('📊 Nombre d\'éléments: inconue');

    _controller = AnimationController(
      vsync: this,

      duration: Duration(milliseconds: (actualDuration * 1000).round()),
    );

    // Configurer l'audio player

    _audioPlayer.setReleaseMode(ReleaseMode.stop);

    _audioPlayer.setVolume(_volume);

    if (_hasCourseAudio) {
      // Mode audio réel : la barre de progression et le temps courant sont

      // pilotés par la vraie position/durée de l'audio (voir _wireAudioListeners),

      // pas par l'AnimationController.

      _wireAudioListeners();

      _playCourseAudio();

      _isPlaying = true;

      _resetHideTimer();
    } else {
      // Mode legacy sans audio externe : comportement inchangé.

      _controller.addListener(() {
        setState(() {
          _updateAndHandleElements();
        });
      });

      _controller.addStatusListener((status) {
        if (status == AnimationStatus.completed && mounted) {
          setState(() {
            _isPlaying = false;
            _isCompleted = true;
          });
        }
      });

      _controller.forward();

      _isPlaying = true;

      _resetHideTimer();
    }
  }

  /// Écoute la vraie horloge audio pour piloter la progression et le temps

  /// courant du cours, au lieu de la durée estimée par le parseur.

  void _wireAudioListeners() {
    _durationSub = _audioPlayer.onDurationChanged.listen((d) {
      if (!mounted) return;

      setState(() => _audioDuration = d);
    });

    _positionSub = _audioPlayer.onPositionChanged.listen((p) {
      if (!mounted) return;

      setState(() {
        _audioPosition = p;

        _updateAndHandleElements();
      });
    });

    _completeSub = _audioPlayer.onPlayerComplete.listen((_) {
      if (!mounted) return;

      setState(() {
        _isPlaying = false;

        _isCompleted = true;

        // Force la position affichée à la durée réelle : garantit que la

        // barre de progression atteint bien 100% quand la narration se termine.

        _audioPosition = _audioDuration;

        _updateAndHandleElements();
      });
    });

    _playerStateSub = _audioPlayer.onPlayerStateChanged.listen((state) {
      if (!mounted) return;

      setState(() {
        _isPlaying = state == PlayerState.playing;
      });
    });
  }

  /// Lance l'audio unique et externe du cours (nouveau format ILLIMMI), en parallèle

  /// de la timeline visuelle. Contrairement au `speech` legacy, il n'y a qu'un seul

  /// fichier pour tout le cours, démarré dès le lancement.

  Future<void> _playCourseAudio() async {
    final rawPath = widget.course.config.audioPath;

    if (rawPath == null || rawPath.isEmpty) return;

    try {
      if (rawPath.startsWith('http://') || rawPath.startsWith('https://')) {
        final uri = Uri.tryParse(rawPath);
        if (uri == null || !uri.hasAuthority) return;

        await _audioPlayer.play(UrlSource(rawPath));

        await _audioPlayer.setVolume(_volume);
        await _audioPlayer.setPlaybackRate(_playbackSpeed);

        debugPrint('🔊 Audio du cours lancé via HTTP: $rawPath');

        return;
      }

      // Rejeter toute tentative de traversée de répertoire dans les chemins locaux
      if (p.split(rawPath).contains('..')) return;

      // Résolution du fichier local

      File audioFile = File(rawPath);

      // Si le chemin tel quel n'existe pas, normaliser les séparateurs de dossiers

      if (!audioFile.existsSync()) {
        final normalized = rawPath
            .replaceAll('/', Platform.pathSeparator)
            .replaceAll(r'\', Platform.pathSeparator);

        audioFile = File(normalized);
      }

      // Si toujours introuvable (ex: chemin relatif "narration.wav"), chercher via CorpusService

      if (!audioFile.existsSync()) {
        final corpusDir = CorpusService.findCorpusDirectory();

        if (corpusDir != null) {
          final courseCandidates = [
            File(p.join(corpusDir.path, 'courses', rawPath)),

            File(
              p.join(
                corpusDir.path,
                'courses',
                'MATH_${widget.course.config.id.toString().padLeft(3, '0')}',
                'narration.wav',
              ),
            ),

            File(
              p.join(
                corpusDir.path,
                'courses',
                'MATH_${widget.course.config.id}',
                'narration.wav',
              ),
            ),
          ];

          for (final c in courseCandidates) {
            if (c.existsSync()) {
              audioFile = c;

              break;
            }
          }

          if (!audioFile.existsSync()) {
            final filename = p.basename(rawPath);

            try {
              final found = corpusDir
                  .listSync(recursive: true)
                  .whereType<File>()
                  .firstWhere((f) => p.basename(f.path) == filename);

              audioFile = found;
            } catch (_) {}
          }
        }
      }

      if (!audioFile.existsSync()) {
        debugPrint('⚠️ Fichier audio introuvable pour le cours : $rawPath');

        return;
      }

      final nativePath = Platform.isWindows
          ? audioFile.absolute.path.replaceAll('/', r'\')
          : audioFile.absolute.path;

      // Tenter la lecture via DeviceFileSource avec le chemin absolu natif

      try {
        await _audioPlayer.play(DeviceFileSource(nativePath));

        await _audioPlayer.setVolume(_volume);
        await _audioPlayer.setPlaybackRate(_playbackSpeed);

        debugPrint('🔊 Audio du cours lancé (DeviceFileSource): $nativePath');
      } catch (deviceErr) {
        debugPrint(
          '⚠️ DeviceFileSource échoué ($deviceErr), tentative avec UrlSource file URI...',
        );

        final fileUri = audioFile.absolute.uri.toString();

        await _audioPlayer.play(UrlSource(fileUri));

        await _audioPlayer.setVolume(_volume);

        debugPrint('🔊 Audio du cours lancé (UrlSource URI): $fileUri');
      }
    } catch (e) {
      debugPrint('❌ Erreur lecture audio du cours: $e');
    }
  }

  double get _currentTimeSeconds => _hasCourseAudio
      ? _audioPosition.inMilliseconds / 1000.0
      : _controller.value * widget.totalDuration;

  double get _totalTimeSeconds => _hasCourseAudio
      ? (_audioDuration > Duration.zero
            ? _audioDuration.inMilliseconds / 1000.0
            : widget.totalDuration)
      : widget.totalDuration;

  void _updateAndHandleElements() {
    final currentTime = _currentTimeSeconds;

    ActiveElement activeElement = widget.course.queryAll(currentTime);

    _dynamicElements = activeElement.dynamicElement;

    _staticElements = activeElement.staticElement;
  }

  void _onUserActivity() {
    if (_controlsVisible) {
      _resetHideTimer();
    }
  }

  void _toggleControls() {
    FocusScope.of(context).unfocus();

    setState(() {
      _controlsVisible = !_controlsVisible;
    });

    if (_controlsVisible) {
      _resetHideTimer();
    } else {
      _hideControlsTimer?.cancel();
    }
  }

  void _resetHideTimer() {
    _hideControlsTimer?.cancel();

    if (_isPlaying && !_questionFocusNode.hasFocus) {
      _hideControlsTimer = Timer(const Duration(seconds: 4), () {
        if (mounted && _isPlaying && !_questionFocusNode.hasFocus) {
          setState(() => _controlsVisible = false);
        }
      });
    }
  }

  void _togglePlayPause() {
    if (_hasCourseAudio) {
      _toggleAudioPlayPause();
    } else {
      _toggleAnimationPlayPause();
    }
  }

  void _toggleAudioPlayPause() {
    if (_isPlaying) {
      _audioPlayer.pause();

      _hideControlsTimer?.cancel();

      setState(() {
        _isPlaying = false;

        _controlsVisible = true;
      });
    } else {
      if (_isCompleted) {
        setState(() {
          _isCompleted = false;

          _audioPosition = Duration.zero;
        });

        _audioPlayer.seek(Duration.zero);

        _playCourseAudio(); // relance l'audio du cours depuis le début
      } else {
        _audioPlayer.resume();
      }

      setState(() => _isPlaying = true);

      _resetHideTimer();
    }
  }

  void _toggleAnimationPlayPause() {
    setState(() {
      if (_controller.isAnimating) {
        _controller.stop();

        _isPlaying = false;

        _controlsVisible = true;

        _hideControlsTimer?.cancel();
      } else {
        if (_controller.isCompleted) {
          _controller.reset();
        }

        _controller.forward();

        _isPlaying = true;

        _resetHideTimer();
      }
    });
  }

  Future<void> _skip(int deltaSeconds) async {
    if (_hasCourseAudio) {
      final total = _audioDuration;

      var target = _audioPosition + Duration(seconds: deltaSeconds);

      if (target < Duration.zero) target = Duration.zero;

      if (total > Duration.zero && target > total) target = total;

      await _audioPlayer.seek(target);

      if (mounted) {
        setState(() {
          _audioPosition = target;

          if (_isCompleted && target < total) _isCompleted = false;
        });
      }
    } else {
      final total = widget.totalDuration;

      if (total <= 0) return;

      final currentSeconds = _controller.value * total;

      final targetSeconds = (currentSeconds + deltaSeconds).clamp(0.0, total);

      _controller.value = targetSeconds / total;
    }
  }

  Future<void> _seekTo(double seconds) async {
    if (_hasCourseAudio) {
      final target = Duration(milliseconds: (seconds * 1000).round());

      await _audioPlayer.seek(target);

      if (mounted) {
        setState(() {
          _audioPosition = target;

          if (_isCompleted && target < _audioDuration) _isCompleted = false;
        });
      }
    } else {
      final total = widget.totalDuration;

      if (total <= 0) return;

      setState(() {
        _controller.value = (seconds / total).clamp(0.0, 1.0);
      });
    }
  }

  String _formatDuration(double seconds) {
    final d = Duration(milliseconds: (seconds * 1000).round());

    final m = d.inMinutes.remainder(60).toString().padLeft(2, '0');

    final s = d.inSeconds.remainder(60).toString().padLeft(2, '0');

    return '$m:$s';
  }

  void _handleQuestion() {
    final question = _questionController.text.trim();

    if (question.isEmpty) return;

    // Pause du cours pour permettre l'interaction avec le professeur

    if (_isPlaying) {
      _togglePlayPause();
    }

    _questionController.clear();

    showDialog(
      context: context,

      builder: (ctx) => InteractiveQaDialog(
        courseTitle: widget.course.name.isNotEmpty
            ? widget.course.name
            : 'Ce cours',

        question: question,

        currentTimeFormatted: _formatDuration(_currentTimeSeconds),

        onResumeCourse: () {
          Navigator.of(ctx).pop();

          if (!_isPlaying) {
            _togglePlayPause();
          }
        },
      ),
    );
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.inactive) {
      if (_isPlaying) {
        _togglePlayPause();
      }
    }
  }

  void _toggleFullscreen() {
    setState(() {
      _isFullscreen = !_isFullscreen;
    });
    if (_isFullscreen) {
      SystemChrome.setPreferredOrientations([
        DeviceOrientation.landscapeLeft,
        DeviceOrientation.landscapeRight,
      ]);
      SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
    } else {
      SystemChrome.setPreferredOrientations([]);
      SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    if (_isFullscreen) {
      SystemChrome.setPreferredOrientations([]);
      SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    }
    _hideControlsTimer?.cancel();

    _questionFocusNode.dispose();

    _durationSub?.cancel();

    _positionSub?.cancel();

    _completeSub?.cancel();

    _playerStateSub?.cancel();

    _controller.dispose();

    _audioPlayer.dispose();

    _questionController.dispose();

    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final defaultDrawColor = _boardTheme.defaultDrawColor;

    return Scaffold(
      backgroundColor: const Color(0xFF0A1610),

      body: MouseRegion(
        onHover: (_) => _onUserActivity(),

        child: GestureDetector(
          behavior: HitTestBehavior.opaque,

          onTap: _toggleControls,

          child: Stack(
            fit: StackFit.expand,

            children: [
              // 1. Tableau 16:9 immersif maximisé avec letterboxing cinématique (Style YouTube)
              Center(
                child: AspectRatio(
                  aspectRatio: 16.0 / 9.0,

                  child: Container(
                    clipBehavior: Clip.antiAlias,

                    decoration: BoxDecoration(
                      color: _boardTheme.backgroundColor,

                      boxShadow: [
                        BoxShadow(
                          color: Colors.black.withValues(alpha: 0.65),

                          blurRadius: 30,

                          spreadRadius: 2,
                        ),
                      ],

                      border: Border.all(
                        color: _boardTheme.borderColor,

                        width: 1.5,
                      ),
                    ),

                    child: Stack(
                      fit: StackFit.expand,
                      children: [
                        InteractiveViewer(
                          minScale: 1.0,
                          maxScale: 4.0,
                          panEnabled: true,
                          scaleEnabled: true,
                          child: Stack(
                            fit: StackFit.expand,
                            children: [
                              // Texture d'ardoise d'école dans le tableau 16:9
                              Positioned.fill(
                                child: ChalkboardBackground(theme: _boardTheme),
                              ),
                              // Contenu géométrique et texte du cours
                              Positioned.fill(
                                child: _buildWhiteboardContent(defaultDrawColor),
                              ),
                            ],
                          ),
                        ),
                        // Overlay célébration de fin de cours (hors InteractiveViewer)
                        Positioned.fill(
                          child: CompletionOverlay(
                            isCompleted: _isCompleted,
                            formattedDuration:
                                _formatDuration(_totalTimeSeconds),
                            onReplay: _restartCourse,
                            onBack: widget.onBack,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),

              // 2. Overlay Haut : En-tête avec titre du cours en craie (flottant)
              Positioned(
                top: 0,

                left: 0,

                right: 0,

                child: SafeArea(
                  child: AnimatedOpacity(
                    opacity: _controlsVisible ? 1.0 : 0.0,

                    duration: const Duration(milliseconds: 250),

                    child: IgnorePointer(
                      ignoring: !_controlsVisible,

                      child: GestureDetector(
                        behavior: HitTestBehavior.opaque,

                        onTap: () {},

                        child: PlayerHeader(
                          title: widget.course.name,
                          boardTheme: _boardTheme,
                          onRestart: _restartCourse,
                          onThemeSelected: (theme) {
                            setState(() => _boardTheme = theme);
                          },
                        ),
                      ),
                    ),
                  ),
                ),
              ),

              // 3. Overlay Bas : Barre de contrôle flottante (flottante)
              Positioned(
                bottom: 0,

                left: 0,

                right: 0,

                child: SafeArea(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 20.0,
                      vertical: 12.0,
                    ),

                    child: Center(
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(maxWidth: 960),

                        child: AnimatedOpacity(
                          opacity: _controlsVisible ? 1.0 : 0.0,

                          duration: const Duration(milliseconds: 250),

                          child: IgnorePointer(
                            ignoring: !_controlsVisible,

                            child: GestureDetector(
                              behavior: HitTestBehavior.opaque,

                              onTap: () {},

                              child: PlayerControlBar(
                                currentTimeSeconds: _currentTimeSeconds,
                                totalTimeSeconds: _totalTimeSeconds,
                                formatDuration: _formatDuration,
                                isPlaying: _isPlaying,
                                volume: _volume,
                                showVolumeSlider: _showVolumeSlider,
                                playbackSpeed: _playbackSpeed,
                                isFullscreen: _isFullscreen,
                                questionController: _questionController,
                                questionFocusNode: _questionFocusNode,
                                onSeek: _seekTo,
                                onSkip: _skip,
                                onTogglePlayPause: _togglePlayPause,
                                onToggleVolumeSlider: () => setState(
                                  () => _showVolumeSlider = !_showVolumeSlider,
                                ),
                                onVolumeChanged: (value) {
                                  setState(() => _volume = value);
                                  _audioPlayer.setVolume(value);
                                },
                                onSpeedSelected: (speed) {
                                  setState(() => _playbackSpeed = speed);
                                  _audioPlayer.setPlaybackRate(speed);
                                },
                                onToggleFullscreen: _toggleFullscreen,
                                onSubmitQuestion: _handleQuestion,
                                onInteractionPause: () {
                                  if (_isPlaying) {
                                    _togglePlayPause();
                                  }
                                },
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _restartCourse() async {
    setState(() {
      _isCompleted = false;
      _audioPosition = Duration.zero;
    });
    if (_hasCourseAudio) {
      await _audioPlayer.seek(Duration.zero);
    }
    _seekTo(0);
    if (!_isPlaying) {
      _togglePlayPause();
    }
  }

  Widget _buildWhiteboardContent(Color defaultDrawColor) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final currentTime = _currentTimeSeconds;

        // Système de coordonnées 16:9 & typographie adaptative
        final metrics = BoardLayoutMetrics.fromDimensions(
          constraints.maxWidth,
          constraints.maxHeight,
        );
        final uniformScale = metrics.uniformScale;
        final offsetX = metrics.offsetX;
        final offsetY = metrics.offsetY;
        final scaledFontSize = metrics.scaledFontSize;
        final cursorSize = metrics.cursorSize;
        final cursorHalf = metrics.cursorHalf;

        return Stack(
          children: [
            // Couche Static
            RepaintBoundary(
              child: Stack(
                children: [
                  CustomPaint(
                    size: Size.infinite,

                    painter: BoardPainter(
                      allElements: _staticElements,

                      currentTime: currentTime,

                      defaultColor: defaultDrawColor,

                      isStatic: true,

                      showGrid: false,
                    ),
                  ),

                  // Couche graphiques
                  ..._staticElements.whereType<PlotElement>().map((element) {
                    const progress =
                        1.0; // Toujours complet pour les éléments statiques

                    final x = element.position.dx * uniformScale + offsetX;

                    final y = element.position.dy * uniformScale + offsetY;

                    final width = 80 * uniformScale;

                    final height = 80 * uniformScale;

                    return Positioned(
                      key: ValueKey(element.id),
                      left: x,

                      top: y,

                      width: width,

                      height: height,

                      child: Opacity(
                        opacity: progress.clamp(0.0, 1.0),

                        child: PlotWidget(element: element),
                      ),
                    );
                  }),

                  // Couche textes
                  ..._staticElements.whereType<TextElement>().map((element) {
                    const double progress =
                        1.0; // Toujours complet pour les éléments statiques

                    final x = element.position.dx * uniformScale + offsetX;

                    final y = element.position.dy * uniformScale + offsetY;

                    return Positioned(
                      key: ValueKey(element.id),
                      left: x,

                      top: y,

                      child: LatexWidget(
                        content: element.content,

                        fontSize: scaledFontSize,

                        color: defaultDrawColor,

                        progress: progress,
                      ),
                    );
                  }),
                ],
              ),
            ),

            // Couche Dynamic
            Stack(
              children: [
                CustomPaint(
                  size: Size.infinite,

                  painter: BoardPainter(
                    allElements: _dynamicElements,

                    currentTime: currentTime,

                    defaultColor: defaultDrawColor,

                    showGrid: false,
                  ),
                ),

                // Couche graphiques
                ..._dynamicElements.whereType<PlotElement>().map((element) {
                  final progress = _calculateProgress(element, currentTime);

                  if (progress <= 0.0) return const SizedBox.shrink();

                  final x = element.position.dx * uniformScale + offsetX;

                  final y = element.position.dy * uniformScale + offsetY;

                  final width = 80 * uniformScale;

                  final height = 80 * uniformScale;

                  return Positioned(
                    key: ValueKey(element.id),
                    left: x,

                    top: y,

                    width: width,

                    height: height,

                    child: Opacity(
                      opacity: progress.clamp(0.0, 1.0),

                      child: PlotWidget(element: element),
                    ),
                  );
                }),

                // Couche textes
                ..._dynamicElements.whereType<TextElement>().map((element) {
                  final progress = _calculateProgress(element, currentTime);

                  if (progress <= 0.0) return const SizedBox.shrink();

                  final x = element.position.dx * uniformScale + offsetX;

                  final y = element.position.dy * uniformScale + offsetY;

                  return Positioned(
                    key: ValueKey(element.id),
                    left: x,

                    top: y,

                    child: LatexWidget(
                      content: element.content,

                      fontSize: scaledFontSize,

                      color: defaultDrawColor,

                      progress: progress,
                    ),
                  );
                }),

                // Couche curseur
                ..._dynamicElements.whereType<MouseEvent>().map((element) {
                  final progress = _calculateProgress(element, currentTime);

                  if (progress <= 0.0 || progress > 1.0) {
                    return const SizedBox.shrink();
                  }

                  final currentPosition = _getPositionOnPath(
                    element.points,

                    progress,
                  );

                  if (currentPosition == null) return const SizedBox.shrink();

                  final x = currentPosition.dx * uniformScale + offsetX;

                  final y = currentPosition.dy * uniformScale + offsetY;

                  return Positioned(
                    key: ValueKey(element.id),
                    left: x - cursorHalf,

                    top: y - cursorHalf,

                    child: Icon(
                      Icons.circle,

                      color: const Color(0xFFFA89A4),

                      size: cursorSize,
                    ),
                  );
                }),
              ],
            ),
          ],
        );
      },
    );
  }

  double _calculateProgress(HyperElement element, double currentTime) {
    if (currentTime < element.startTime) return 0.0;

    if (element.duration <= 0) {
      return 1.0;
    }

    final elapsed = currentTime - element.startTime;

    return (elapsed / element.duration).clamp(0.0, 1.0);
  }

  Offset? _getPositionOnPath(List<Offset> points, double progress) {
    if (points.isEmpty) return null;

    if (points.length == 1) return points.first;

    double totalLength = 0;

    List<double> segmentLengths = [];

    for (int i = 0; i < points.length - 1; i++) {
      final segmentLength = (points[i + 1] - points[i]).distance;

      segmentLengths.add(segmentLength);

      totalLength += segmentLength;
    }

    if (totalLength == 0) return points.first;

    final targetLength = totalLength * progress;

    double currentLength = 0;

    for (int i = 0; i < segmentLengths.length; i++) {
      if (currentLength + segmentLengths[i] >= targetLength) {
        final segmentProgress =
            (targetLength - currentLength) / segmentLengths[i];

        return Offset.lerp(points[i], points[i + 1], segmentProgress)!;
      }

      currentLength += segmentLengths[i];
    }

    return points.last;
  }

}
