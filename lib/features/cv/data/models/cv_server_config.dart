class CvServerConfig {
  const CvServerConfig({this.host = defaultHost, this.port = defaultPort});

  static const String defaultHost = String.fromEnvironment(
    'CV_HOST',
    defaultValue: '127.0.0.1',
  );
  static const int defaultPort = int.fromEnvironment(
    'CV_PORT',
    defaultValue: 8765,
  );

  final String host;
  final int port;

  Uri get uri => Uri(scheme: 'ws', host: host, port: port);
}
