import 'dart:convert';

class InterviewReport {
  InterviewReport({required this.json, this.savedPath});

  final Map<String, dynamic> json;
  String? savedPath;

  String get sessionId => (json['sessionId'] ?? 'session').toString();
  double get durationSeconds => _num(json['durationSeconds']);
  int get framesAnalysed => _num(json['framesAnalysed']).toInt();
  double? get avgFps {
    final value = json['avgFps'];
    return value == null ? null : _num(value);
  }

  Map<String, dynamic> get summary =>
      (json['summary'] as Map?)?.cast<String, dynamic>() ?? const {};
  Map<String, dynamic> get counts =>
      (json['counts'] as Map?)?.cast<String, dynamic>() ?? const {};
  Map<String, dynamic> get averages =>
      (json['averages'] as Map?)?.cast<String, dynamic>() ?? const {};

  List<dynamic> get questions =>
      (json['questions'] as List?) ?? const <dynamic>[];
  List<dynamic> get events => (json['events'] as List?) ?? const <dynamic>[];
  List<dynamic> get timeline =>
      (json['timeline'] as List?) ?? const <dynamic>[];

  double pct(String key) => _num(summary[key]);

  String get dominantEmotion =>
      (summary['dominantEmotion'] ?? 'N/A').toString();

  String get prettyJson => const JsonEncoder.withIndent('  ').convert(json);

  String get durationLabel {
    final total = durationSeconds.round();
    final minutes = total ~/ 60;
    final seconds = total % 60;
    return minutes > 0 ? '${minutes}m ${seconds}s' : '${seconds}s';
  }

  factory InterviewReport.fromPayload(Map<String, dynamic> payload) {
    final report = payload['report'];
    final map = report is Map ? report.cast<String, dynamic>() : payload;
    return InterviewReport(json: map);
  }
}

double _num(dynamic value) {
  if (value is num) return value.toDouble();
  return double.tryParse(value?.toString() ?? '') ?? 0;
}
