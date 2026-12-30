import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';
import '../../api/plot_api_client.dart';
import '../../models/basic_elements/plot_element.dart';

class PlotWidget extends StatefulWidget {
  final PlotElement element;
  const PlotWidget({super.key, required this.element});
  @override
  State<PlotWidget> createState() => _PlotWidgetState();
}

class _PlotWidgetState extends State<PlotWidget> {
  WebViewController? _controller;
  bool _isLoading = true;
  String? _errorMessage;
  int _requestId = 0;

  @override
  void initState() {
    super.initState();
    _generateAndLoadPlot();
  }

  @override
  void didUpdateWidget(covariant PlotWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.element.code != widget.element.code) {
      setState(() {
        _isLoading = true;
        _errorMessage = null;
      });
      _generateAndLoadPlot();
    }
  }

  void _generateAndLoadPlot() async {
    final requestId = ++_requestId;
    try {
      final html = await PlotApiClient.fetchInteractivePlotHtml(
        widget.element.code,
      );
      if (!mounted || requestId != _requestId) return;
      _controller = WebViewController()
        ..setJavaScriptMode(JavaScriptMode.unrestricted)
        ..setBackgroundColor(const Color(0x00000000))
        ..setNavigationDelegate(
          NavigationDelegate(
            onNavigationRequest: (NavigationRequest request) {
              final uri = Uri.tryParse(request.url);
              if (uri == null) return NavigationDecision.prevent;
              if (request.url == 'about:blank' ||
                  uri.scheme == 'data' ||
                  ((uri.scheme == 'http' || uri.scheme == 'https') &&
                      (uri.host == 'localhost' || uri.host == '127.0.0.1'))) {
                return NavigationDecision.navigate;
              }
              return NavigationDecision.prevent;
            },
          ),
        )
        ..loadHtmlString(html);
      if (mounted) setState(() => _isLoading = false);
    } on PlotApiException catch (e) {
      if (mounted) {
        setState(() => _errorMessage = "Erreur du serveur: ${e.statusCode}");
      }
    } catch (e) {
      if (mounted) {
        setState(
          () => _errorMessage = "Connexion impossible au serveur Python.",
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_errorMessage != null) {
      return Center(
        child: Text(_errorMessage!, style: const TextStyle(color: Colors.red)),
      );
    }
    if (_isLoading || _controller == null) {
      return const Center(child: CircularProgressIndicator());
    }
    return WebViewWidget(controller: _controller!);
  }
}
