class HeadState {
  const HeadState({
    this.yaw,
    this.pitch,
    this.roll,
    this.turn = 'NONE',
    this.tilt = 'NONE',
    this.pitchState = 'LEVEL',
  });

  final double? yaw;
  final double? pitch;
  final double? roll;
  final String turn;
  final String tilt;
  final String pitchState;

  factory HeadState.fromJson(Map<String, dynamic>? json) {
    final data = json ?? const <String, dynamic>{};
    return HeadState(
      yaw: _asDouble(data['yaw']),
      pitch: _asDouble(data['pitch']),
      roll: _asDouble(data['roll']),
      turn: (data['turn'] ?? 'NONE').toString(),
      tilt: (data['tilt'] ?? 'NONE').toString(),
      pitchState: (data['pitchState'] ?? 'LEVEL').toString(),
    );
  }
}

class EmotionState {
  const EmotionState({this.label = 'N/A', this.ageMs});

  final String label;
  final double? ageMs;

  factory EmotionState.fromJson(Map<String, dynamic>? json) {
    final data = json ?? const <String, dynamic>{};
    return EmotionState(
      label: (data['label'] ?? 'N/A').toString(),
      ageMs: _asDouble(data['ageMs']),
    );
  }
}

class BehaviorState {
  const BehaviorState({
    required this.t,
    required this.frame,
    this.fps,
    required this.presence,
    required this.presenceText,
    required this.posture,
    required this.postureText,
    required this.lean,
    required this.leanText,
    required this.gaze,
    required this.gazeText,
    this.gazeValue,
    required this.head,
    required this.headTurnText,
    required this.headTiltText,
    required this.headPitchText,
    required this.mouth,
    required this.mouthText,
    required this.hand,
    required this.handCode,
    required this.emotion,
    required this.turn,
    this.question,
    required this.calibrating,
    this.calibPhase,
    required this.interviewMode,
    required this.emotionEnabled,
  });

  final int t;
  final int frame;
  final double? fps;
  final String presence;
  final String presenceText;
  final String posture;
  final String postureText;
  final String lean;
  final String leanText;
  final String gaze;
  final String gazeText;
  final String? gazeValue;
  final HeadState head;
  final String headTurnText;
  final String headTiltText;
  final String headPitchText;
  final String mouth;
  final String mouthText;
  final String hand;
  final String handCode;
  final EmotionState emotion;
  final String turn;
  final String? question;
  final bool calibrating;
  final String? calibPhase;
  final bool interviewMode;
  final bool emotionEnabled;

  bool get facePresent => presence != 'NO_FACE';
  bool get presenceAlert => presence != 'FULL';
  bool get gazeOk => gaze == 'SCREEN';
  bool get postureOk => posture == 'NORMAL';
  bool get isYawning => mouth == 'YAWNING';
  bool get isSpeaking => turn == 'SPEAKING';
  bool get isListening => turn == 'LISTENING';

  factory BehaviorState.fromJson(Map<String, dynamic> json) {
    return BehaviorState(
      t: _asInt(json['t']) ?? 0,
      frame: _asInt(json['frame']) ?? 0,
      fps: _asDouble(json['fps']),
      presence: (json['presence'] ?? 'NO_FACE').toString(),
      presenceText: (json['presenceText'] ?? 'No Face Detected').toString(),
      posture: (json['posture'] ?? 'NORMAL').toString(),
      postureText: (json['postureText'] ?? 'Normal').toString(),
      lean: (json['lean'] ?? 'NONE').toString(),
      leanText: (json['leanText'] ?? 'Centered').toString(),
      gaze: (json['gaze'] ?? 'SCREEN').toString(),
      gazeText: (json['gazeText'] ?? 'Looking at Screen').toString(),
      gazeValue: json['gazeValue']?.toString(),
      head: HeadState.fromJson((json['head'] as Map?)?.cast<String, dynamic>()),
      headTurnText: (json['headTurnText'] ?? 'Facing Screen').toString(),
      headTiltText: (json['headTiltText'] ?? 'Upright').toString(),
      headPitchText: (json['headPitchText'] ?? 'Level').toString(),
      mouth: (json['mouth'] ?? 'NORMAL').toString(),
      mouthText: (json['mouthText'] ?? 'Normal').toString(),
      hand: (json['hand'] ?? 'None').toString(),
      handCode: (json['handCode'] ?? 'NONE').toString(),
      emotion: EmotionState.fromJson(
        (json['emotion'] as Map?)?.cast<String, dynamic>(),
      ),
      turn: (json['turn'] ?? 'LISTENING').toString(),
      question: json['question']?.toString(),
      calibrating: json['calibrating'] == true,
      calibPhase: json['calibPhase']?.toString(),
      interviewMode: json['interviewMode'] != false,
      emotionEnabled: json['emotionEnabled'] != false,
    );
  }
}

int? _asInt(dynamic value) {
  if (value == null) return null;
  if (value is int) return value;
  if (value is num) return value.toInt();
  return int.tryParse(value.toString());
}

double? _asDouble(dynamic value) {
  if (value == null) return null;
  if (value is double) return value;
  if (value is num) return value.toDouble();
  return double.tryParse(value.toString());
}
