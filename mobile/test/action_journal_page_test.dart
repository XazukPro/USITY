import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/features/review/action_journal_page.dart';

void main() {
  testWidgets('journal shows automatic action and source to admin', (
    tester,
  ) async {
    var checked = false;
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((request) async {
        final body = request.url.path.endsWith('/checked')
            ? {'checked_by': 'admin'}
            : request.url.path.endsWith('/a')
            ? {
                'id': 'a',
                'action': 'homework_published',
                'details': {'text': '№4'},
                'checked_by': null,
                'assignment': {
                  'text': '№4',
                  'version': 1,
                  'lesson_id': 'lesson',
                  'cancelled': false,
                  'subgroups': [],
                },
                'draft': {
                  'source_context': {
                    'messages': [
                      {'text': 'ДЗ: №4'},
                    ],
                  },
                },
              }
            : [
                {
                  'id': 'a',
                  'action': 'homework_published',
                  'details': {'text': '№4'},
                  'checked_by': checked ? 'admin' : null,
                },
              ];
        if (request.url.path.endsWith('/checked')) checked = true;
        return http.Response(
          jsonEncode(body),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: ActionJournalPage(api: api, groupId: 'g', lessons: const []),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Опубликовано ДЗ'), findsOneWidget);
    await tester.tap(find.text('Опубликовано ДЗ'));
    await tester.pumpAndSettle();
    expect(find.text('ДЗ: №4'), findsNWidgets(2));
    await tester.tap(find.text('Отметить проверенным'));
    await tester.pumpAndSettle();
    expect(checked, isTrue);
    api.close();
  });
}
