import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../services/corpus_service.dart';
import '../state/session_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/chalkboard_frame.dart';
import '../widgets/main_content_area.dart';
import '../widgets/sidebar.dart';

/// Point d'entrée visuel de l'app ILLIMMI :
/// Encadré dans le tableau vert d'école (ChalkboardFrame) avec sa texture
/// ardoise, cadre bois et craies, intégrant la sidebar escamotable et
/// la zone de contenu principale.
class AppShell extends StatefulWidget {
  final SessionController sessionController;

  const AppShell({super.key, required this.sessionController});

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  final _contentKey = GlobalKey<MainContentAreaState>();
  final _sidebarKey = GlobalKey<SidebarState>();
  final _courseActive = ValueNotifier<bool>(false);
  final _corpusService = CorpusService();

  @override
  void dispose() {
    _courseActive.dispose();
    super.dispose();
  }

  void _handleBackPress(bool didPop, Object? result) {
    if (didPop) return;
    if (_sidebarKey.currentState?.isMenuOpen == true) {
      _sidebarKey.currentState?.closeMenu();
    } else if (_courseActive.value) {
      _contentKey.currentState?.newCourse();
    } else {
      SystemNavigator.pop();
    }
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: _handleBackPress,
      child: Scaffold(
        backgroundColor: AppTheme.chalkboardGreenDeep,
        body: ChalkboardFrame(
          child: Stack(
            children: [
              MainContentArea(
                key: _contentKey,
                sessionController: widget.sessionController,
                courseActive: _courseActive,
                corpusService: _corpusService,
              ),
              Positioned.fill(
                child: Sidebar(
                  key: _sidebarKey,
                  sessionController: widget.sessionController,
                  onNewCourse: () => _contentKey.currentState?.newCourse(),
                  onSelectHistory: (entry) =>
                      _contentKey.currentState?.loadFromHistory(entry),
                  onSelectCorpusCourse: (course) =>
                      _contentKey.currentState?.loadCorpusCourse(course),
                  courseActive: _courseActive,
                  corpusService: _corpusService,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
