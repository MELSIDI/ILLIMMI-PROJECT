import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../state/session_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/illimmi_logo.dart';

/// Modal d'authentification style Tableau Vert (Chalkboard)
class AuthDialog extends StatefulWidget {
  final SessionController sessionController;

  const AuthDialog({super.key, required this.sessionController});

  @override
  State<AuthDialog> createState() => _AuthDialogState();
}

class _AuthDialogState extends State<AuthDialog> {
  bool _isSignup = false;
  final _emailController = TextEditingController();
  final _passwordController = TextEditingController();
  bool _loading = false;
  bool _obscurePassword = true;
  String? _error;

  Future<void> _submit() async {
    final email = _emailController.text.trim();
    final password = _passwordController.text;
    if (email.isEmpty || !email.contains('@')) {
      setState(() => _error = 'Veuillez saisir une adresse email valide.');
      return;
    }
    if (password.isEmpty) {
      setState(() => _error = 'Veuillez saisir votre mot de passe.');
      return;
    }

    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      if (_isSignup) {
        await widget.sessionController.signup(email, password);
      } else {
        await widget.sessionController.login(email, password);
      }
      if (!mounted) return;
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  void dispose() {
    _emailController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < 600;

    return Dialog(
      insetPadding: isMobile
          ? const EdgeInsets.symmetric(horizontal: 16, vertical: 24)
          : const EdgeInsets.symmetric(horizontal: 40, vertical: 24),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(28),
        side: const BorderSide(color: Color(0x66FFFFFF), width: 1.2),
      ),
      backgroundColor: const Color(0xFF162D22),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 400),
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(Spacing.xl),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  IllimmiChalkIcon(size: 24),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Text(
                      _isSignup
                          ? 'Créer un compte ILLIMMI'
                          : 'Connexion à ILLIMMI',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        color: AppTheme.chalkWhite,
                        fontWeight: FontWeight.bold,
                        fontSize: 20,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: Spacing.lg),
              SegmentedButton<bool>(
                segments: const [
                  ButtonSegment(value: false, label: Text('Connexion')),
                  ButtonSegment(value: true, label: Text('Inscription')),
                ],
                selected: {_isSignup},
                onSelectionChanged: (s) => setState(() => _isSignup = s.first),
                style: SegmentedButton.styleFrom(
                  selectedBackgroundColor: AppTheme.chalkBlue,
                  selectedForegroundColor: AppTheme.chalkboardGreenDeep,
                  foregroundColor: AppTheme.chalkDust,
                  side: const BorderSide(color: Color(0x4DFFFFFF)),
                ),
              ),
              const SizedBox(height: Spacing.lg),
              AutofillGroup(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    TextField(
                      controller: _emailController,
                      style: const TextStyle(color: AppTheme.chalkWhite),
                      decoration: const InputDecoration(
                        labelText: 'Adresse Email',
                        labelStyle: TextStyle(color: AppTheme.chalkDust),
                        prefixIcon: Icon(
                          Icons.email_outlined,
                          color: AppTheme.chalkDust,
                        ),
                      ),
                      keyboardType: TextInputType.emailAddress,
                      textInputAction: TextInputAction.next,
                      autofillHints: const [AutofillHints.email],
                    ),
                    const SizedBox(height: Spacing.md),
                    TextField(
                      controller: _passwordController,
                      style: const TextStyle(color: AppTheme.chalkWhite),
                      decoration: InputDecoration(
                        labelText: 'Mot de passe',
                        labelStyle: const TextStyle(color: AppTheme.chalkDust),
                        prefixIcon: const Icon(
                          Icons.lock_outline,
                          color: AppTheme.chalkDust,
                        ),
                        suffixIcon: IconButton(
                          icon: Icon(
                            _obscurePassword
                                ? Icons.visibility
                                : Icons.visibility_off,
                            color: AppTheme.chalkDust,
                          ),
                          onPressed: () => setState(
                            () => _obscurePassword = !_obscurePassword,
                          ),
                        ),
                      ),
                      obscureText: _obscurePassword,
                      textInputAction: TextInputAction.done,
                      autofillHints: const [AutofillHints.password],
                      onSubmitted: (_) => _submit(),
                    ),
                  ],
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: Spacing.md),
                Container(
                  padding: const EdgeInsets.all(Spacing.sm),
                  decoration: BoxDecoration(
                    color: AppTheme.chalkPink.withValues(alpha: 0.15),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: AppTheme.chalkPink.withValues(alpha: 0.5),
                    ),
                  ),
                  child: Text(
                    _error!,
                    style: const TextStyle(
                      color: AppTheme.chalkPink,
                      fontSize: 13,
                    ),
                    textAlign: TextAlign.center,
                  ),
                ),
              ],
              if (kDebugMode) ...[
                const SizedBox(height: Spacing.sm),
                OutlinedButton.icon(
                  onPressed: _loading
                      ? null
                      : () async {
                          setState(() => _loading = true);
                          try {
                            const devEmail = String.fromEnvironment(
                              'DEV_LOGIN_EMAIL',
                            );
                            const devPassword = String.fromEnvironment(
                              'DEV_LOGIN_PASSWORD',
                            );
                            final email =
                                _emailController.text.trim().isNotEmpty
                                ? _emailController.text.trim()
                                : devEmail;
                            final password = _passwordController.text.isNotEmpty
                                ? _passwordController.text
                                : devPassword;
                            await widget.sessionController.loginAsDev(
                              email: email,
                              password: password,
                            );
                            if (!context.mounted) return;
                            Navigator.of(context).pop();
                          } catch (e) {
                            if (!mounted) return;
                            setState(() => _error = e.toString());
                          } finally {
                            if (mounted) setState(() => _loading = false);
                          }
                        },
                  icon: const Icon(
                    Icons.science_rounded,
                    color: AppTheme.chalkCyan,
                    size: 18,
                  ),
                  label: const Text(
                    'Connexion Ingénieur IA / Dev (Corpus)',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: AppTheme.chalkCyan,
                      fontSize: 13,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  style: OutlinedButton.styleFrom(
                    side: BorderSide(
                      color: AppTheme.chalkCyan.withValues(alpha: 0.4),
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(20),
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 10),
                  ),
                ),
              ],
              const SizedBox(height: Spacing.md),
              Wrap(
                alignment: WrapAlignment.end,
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: Spacing.sm,
                runSpacing: Spacing.xs,
                children: [
                  TextButton(
                    onPressed: () => Navigator.of(context).pop(),
                    child: const Text(
                      'Annuler',
                      style: TextStyle(color: AppTheme.chalkDust),
                    ),
                  ),
                  Container(
                    decoration: BoxDecoration(
                      borderRadius: BorderRadius.circular(24),
                      gradient: AppTheme.chalkGradient,
                      boxShadow: [
                        BoxShadow(
                          color: Colors.black.withValues(alpha: 0.3),
                          blurRadius: 8,
                          offset: const Offset(0, 3),
                        ),
                      ],
                    ),
                    child: ElevatedButton(
                      onPressed: _loading ? null : _submit,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.transparent,
                        shadowColor: Colors.transparent,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(24),
                        ),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 24,
                          vertical: 12,
                        ),
                      ),
                      child: _loading
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: Colors.black87,
                              ),
                            )
                          : Text(
                              _isSignup ? 'S\'inscrire' : 'Se connecter',
                              style: const TextStyle(
                                color: Colors.black87,
                                fontWeight: FontWeight.bold,
                              ),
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
