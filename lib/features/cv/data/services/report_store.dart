import 'dart:convert';
import 'dart:io';

import 'package:path_provider/path_provider.dart';

import 'package:vernita/features/cv/data/models/interview_report.dart';

class ReportStore {
  Future<String> save(InterviewReport report) async {
    final documents = await getApplicationDocumentsDirectory();
    final dir = Directory('${documents.path}/interview_reports');
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }

    final safeId = report.sessionId.replaceAll(RegExp(r'[^A-Za-z0-9_\-]'), '_');
    final file = File('${dir.path}/$safeId.json');
    await file.writeAsString(
      const JsonEncoder.withIndent('  ').convert(report.json),
    );
    report.savedPath = file.path;
    return file.path;
  }

  Future<InterviewReport?> loadLatest() async {
    final documents = await getApplicationDocumentsDirectory();
    final dir = Directory('${documents.path}/interview_reports');
    if (!await dir.exists()) return null;

    final files = await dir
        .list()
        .where((entity) => entity is File && entity.path.endsWith('.json'))
        .cast<File>()
        .toList();
    if (files.isEmpty) return null;

    files.sort(
      (a, b) => b.statSync().modified.compareTo(a.statSync().modified),
    );
    final raw = await files.first.readAsString();
    final decoded = jsonDecode(raw);
    if (decoded is! Map) return null;

    return InterviewReport(
      json: decoded.cast<String, dynamic>(),
      savedPath: files.first.path,
    );
  }
}
