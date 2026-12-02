import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:flutter_screenutil_plus/flutter_screenutil_plus.dart';
import 'package:vernita/core/di/dependency_injection.dart';
import 'package:vernita/core/theme/app_text_styles.dart';
import 'package:vernita/features/authentication/logic/auth_rules.dart';
import 'package:vernita/features/profile/security/logic/change_password_cubit.dart';
import 'package:vernita/features/profile/security/logic/change_password_state.dart';
import '../../../widgets/profile_gradient_button.dart';
import '../../../widgets/section_card.dart';
import '../../../widgets/section_label.dart';
import 'password_row.dart';

/// "CHANGE PASSWORD" card with 3 fields + Update Password button.
/// Saving calls PUT /api/v1/users/me/password through [ChangePasswordCubit].
class ChangePasswordSection extends StatelessWidget {
  const ChangePasswordSection({super.key});

  @override
  Widget build(BuildContext context) {
    return BlocProvider(
      create: (_) => getIt<ChangePasswordCubit>(),
      child: const _ChangePasswordForm(),
    );
  }
}

class _ChangePasswordForm extends StatefulWidget {
  const _ChangePasswordForm();

  @override
  State<_ChangePasswordForm> createState() => _ChangePasswordFormState();
}

class _ChangePasswordFormState extends State<_ChangePasswordForm> {
  /// The backend hashes with bcrypt, which only uses the first 72 bytes.
  static const _maxLength = 72;

  final _currentController = TextEditingController();
  final _newController = TextEditingController();
  final _confirmController = TextEditingController();

  bool _obscureCurrent = true;
  bool _obscureNew = true;
  bool _obscureConfirm = true;

  String? _currentError;
  String? _newError;
  String? _confirmError;

  @override
  void dispose() {
    _currentController.dispose();
    _newController.dispose();
    _confirmController.dispose();
    super.dispose();
  }

  /// Returns true when every field is fine; otherwise shows the errors.
  bool _validate() {
    final current = _currentController.text;
    final next = _newController.text;
    final confirm = _confirmController.text;

    String? newError = AuthRules.password(next);
    if (newError == null && next.length > _maxLength) {
      newError = 'Password must be $_maxLength characters or fewer';
    }
    if (newError == null && next == current) {
      newError = 'New password must be different from the current one';
    }

    setState(() {
      _currentError = current.isEmpty
          ? 'Please enter your current password'
          : null;
      _newError = newError;
      _confirmError = AuthRules.confirmPassword(confirm, next);
    });

    return _currentError == null && _newError == null && _confirmError == null;
  }

  void _submit() {
    FocusScope.of(context).unfocus();
    if (!_validate()) return;

    context.read<ChangePasswordCubit>().changePassword(
      currentPassword: _currentController.text,
      newPassword: _newController.text,
    );
  }

  void _clearFields() {
    _currentController.clear();
    _newController.clear();
    _confirmController.clear();
  }

  @override
  Widget build(BuildContext context) {
    return BlocConsumer<ChangePasswordCubit, ChangePasswordState>(
      listenWhen: (previous, current) => previous.status != current.status,
      listener: (context, state) {
        if (state.status == ChangePasswordStatus.success) {
          _clearFields();
          ScaffoldMessenger.of(context)
            ..hideCurrentSnackBar()
            ..showSnackBar(const SnackBar(content: Text('Password updated')));
        }
      },
      builder: (context, state) {
        final isLoading = state.status == ChangePasswordStatus.loading;
        final serverError = state.status == ChangePasswordStatus.failure
            ? state.message
            : null;

        return Column(
          children: [
            const SectionLabel('Change Password'),
            SectionCard(
              children: [
                PasswordRow(
                  icon: Icons.lock_outline_rounded,
                  label: 'Current Password',
                  controller: _currentController,
                  obscure: _obscureCurrent,
                  enabled: !isLoading,
                  errorText: _currentError,
                  onChanged: () {
                    if (_currentError != null) {
                      setState(() => _currentError = null);
                    }
                  },
                  onToggle: () =>
                      setState(() => _obscureCurrent = !_obscureCurrent),
                ),
                PasswordRow(
                  icon: Icons.vpn_key_outlined,
                  label: 'New Password',
                  controller: _newController,
                  obscure: _obscureNew,
                  enabled: !isLoading,
                  errorText: _newError,
                  onChanged: () {
                    if (_newError != null) setState(() => _newError = null);
                  },
                  onToggle: () => setState(() => _obscureNew = !_obscureNew),
                ),
                PasswordRow(
                  icon: Icons.shield_outlined,
                  label: 'Confirm New Password',
                  controller: _confirmController,
                  obscure: _obscureConfirm,
                  enabled: !isLoading,
                  errorText: _confirmError,
                  onChanged: () {
                    if (_confirmError != null) {
                      setState(() => _confirmError = null);
                    }
                  },
                  onToggle: () =>
                      setState(() => _obscureConfirm = !_obscureConfirm),
                ),
                if (serverError != null)
                  Padding(
                    padding: EdgeInsets.fromLTRB(14.w, 4.h, 14.w, 8.h),
                    child: Text(
                      serverError,
                      style: AppTextStyles.font11DangerPoppins600W,
                    ),
                  ),
                Padding(
                  padding: EdgeInsets.fromLTRB(14.w, 6.h, 14.w, 14.h),
                  child: ProfileGradientButton(
                    label: isLoading ? 'Updating...' : 'Update Password',
                    onPressed: isLoading ? null : _submit,
                  ),
                ),
              ],
            ),
          ],
        );
      },
    );
  }
}
