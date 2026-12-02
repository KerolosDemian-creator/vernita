import 'package:flutter/material.dart';
import 'package:vernita/core/theme/app_colors.dart';
import '../../widgets/profile_scaffold.dart';
import '../../widgets/section_label.dart';
import 'widgets/edit_profile_sheet.dart';
import 'widgets/editable_info_card.dart';
import 'widgets/profile_avatar_header.dart';
import 'widgets/profile_user_builder.dart';

/// Screen 2: Profile details (opened from Settings > Personal Information).
/// Uses the same app-wide ProfileCubit as the Profile tab, so a change made
/// here shows up there immediately.
class PersonalInfoScreen extends StatelessWidget {
  const PersonalInfoScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return ProfileScaffold(
      title: 'Profile',
      child: ProfileUserBuilder(
        builder: (context, user) => Column(
          children: [
            ProfileAvatarHeader(
              user: user,
              showEmail: false,
              showCamera: true, // TODO: pick a new photo
            ),
            SectionLabel(
              'Personal Information',
              // The pencil opens the full Edit Profile sheet.
              trailing: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: () => showEditProfileSheet(context, user: user),
                child: Padding(
                  padding: const EdgeInsets.all(6),
                  child: const Icon(
                    Icons.edit_outlined,
                    size: 18,
                    color: AppColors.lightPeachText,
                  ),
                ),
              ),
            ),
            EditableInfoCard(user: user),
          ],
        ),
      ),
    );
  }
}
