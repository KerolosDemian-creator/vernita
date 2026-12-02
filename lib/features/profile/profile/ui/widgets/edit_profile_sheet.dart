import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:flutter_screenutil_plus/flutter_screenutil_plus.dart';
import 'package:vernita/core/theme/app_colors.dart';
import 'package:vernita/core/theme/app_text_styles.dart';
import 'package:vernita/core/widgets/app_gradient_button.dart';
import 'package:vernita/features/profile/profile/data/models/user_model.dart';
import 'package:vernita/features/profile/profile/logic/profile_cubit.dart';
import 'package:vernita/features/profile/profile/logic/profile_field.dart';
import 'package:vernita/features/profile/profile/logic/profile_state.dart';

/// Bottom sheet that edits the whole profile at once (opened by the pencil).
/// Saving sends one PUT /api/v1/users/me through [ProfileCubit]; the sheet
/// closes only when the server accepted the change.
Future<void> showEditProfileSheet(
  BuildContext context, {
  required UserModel user,
}) {
  final profileCubit = context.read<ProfileCubit>()..resetUpdateStatus();
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.warmCream,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(28.r)),
    ),
    builder: (_) => BlocProvider.value(
      value: profileCubit,
      child: _EditProfileSheet(user: user),
    ),
  );
}

class _EditProfileSheet extends StatefulWidget {
  const _EditProfileSheet({required this.user});

  final UserModel user;

  @override
  State<_EditProfileSheet> createState() => _EditProfileSheetState();
}

class _EditProfileSheetState extends State<_EditProfileSheet> {
  /// The fields the user can edit, in the order they are shown.
  static const _fields = [
    ProfileField.fullName,
    ProfileField.specialization,
    ProfileField.phone,
    ProfileField.careerTarget,
  ];

  late final Map<ProfileField, TextEditingController> _controllers = {
    for (final field in _fields)
      field: TextEditingController(text: field.read(widget.user)),
  };

  final Map<ProfileField, String?> _errors = {};

  @override
  void dispose() {
    for (final controller in _controllers.values) {
      controller.dispose();
    }
    super.dispose();
  }

  String _value(ProfileField field) => _controllers[field]!.text.trim();

  /// True when at least one field is different from what the user has now.
  bool get _hasChanges =>
      _fields.any((field) => _value(field) != field.read(widget.user));

  void _save() {
    FocusScope.of(context).unfocus();

    _errors.clear();
    for (final field in _fields) {
      final error = field.validate(_value(field));
      if (error != null) _errors[field] = error;
    }
    if (_errors.isNotEmpty) {
      setState(() {});
      return;
    }

    context.read<ProfileCubit>().updateProfile(
      fullName: _value(ProfileField.fullName),
      phone: _value(ProfileField.phone),
      specialization: _value(ProfileField.specialization),
      careerTarget: _value(ProfileField.careerTarget),
    );
  }

  @override
  Widget build(BuildContext context) {
    return BlocConsumer<ProfileCubit, ProfileState>(
      listenWhen: (previous, current) =>
          previous.updateStatus != current.updateStatus,
      listener: (context, state) {
        if (state.updateStatus == ProfileUpdateStatus.success) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Profile updated')),
          );
          Navigator.pop(context);
        }
      },
      builder: (context, state) {
        final isSaving = state.updateStatus == ProfileUpdateStatus.saving;
        final serverError = state.updateStatus == ProfileUpdateStatus.failure
            ? state.errorMessage
            : null;

        return SingleChildScrollView(
          padding: EdgeInsets.fromLTRB(
            20.w,
            20.h,
            20.w,
            20.h + MediaQuery.of(context).viewInsets.bottom,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('Edit Profile', style: AppTextStyles.font16BrownPoppins600W),
              SizedBox(height: 16.h),
              for (final field in _fields) ...[
                _FieldLabel(field.label),
                _ProfileTextField(
                  controller: _controllers[field]!,
                  field: field,
                  enabled: !isSaving,
                  errorText: _errors[field],
                  onChanged: () => setState(() => _errors.remove(field)),
                ),
                SizedBox(height: 12.h),
              ],
              // The email can't be changed (the backend has no field for it).
              const _FieldLabel('Email Address'),
              Opacity(
                opacity: 0.6,
                child: _ReadOnlyField(value: widget.user.email),
              ),
              if (serverError != null) ...[
                SizedBox(height: 12.h),
                Text(
                  serverError,
                  style: AppTextStyles.font12GreyPoppins400W.copyWith(
                    color: AppColors.wrongAlert,
                  ),
                ),
              ],
              SizedBox(height: 20.h),
              AppGradientButton(
                label: isSaving ? 'Saving...' : 'Save changes',
                onPressed: (isSaving || !_hasChanges) ? null : _save,
              ),
            ],
          ),
        );
      },
    );
  }
}

class _FieldLabel extends StatelessWidget {
  const _FieldLabel(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.only(left: 4.w, bottom: 6.h),
      child: Text(text, style: AppTextStyles.font12BrownPoppins600W),
    );
  }
}

InputDecoration _decoration({String? errorText}) => InputDecoration(
  counterText: '',
  filled: true,
  fillColor: AppColors.fieldFill,
  errorText: errorText,
  contentPadding: EdgeInsets.symmetric(horizontal: 16.w, vertical: 14.h),
  border: OutlineInputBorder(
    borderRadius: BorderRadius.circular(16.r),
    borderSide: BorderSide.none,
  ),
);

class _ProfileTextField extends StatelessWidget {
  const _ProfileTextField({
    required this.controller,
    required this.field,
    required this.enabled,
    required this.onChanged,
    this.errorText,
  });

  final TextEditingController controller;
  final ProfileField field;
  final bool enabled;
  final VoidCallback onChanged;
  final String? errorText;

  @override
  Widget build(BuildContext context) {
    return TextField(
      controller: controller,
      enabled: enabled,
      maxLength: field.maxLength,
      keyboardType: field.keyboard,
      textInputAction: TextInputAction.next,
      cursorColor: AppColors.lightPeachText,
      style: AppTextStyles.font13BrownPoppins600W,
      onChanged: (_) => onChanged(),
      decoration: _decoration(errorText: errorText),
    );
  }
}

class _ReadOnlyField extends StatelessWidget {
  const _ReadOnlyField({required this.value});

  final String value;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: EdgeInsets.symmetric(horizontal: 16.w, vertical: 15.h),
      decoration: BoxDecoration(
        color: AppColors.fieldFill,
        borderRadius: BorderRadius.circular(16.r),
      ),
      child: Text(value, style: AppTextStyles.font13BrownPoppins600W),
    );
  }
}
