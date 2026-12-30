import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:illimmi_app/screens/app_shell.dart';
import 'package:illimmi_app/screens/auth_dialog.dart';
import 'package:illimmi_app/state/session_controller.dart';
import 'package:illimmi_app/theme/app_theme.dart';
import 'package:illimmi_app/widgets/generation_progress_view.dart';

void main() {
  const phonePortrait = Size(360, 800);
  const phoneLandscape = Size(800, 360);

  Future<void> pumpAtSize(WidgetTester tester, Size size, Widget child) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(MaterialApp(theme: AppTheme.dark(), home: child));
    await tester.pump();
    expect(tester.takeException(), isNull);
  }

  group('Responsive mobile/Android tests', () {
    testWidgets(
      'AppShell renders without overflow in phone portrait (360x800)',
      (tester) async {
        await pumpAtSize(
          tester,
          phonePortrait,
          AppShell(sessionController: SessionController()),
        );
        expect(find.byType(AppShell), findsOneWidget);
      },
    );

    testWidgets(
      'AppShell renders without overflow in phone landscape (800x360)',
      (tester) async {
        await pumpAtSize(
          tester,
          phoneLandscape,
          AppShell(sessionController: SessionController()),
        );
        expect(find.byType(AppShell), findsOneWidget);
      },
    );

    testWidgets(
      'AuthDialog renders without overflow in phone portrait (360x800)',
      (tester) async {
        await pumpAtSize(
          tester,
          phonePortrait,
          Scaffold(body: AuthDialog(sessionController: SessionController())),
        );
        expect(find.byType(AuthDialog), findsOneWidget);
      },
    );

    testWidgets(
      'AuthDialog renders without overflow in phone landscape (800x360)',
      (tester) async {
        await pumpAtSize(
          tester,
          phoneLandscape,
          Scaffold(body: AuthDialog(sessionController: SessionController())),
        );
        expect(find.byType(AuthDialog), findsOneWidget);
      },
    );

    testWidgets(
      'GenerationProgressView renders without overflow with long statusText on 360x800',
      (tester) async {
        const longStatus =
            'Génération du cours en cours avec vérification visuelle avancée...';
        await pumpAtSize(
          tester,
          phonePortrait,
          const Scaffold(
            body: GenerationProgressView(
              progress: 0.45,
              statusText: longStatus,
            ),
          ),
        );
        expect(find.byType(GenerationProgressView), findsOneWidget);
        expect(find.text(longStatus), findsOneWidget);
      },
    );
  });
}
