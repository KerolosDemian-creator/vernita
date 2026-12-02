import 'dart:async';

import 'package:camera/camera.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:vernita/features/cv/data/models/behavior_state.dart';
import 'package:vernita/features/cv/data/services/cv_socket_service.dart';
import 'package:vernita/features/cv/logic/cv_session_state.dart';

class CvSessionCubit extends Cubit<CvSessionState> {
  CvSessionCubit(this._socketFactory)
    : _socket = _socketFactory(),
      super(const CvSessionState());

  static const MethodChannel _frameChannel = MethodChannel('cv/frame');
  static const Duration _frameInterval = Duration(milliseconds: 100);
  static const int _jpegQuality = 65;

  final CvSocketService Function() _socketFactory;
  CvSocketService _socket;

  StreamSubscription<CvConnectionStatus>? _statusSub;
  StreamSubscription<BehaviorState>? _stateSub;
  StreamSubscription<String>? _messageSub;

  CameraController? _camera;
  bool _streaming = false;
  bool _encoding = false;
  bool _paused = false;
  DateTime? _lastFrameSentAt;
  String? _sessionId;

  Future<void> start(CameraController? camera, {String? question}) async {
    if (isClosed) return;
    _paused = false;
    _camera = camera;
    _sessionId ??= 'session_${DateTime.now().millisecondsSinceEpoch}';

    _listenToSocket();
    emit(state.copyWith(status: CvSessionStatus.connecting));

    await _socket.connect();
    if (isClosed || _paused) return;

    if (!_socket.isConnected) {
      emit(
        state.copyWith(
          status: CvSessionStatus.disconnected,
          errorMessage: 'CV server unavailable',
        ),
      );
      return;
    }

    _socket.startSession(sessionId: _sessionId!, question: question);
    if (camera != null) {
      _socket.setCameraRotation(camera.description.sensorOrientation);
    }

    await _startImageStream();
  }

  void _listenToSocket() {
    _statusSub ??= _socket.status.listen((connStatus) {
      if (isClosed) return;
      switch (connStatus) {
        case CvConnectionStatus.connecting:
          emit(state.copyWith(status: CvSessionStatus.connecting));
        case CvConnectionStatus.connected:
          if (state.status == CvSessionStatus.connecting) {
            emit(state.copyWith(status: CvSessionStatus.calibrating));
          }
        case CvConnectionStatus.disconnected:
          unawaited(_stopImageStream());
          emit(state.copyWith(status: CvSessionStatus.disconnected));
        case CvConnectionStatus.error:
          unawaited(_stopImageStream());
          emit(state.copyWith(status: CvSessionStatus.disconnected));
      }
    });

    _stateSub ??= _socket.states.listen((behavior) {
      if (isClosed) return;
      final nextStatus = behavior.calibrating
          ? CvSessionStatus.calibrating
          : CvSessionStatus.running;
      debugPrint(
        '[CV] frame=${behavior.frame} presence=${behavior.presence} '
        'gaze=${behavior.gaze} emotion=${behavior.emotion.label}',
      );
      emit(state.copyWith(status: nextStatus, latestBehavior: behavior));
    });

    _messageSub ??= _socket.messages.listen((msg) {
      if (!isClosed) debugPrint('[CV-MSG] $msg');
    });
  }

  Future<void> _startImageStream() async {
    final camera = _camera;
    if (_streaming ||
        camera == null ||
        !camera.value.isInitialized ||
        camera.value.isStreamingImages) {
      return;
    }

    _streaming = true;
    try {
      await camera.startImageStream(_onCameraFrame);
    } catch (error) {
      _streaming = false;
      if (!isClosed) {
        emit(
          state.copyWith(
            status: CvSessionStatus.error,
            errorMessage: 'Camera stream failed: $error',
          ),
        );
      }
    }
  }

  Future<void> _stopImageStream() async {
    final camera = _camera;
    _streaming = false;
    if (camera == null || !camera.value.isInitialized) return;
    if (!camera.value.isStreamingImages) return;
    try {
      await camera.stopImageStream();
    } catch (_) {
      return;
    }
  }

  void _onCameraFrame(CameraImage image) {
    if (isClosed || _paused || !_socket.isConnected) return;
    if (_encoding) return;

    final now = DateTime.now();
    final last = _lastFrameSentAt;
    if (last != null && now.difference(last) < _frameInterval) return;

    if (image.planes.length < 3) return;
    _encoding = true;
    _lastFrameSentAt = now;

    final yPlane = image.planes[0];
    final uPlane = image.planes[1];
    final vPlane = image.planes[2];

    unawaited(
      _encodeAndSend(
        width: image.width,
        height: image.height,
        y: yPlane.bytes,
        u: uPlane.bytes,
        v: vPlane.bytes,
        yStride: yPlane.bytesPerRow,
        uStride: uPlane.bytesPerRow,
        vStride: vPlane.bytesPerRow,
        yPixelStride: yPlane.bytesPerPixel ?? 1,
        uPixelStride: uPlane.bytesPerPixel ?? 1,
        vPixelStride: vPlane.bytesPerPixel ?? 1,
      ),
    );
  }

  Future<void> _encodeAndSend({
    required int width,
    required int height,
    required Uint8List y,
    required Uint8List u,
    required Uint8List v,
    required int yStride,
    required int uStride,
    required int vStride,
    required int yPixelStride,
    required int uPixelStride,
    required int vPixelStride,
  }) async {
    try {
      final jpeg = await _frameChannel.invokeMethod<Uint8List>('yuvToJpeg', {
        'width': width,
        'height': height,
        'y': y,
        'u': u,
        'v': v,
        'yStride': yStride,
        'uStride': uStride,
        'vStride': vStride,
        'yPixelStride': yPixelStride,
        'uPixelStride': uPixelStride,
        'vPixelStride': vPixelStride,
        'quality': _jpegQuality,
      });
      if (!isClosed && !_paused && _socket.isConnected && jpeg != null) {
        _socket.sendFrame(jpeg);
      }
    } catch (error) {
      debugPrint('[CV] frame encode error: $error');
    } finally {
      _encoding = false;
    }
  }

  Future<void> pause() async {
    if (_paused) return;
    _paused = true;
    await _stopImageStream();
    _camera = null;
    if (_socket.isConnected) {
      _socket.stopSession();
    }
    await _socket.dispose();
    _statusSub = null;
    _stateSub = null;
    _messageSub = null;
    if (!isClosed) {
      emit(state.copyWith(status: CvSessionStatus.disconnected));
    }
  }

  Future<void> resume(CameraController? camera, {String? question}) async {
    if (isClosed) return;
    _socket = _socketFactory();
    await start(camera, question: question);
  }

  @override
  Future<void> close() async {
    _paused = true;
    await _stopImageStream();
    _camera = null;
    if (_socket.isConnected) {
      _socket.stopSession();
    }
    await _statusSub?.cancel();
    await _stateSub?.cancel();
    await _messageSub?.cancel();
    await _socket.dispose();
    return super.close();
  }
}
