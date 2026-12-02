import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:vernita/features/profile/profile/data/models/update_profile_request_model.dart';
import 'package:vernita/features/profile/profile/data/models/user_model.dart';
import 'package:vernita/features/profile/profile/data/repo/profile_repo.dart';
import 'package:vernita/features/profile/profile/logic/profile_field.dart';
import 'package:vernita/features/profile/profile/logic/profile_state.dart';

/// User data shared by Home, Profile and Personal Info, so all three always
/// show the same user.
class ProfileCubit extends Cubit<ProfileState> {
  final ProfileRepo profileRepo;

  ProfileCubit(this.profileRepo) : super(const ProfileState());

  /// Loads the profile only when it is not already loading or loaded.
  ///
  /// Home and Profile share this cubit, so either screen can ask for the data
  /// without sending a duplicate GET /users/me request.
  Future<void> ensureLoaded() async {
    if (state.status == ProfileStatus.loading || state.user != null) return;
    await load();
  }

  /// GET /users/me
  Future<void> load() async {
    // Fresh state (no user) so we never flash the previous user's data.
    emit(const ProfileState(status: ProfileStatus.loading));

    final result = await profileRepo.getProfile();

    result.fold(
      (failure) => emit(
        ProfileState(
          status: ProfileStatus.failure,
          errorMessage: failure.apiErrorModel.displayMessage,
        ),
      ),
      (user) => emit(ProfileState(status: ProfileStatus.loaded, user: user)),
    );
  }

  /// Clears the last save result, so an old error / success doesn't show up
  /// the next time the edit sheet is opened.
  void resetUpdateStatus() {
    if (state.updateStatus == ProfileUpdateStatus.idle) return;
    emit(state.copyWith(updateStatus: ProfileUpdateStatus.idle));
  }

  /// PUT /users/me  (changes one field, sends the whole profile).
  Future<void> updateField(ProfileField field, String value) async {
    final current = state.user;
    if (current == null) return;
    await _save(field.write(current, value));
  }

  /// PUT /users/me  (changes several fields at once: the Edit Profile sheet).
  Future<void> updateProfile({
    required String fullName,
    required String phone,
    required String specialization,
    required String careerTarget,
  }) async {
    final current = state.user;
    if (current == null) return;
    await _save(
      current.copyWith(
        fullName: fullName,
        phone: phone,
        specialization: specialization,
        careerTarget: careerTarget,
      ),
    );
  }

  Future<void> _save(UserModel updatedUser) async {
    emit(state.copyWith(updateStatus: ProfileUpdateStatus.saving));

    final request = UpdateProfileRequestModel.fromUser(updatedUser);
    final result = await profileRepo.updateProfile(request);

    // The screen may have been closed while the request was running.
    if (isClosed) return;

    result.fold(
      (failure) => emit(
        state.copyWith(
          updateStatus: ProfileUpdateStatus.failure,
          errorMessage: failure.apiErrorModel.displayMessage,
        ),
      ),
      // Use the user the server sends back, it's the source of truth.
      (user) => emit(
        state.copyWith(user: user, updateStatus: ProfileUpdateStatus.success),
      ),
    );
  }
}
