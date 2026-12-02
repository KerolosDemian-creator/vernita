import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:vernita/features/profile/security/data/models/change_password_request_model.dart';
import 'package:vernita/features/profile/security/data/repo/change_password_repo.dart';
import 'package:vernita/features/profile/security/logic/change_password_state.dart';

class ChangePasswordCubit extends Cubit<ChangePasswordState> {
  final ChangePasswordRepo changePasswordRepo;

  ChangePasswordCubit(this.changePasswordRepo)
    : super(const ChangePasswordState());

  /// PUT /users/me/password
  Future<void> changePassword({
    required String currentPassword,
    required String newPassword,
  }) async {
    if (state.status == ChangePasswordStatus.loading) return;

    emit(state.copyWith(status: ChangePasswordStatus.loading));

    final result = await changePasswordRepo.changePassword(
      ChangePasswordRequestModel(
        currentPassword: currentPassword,
        newPassword: newPassword,
      ),
    );

    // The screen may have been closed while the request was running.
    if (isClosed) return;

    result.fold(
      (failure) => emit(
        state.copyWith(
          status: ChangePasswordStatus.failure,
          message: failure.apiErrorModel.displayMessage,
        ),
      ),
      (response) => emit(
        state.copyWith(
          status: ChangePasswordStatus.success,
          message: response.message,
        ),
      ),
    );
  }
}
