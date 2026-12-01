import 'package:vernita/features/cv/data/models/behavior_state.dart';

enum CvSessionStatus { connecting, calibrating, running, disconnected, error }

class CvSessionState {
  const CvSessionState({
    this.status = CvSessionStatus.connecting,
    this.latestBehavior,
    this.errorMessage,
  });

  final CvSessionStatus status;
  final BehaviorState? latestBehavior;
  final String? errorMessage;

  CvSessionState copyWith({
    CvSessionStatus? status,
    BehaviorState? latestBehavior,
    String? errorMessage,
  }) {
    return CvSessionState(
      status: status ?? this.status,
      latestBehavior: latestBehavior ?? this.latestBehavior,
      errorMessage: errorMessage,
    );
  }
}
