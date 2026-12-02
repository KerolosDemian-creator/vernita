import 'package:camera/camera.dart';
import 'package:vernita/features/interview/data/models/interview_session_config.dart';

class InterviewSessionArgs {
  const InterviewSessionArgs({required this.config, this.cameraController});

  final InterviewSessionConfig config;
  final CameraController? cameraController;
}
