import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/features/account/account_page.dart';
import 'package:usity/features/onboarding/intro_guide.dart';

void main() {
  testWidgets('first-time user chooses introduction before login', (
    tester,
  ) async {
    FlutterSecureStorage.setMockInitialValues({});
    bool completed = false;
    GuideRole? role;
    UsityApi api(String session) => UsityApi(
      baseUrl: 'https://example.test',
      token: session,
      client: MockClient((_) async => http.Response('{}', 200)),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: StatefulBuilder(
          builder: (context, update) => IntroPreference(
            completed: completed,
            role: role,
            complete: (next) async {
              update(() {
                role = next;
                completed = true;
              });
            },
            child: AccountPage(
              baseUrl: 'https://example.test',
              apiFactory: api,
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Кто вы в группе?'), findsOneWidget);
    expect(find.text('Вход по email'), findsNothing);
    await tester.tap(find.text('Я студент'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Пропустить'));
    await tester.pumpAndSettle();
    expect(role, GuideRole.student);
    expect(find.text('Вход по email'), findsOneWidget);
  });
  testWidgets(
    'restored group session opens schedule directly and logout clears it',
    (tester) async {
      final key =
          'usity.session.${Uri.encodeComponent('https://example.test')}';
      FlutterSecureStorage.setMockInitialValues({key: 'session'});
      UsityApi api(String session) => UsityApi(
        baseUrl: 'https://example.test',
        token: session,
        client: MockClient(
          (request) async => http.Response(
            jsonEncode({
              'email': 'student@example.test',
              'group_id': 'group',
              'group_name': 'Группа',
              'role': 'student',
              'subjects': [],
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          ),
        ),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: AccountPage(
            baseUrl: 'https://example.test',
            apiFactory: api,
            plannerBuilder: (_, _, end) => Scaffold(
              body: Column(
                children: [
                  const Text('Расписание'),
                  TextButton(
                    onPressed: () => end('logout'),
                    child: const Text('Тест выхода'),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Расписание'), findsOneWidget);
      expect(find.text('Открыть расписание'), findsNothing);
      await tester.tap(find.text('Тест выхода'));
      await tester.pumpAndSettle();
      expect(find.text('Вход по email'), findsOneWidget);
      expect(await const FlutterSecureStorage().read(key: key), isNull);
    },
  );
  testWidgets('a lost code response still allows login and joining', (
    tester,
  ) async {
    FlutterSecureStorage.setMockInitialValues({});
    final paths = <String>[];
    final token = '12345678-abcd-4321-aaaa-123456789abc.${'a' * 64}';
    var joined = false;
    UsityApi api(String session) => UsityApi(
      baseUrl: 'https://example.test',
      token: session,
      client: MockClient((request) async {
        paths.add(request.url.path);
        if (request.url.path == '/auth/code') {
          throw http.ClientException('connection lost');
        }
        if (request.url.path == '/auth/verify') {
          expect(jsonDecode(request.body)['code'], '123456');
          return http.Response('{"token":"session"}', 200);
        }
        expect(request.headers['Authorization'], 'Bearer session');
        if (request.url.path == '/account/join') {
          expect(jsonDecode(request.body)['invite'], token);
          joined = true;
          return http.Response('{}', 200);
        }
        return http.Response(
          jsonEncode({
            'email': 'student@example.test',
            'group_id': joined ? 'group' : null,
            'group_name': joined ? 'Тестовая группа' : null,
            'role': joined ? 'student' : null,
            'subjects': [],
          }),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: AccountPage(
          baseUrl: 'https://example.test',
          apiFactory: api,
          plannerBuilder: (_, profile, _) =>
              Text('Расписание · ${profile['group_name']}'),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byType(TextField).first,
      'student@example.test',
    );
    await tester.tap(find.text('Получить код'));
    await tester.pumpAndSettle();
    expect(find.text('Письмо пришло — ввести код'), findsOneWidget);
    await tester.tap(find.text('Письмо пришло — ввести код'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '123456');
    await tester.tap(find.text('Войти'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'usity://join/$token');
    await tester.tap(find.text('Вступить в группу'));
    await tester.pumpAndSettle();
    expect(find.text('Расписание · Тестовая группа'), findsOneWidget);
    expect(find.text('Открыть расписание'), findsNothing);
    expect(paths, [
      '/auth/code',
      '/auth/verify',
      '/account',
      '/account',
      '/account/join',
      '/account',
    ]);
  });
  test('accepts only the installed-app invitation format', () {
    final token = '12345678-abcd-4321-aaaa-123456789abc.${'a' * 64}';
    expect(invitationToken(' usity://join/$token '), token);
    for (final url in [
      'https://join/$token',
      'usity://join:80/$token',
      'usity://name@join/$token',
      'usity://join/$token?extra=1',
      'usity://join/$token/other',
      'usity://join/bad',
    ]) {
      expect(invitationToken(url), isNull);
    }
  });

  test(
    'requests a code without a bearer and sends OTP only to verify',
    () async {
      final paths = <String>[];
      final api = UsityApi(
        baseUrl: 'https://example.test',
        token: '',
        client: MockClient((request) async {
          paths.add(request.url.path);
          expect(request.headers.containsKey('Authorization'), isFalse);
          expect(request.followRedirects, isFalse);
          final body = jsonDecode(request.body);
          expect(body['email'], 'student@example.test');
          if (request.url.path == '/auth/code') {
            expect(body.containsKey('code'), isFalse);
            return http.Response('{"sent":true}', 202);
          }
          expect(body['code'], '123456');
          return http.Response('{"token":"test-session"}', 200);
        }),
      );
      await api.requestCode('student@example.test');
      expect(
        await api.verifyCode('student@example.test', '123456'),
        'test-session',
      );
      expect(paths, ['/auth/code', '/auth/verify']);
      api.close();
    },
  );
}
