import 'package:json_annotation/json_annotation.dart';

part 'change_password_request_model.g.dart';

/// Body of PUT /api/v1/users/me/password
@JsonSerializable(createFactory: false)
class ChangePasswordRequestModel {
  const ChangePasswordRequestModel({
    required this.currentPassword,
    required this.newPassword,
  });

  final String currentPassword;
  final String newPassword;

  Map<String, dynamic> toJson() => _$ChangePasswordRequestModelToJson(this);
}
