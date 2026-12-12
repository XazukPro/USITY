import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/features/account/telegram_page.dart';

void main() {
  testWidgets('owner gets a real one-time code and checks connection', (
    tester,
  ) async {
    var connected = false;
    final calls = <String>[];
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((req) async {
        calls.add('${req.method} ${req.url.path}');
        if (req.method == 'POST') {
          return http.Response(
            jsonEncode({
              'code': 'real-code',
              'expires_at': '2030-01-01T10:00:00Z',
            }),
            200,
          );
        }
        return http.Response(jsonEncode({'connected': connected}), 200);
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: TelegramPage(api: api, groupId: 'group'),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('Получить код подключения'));
    await tester.pumpAndSettle();
    expect(find.text('/connect real-code'), findsOneWidget);
    expect(calls, [
      'GET /groups/group/telegram',
      'POST /groups/group/telegram/connect-code',
    ]);
    connected = true;
    await tester.tap(find.text('Проверить подключение'));
    await tester.pumpAndSettle();
    expect(find.text('Тема подключена'), findsOneWidget);
    expect(find.text('/connect real-code'), findsNothing);
    api.close();
  });
}
