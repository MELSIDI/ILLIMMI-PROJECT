import 'package:flutter/material.dart';

/// Shared 16:9 reference coordinate system and projection metrics for both
/// [CoursePlayer] and the headless [buildCaptureWidget] harness.
class BoardLayoutMetrics {
  static const double aspectRatio = 16.0 / 9.0;
  static const double referenceWidth = 100.0 * aspectRatio;
  static const double referenceHeight = 100.0;

  final double width;
  final double height;
  final double uniformScale;
  final double offsetX;
  final double offsetY;
  final double scaledFontSize;
  final double cursorSize;
  final double cursorHalf;

  BoardLayoutMetrics._({
    required this.width,
    required this.height,
    required this.uniformScale,
    required this.offsetX,
    required this.offsetY,
    required this.scaledFontSize,
    required this.cursorSize,
    required this.cursorHalf,
  });

  factory BoardLayoutMetrics.fromSize(Size size) {
    return BoardLayoutMetrics.fromDimensions(size.width, size.height);
  }

  factory BoardLayoutMetrics.fromDimensions(double width, double height) {
    final scaleX = width / referenceWidth;
    final scaleY = height / referenceHeight;
    final uniformScale = scaleX < scaleY ? scaleX : scaleY;
    final offsetX = (width - referenceWidth * uniformScale) / 2;
    final offsetY = (height - referenceHeight * uniformScale) / 2;
    final scaledFontSize = (uniformScale * 3.333).clamp(9.0, 72.0);
    final cursorSize = (24.0 * (uniformScale / 7.2)).clamp(12.0, 48.0);
    final cursorHalf = cursorSize / 2;

    return BoardLayoutMetrics._(
      width: width,
      height: height,
      uniformScale: uniformScale,
      offsetX: offsetX,
      offsetY: offsetY,
      scaledFontSize: scaledFontSize,
      cursorSize: cursorSize,
      cursorHalf: cursorHalf,
    );
  }

  Offset projectPoint(Offset point) {
    return Offset(
      point.dx * uniformScale + offsetX,
      point.dy * uniformScale + offsetY,
    );
  }
}
