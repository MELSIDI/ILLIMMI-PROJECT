import 'package:flutter/material.dart';

import '../board_painter/board_layout_metrics.dart';
import '../board_painter/board_painter.dart';
import '../board_writter/latex_widget.dart';
import '../models/basic_elements/mouse_event_element.dart';
import '../models/basic_elements/text_element.dart';
import '../models/hyper_element.dart';
import '../theme/board_theme.dart';
import '../widgets/chalkboard_frame.dart';

/// Reproduit, pour un instant de capture figé, la composition statique de
/// `CoursePlayer._buildWhiteboardContent` (illimmi_app/lib/player/course_player.dart)
/// — mêmes couches (BoardPainter pour les formes, LatexWidget positionné pour
/// le texte, icône pour le curseur souris), sans `AnimationController` : tous
/// les éléments sont déjà dans leur état final (voir "Décisions" dans
/// world-model-visual-feedback.md — une capture montre le tableau réglé, pas
/// une frame d'animation).
///
/// `PlotElement` n'apparaît jamais dans [elements] : le contrat JSON envoyé
/// par `generation-orchestrator` ne le sérialise pas (rendu webview hors
/// scope de cette vérification visuelle).
Widget buildCaptureWidget({
  required List<HyperElement> elements,
  required double renderWidth,
  required double renderHeight,
  required Key repaintBoundaryKey,
  BoardTheme theme = BoardTheme.green,
  Color? defaultDrawColor,
}) {
  final effectiveTheme = theme;
  final effectiveDrawColor =
      defaultDrawColor ?? effectiveTheme.defaultDrawColor;

  final metrics = BoardLayoutMetrics.fromDimensions(renderWidth, renderHeight);

  final textWidgets = elements.whereType<TextElement>().map((element) {
    final pos = metrics.projectPoint(element.position);
    return Positioned(
      left: pos.dx,
      top: pos.dy,
      child: LatexWidget(
        content: element.content,
        fontSize: metrics.scaledFontSize,
        color: effectiveDrawColor,
        progress: 1.0,
      ),
    );
  });

  final mouseWidgets = elements
      .whereType<MouseEvent>()
      .where((e) => e.points.isNotEmpty)
      .map((element) {
        final pos = metrics.projectPoint(element.points.last);
        return Positioned(
          left: pos.dx - metrics.cursorHalf,
          top: pos.dy - metrics.cursorHalf,
          child: Icon(
            Icons.circle,
            color: Colors.redAccent,
            size: metrics.cursorSize,
          ),
        );
      });

  return MaterialApp(
    debugShowCheckedModeBanner: false,
    home: Material(
      child: RepaintBoundary(
        key: repaintBoundaryKey,
        child: SizedBox(
          width: renderWidth,
          height: renderHeight,
          child: Container(
            color: effectiveTheme.backgroundColor,
            child: Stack(
              fit: StackFit.expand,
              children: [
                Positioned.fill(
                  child: ChalkboardBackground(theme: effectiveTheme),
                ),
                Positioned.fill(
                  child: CustomPaint(
                    size: Size(renderWidth, renderHeight),
                    painter: BoardPainter(
                      allElements: elements,
                      currentTime: 0,
                      defaultColor: effectiveDrawColor,
                      isStatic: true,
                    ),
                  ),
                ),
                ...textWidgets,
                ...mouseWidgets,
              ],
            ),
          ),
        ),
      ),
    ),
  );
}
