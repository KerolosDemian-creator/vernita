import 'package:dartz/dartz.dart';
import 'package:vernita/core/errors/api_error_handler.dart';
import 'package:vernita/core/network/api_service.dart';
import 'package:vernita/core/network/models/message_response_model.dart';
import 'package:vernita/features/profile/security/data/models/change_password_request_model.dart';
import 'package:vernita/features/profile/security/data/repo/change_password_repo.dart';

class ChangePasswordRepoImp implements ChangePasswordRepo {
  final ApiService _apiService;

  ChangePasswordRepoImp(this._apiService);

  @override
  Future<Either<ErrorHandler, MessageResponseModel>> changePassword(
    ChangePasswordRequestModel changePasswordRequestBody,
  ) async {
    try {
      final response = await _apiService.changePassword(
        changePasswordRequestBody,
      );
      return right(response);
    } catch (e) {
      return left(ErrorHandler.handle(e));
    }
  }
}
