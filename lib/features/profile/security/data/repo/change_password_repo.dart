import 'package:dartz/dartz.dart';
import 'package:vernita/core/errors/api_error_handler.dart';
import 'package:vernita/core/network/models/message_response_model.dart';
import 'package:vernita/features/profile/security/data/models/change_password_request_model.dart';

abstract class ChangePasswordRepo {
  Future<Either<ErrorHandler, MessageResponseModel>> changePassword(
    ChangePasswordRequestModel changePasswordRequestBody,
  );
}
