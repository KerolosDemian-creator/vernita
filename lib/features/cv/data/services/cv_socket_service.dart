import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:web_socket_channel/web_socket_channel.dart';

import 'package:vernita/features/cv/data/models/behavior_state.dart';
import 'package:vernita/features/cv/data/models/cv_server_config.dart';
import 'package:vernita/features/cv/data/models/interview_report.dart';

enum CvConnectionStatus { disconnected, connecting, connected, error }

class CvSocketService {
  CvSocketService({CvServerConfig config = const CvServerConfig()})
    : _config = config;

  final CvServerConfig _config;

  WebSocketChannel? _channel;
  StreamSubscription<dynamic>? _subscription;

  final _states = StreamController<BehaviorState>.broadcast();
  final _reports = StreamController<InterviewReport>.broadcast();
  final _status = StreamController<CvConnectionStatus>.broadcast();
  final _messages = StreamController<String>.broadcast();

  CvConnectionStatus _current = CvConnectionStatus.disconnected;
  bool _disposed = false;

  Stream<BehaviorState> get states => _states.stream;
  Stream<InterviewReport> get reports => _reports.stream;
  Stream<CvConnectionStatus> get status => _status.stream;
  Stream<String> get messages => _messages.stream;
  CvConnectionStatus get currentStatus => _current;
  bool get isConnected => _current == CvConnectionStatus.connected;

  Uri get uri => _config.uri;

  Future<void> connect() async {
    if (_disposed ||
        _current == CvConnectionStatus.connected ||
        _current == CvConnectionStatus.connecting) {
      return;
    }

    await _closeChannel();
    if (_disposed) return;

    _setStatus(CvConnectionStatus.connecting);
    final channel = WebSocketChannel.connect(uri);
    try {
      await channel.ready.timeout(const Duration(seconds: 6));
    } catch (error) {
      try {
        await channel.sink.close();
      } catch (closeError) {
        _emitMessage('socket close error: $closeError');
      }
      _setStatus(CvConnectionStatus.error);
      _emitMessage('cannot connect to ${uri.host}:${uri.port} ($error)');
      return;
    }

    if (_disposed) {
      try {
        await channel.sink.close();
      } catch (closeError) {
        _emitMessage('socket close error: $closeError');
      }
      return;
    }

    _channel = channel;
    _subscription = channel.stream.listen(
      _onData,
      onError: (Object error) {
        if (!identical(_channel, channel)) return;
        _setStatus(CvConnectionStatus.error);
        _emitMessage('socket error: $error');
      },
      onDone: () {
        if (!identical(_channel, channel)) return;
        _channel = null;
        _subscription = null;
        _setStatus(CvConnectionStatus.disconnected);
        _emitMessage('socket closed');
      },
      cancelOnError: false,
    );
    _setStatus(CvConnectionStatus.connected);
    _emitMessage('connected to ${uri.host}:${uri.port}');
  }

  void _onData(dynamic data) {
    if (_disposed || data is! String) return;
    try {
      final decoded = jsonDecode(data);
      if (decoded is! Map) return;
      final map = decoded.cast<String, dynamic>();
      final type = map['type'];
      if (type == 'state') {
        _states.add(BehaviorState.fromJson(map));
      } else if (type == 'report') {
        _reports.add(InterviewReport.fromPayload(map));
      } else if (type == 'hello') {
        _emitMessage(
          'server ready (interviewMode=${map['interviewMode']}, '
          'emotion=${map['emotionEnabled']})',
        );
      } else if (type == 'ack') {
        _emitMessage('session ${map['action']}: ${map['sessionId'] ?? ''}');
      } else if (type == 'error') {
        _emitMessage('server: ${map['message']}');
      }
    } catch (error) {
      _emitMessage('bad server message: $error');
    }
  }

  void _sendJson(Map<String, dynamic> payload) {
    final channel = _channel;
    if (_disposed || channel == null || !isConnected) return;
    channel.sink.add(jsonEncode(payload));
  }

  void sendFrame(Uint8List jpeg) {
    final channel = _channel;
    if (_disposed || channel == null || !isConnected || jpeg.isEmpty) return;
    channel.sink.add(jpeg);
  }

  void startSession({required String sessionId, String? question}) {
    final payload = <String, dynamic>{'type': 'start', 'sessionId': sessionId};
    if (question != null) {
      payload['question'] = question;
    }
    _sendJson(payload);
  }

  void stopSession() => _sendJson({'type': 'stop'});

  void setTurn(String value) => _sendJson({'type': 'turn', 'value': value});

  void setQuestion(String text) =>
      _sendJson({'type': 'question', 'text': text});

  void setCameraRotation(int rotation) =>
      _sendJson({'type': 'camera', 'rotation': rotation});

  void recalibrate() => _sendJson({'type': 'recalibrate'});

  Future<void> _closeChannel() async {
    final subscription = _subscription;
    _subscription = null;
    await subscription?.cancel();

    final channel = _channel;
    _channel = null;
    if (channel == null) return;
    try {
      await channel.sink.close();
    } catch (error) {
      _emitMessage('socket close error: $error');
    }
  }

  void _setStatus(CvConnectionStatus value) {
    if (_disposed) return;
    _current = value;
    _status.add(value);
  }

  void _emitMessage(String message) {
    if (_disposed) return;
    _messages.add(message);
  }

  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    await _closeChannel();
    await _states.close();
    await _reports.close();
    await _status.close();
    await _messages.close();
    _current = CvConnectionStatus.disconnected;
  }
}
