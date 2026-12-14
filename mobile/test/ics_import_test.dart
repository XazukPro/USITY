import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/features/schedule/ics_import_page.dart';

void main() {
  testWidgets('preview requires type, lets admin edit, then publishes', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(800, 1400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    Map<String, dynamic>? sent;
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((request) async {
        if (request.url.path.endsWith('/compare')) {
          return http.Response(
            '{"created":1,"unchanged":0,"conflicts":0,"conflict_examples":[]}',
            200,
          );
        }
        if (request.url.path.endsWith('/publish')) {
          sent = jsonDecode(request.body) as Map<String, dynamic>;
          return http.Response(
            '{"created":1,"unchanged":0,"conflicts":0}',
            200,
          );
        }
        return http.Response('{}', 200);
      }),
    );
    final preview = <String, dynamic>{
      'preview_version': 'a' * 64,
      'warnings': <String>[],
      'subjects': ['Математика'],
      'occurrence_count': 1,
      'series': [
        {
          'id': '0',
          'source_name': 'МатАн',
          'subject': 'МатАн',
          'teacher': 'Иванов',
          'location': '101',
          'subgroup': null,
          'kind': null,
          'selected': true,
          'existing_count': 0,
          'occurrences': [
            {
              'start': '2026-12-15T10:00:00+03:00',
              'end': '2026-12-15T11:30:00+03:00',
            },
          ],
        },
      ],
    };
    await tester.pumpWidget(
      MaterialApp(
        home: IcsPreviewPage(
          api: api,
          groupId: 'g',
          content: 'ZmFrZQ==',
          preview: preview,
        ),
      ),
    );
    expect(find.text('МатАн'), findsOneWidget);
    await tester.tap(find.text('МатАн'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('ics-subject')), 'Математика');
    await tester.tap(find.byKey(const Key('ics-kind')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Практика').last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
    expect(find.text('Математика'), findsOneWidget);
    await tester.tap(find.text('Импортировать'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Применить'));
    await tester.pumpAndSettle();
    expect((sent!['series'] as List)[0]['subject'], 'Математика');
    expect((sent!['series'] as List)[0]['kind'], 'seminar');
    expect(find.textContaining('Добавлено занятий: 1'), findsOneWidget);
    api.close();
  });
}
