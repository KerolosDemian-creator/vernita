enum ChangePasswordStatus { initial, loading, success, failure }

class ChangePasswordState {
  const ChangePasswordState({
    this.status = ChangePasswordStatus.initial,
    this.message,
  });

  final ChangePasswordStatus status;

  /// Error text on failure, confirmation text on success.
  final String? message;

  ChangePasswordState copyWith({
    ChangePasswordStatus? status,
    String? message,
  }) => ChangePasswordState(
    status: status ?? this.status,
    message: message,
  );
}
