import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/features/account/account_details_page.dart';

void main() {
  testWidgets(
    'account shows identity and logout, with truthful deletion status',
    (tester) async {
      final requests = <String>[];
      final api = UsityApi(
        baseUrl: 'https://example.test',
        token: 'test',
        client: MockClient((r) async {
          requests.add('${r.method} ${r.url.path}');
          return http.Response('{}', 200);
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: AccountDetailsPage(
            api: api,
            profile: const {
              'group_name': 'Б26-205',
              'email': 'student@example.test',
              'role': 'owner',
            },
          ),
        ),
      );
      expect(find.text('Б26-205'), findsOneWidget);
      expect(find.text('Не указано'), findsOneWidget);
      expect(find.text('student@example.test'), findsOneWidget);
      expect(find.text('Староста'), findsOneWidget);
      expect(find.text('Telegram'), findsNothing);
      await tester.tap(find.text('Удалить аккаунт'));
      await tester.pumpAndSettle();
      expect(find.text('Удаление аккаунта пока недоступно'), findsOneWidget);
      expect(find.textContaining('передать права'), findsOneWidget);
      expect(requests, isEmpty);
      await tester.tap(find.text('Понятно'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Выйти из аккаунта'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Отмена'));
      await tester.pumpAndSettle();
      expect(requests, isEmpty);
      api.close();
    },
  );

  testWidgets('confirmed logout invalidates session and returns to caller', (
    tester,
  ) async {
    final requests = <String>[];
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((r) async {
        requests.add('${r.method} ${r.url.path}');
        return http.Response('{}', 200);
      }),
    );
    bool? result;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () async {
                result = await Navigator.push<bool>(
                  context,
                  MaterialPageRoute(
                    builder: (_) => AccountDetailsPage(
                      api: api,
                      profile: const {'role': 'student'},
                    ),
                  ),
                );
              },
              child: const Text('Открыть'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Открыть'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Выйти из аккаунта'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Выйти'));
    await tester.pumpAndSettle();
    expect(requests, ['POST /account/logout']);
    expect(result, isTrue);
    api.close();
  });
}
