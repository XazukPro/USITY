import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/domain/group_setup.dart';
import 'package:usity/features/onboarding/owner_wizard.dart';
import 'package:usity/features/schedule/ics_import_page.dart';

void main() {
  testWidgets('group wizard offers import before any subject or lesson', (
    tester,
  ) async {
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((_) async => http.Response('{}', 200)),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: OwnerWizard(today: DateTime(2026, 9, 1), server: true, api: api),
      ),
    );
    expect(
      tester
          .widget<OutlinedButton>(find.byKey(const Key('create-group-import')))
          .onPressed,
      isNull,
    );
    await tester.enterText(find.byKey(const Key('group-name')), 'Б26-205');
    await tester.pump();
    await tester.tap(find.text('Импортировать расписание .ics'));
    await tester.pumpAndSettle();
    expect(find.text('Выбрать файл ICS'), findsOneWidget);
    expect(
      find.textContaining('Группа и расписание будут созданы'),
      findsOneWidget,
    );
    api.close();
  });

  testWidgets('reviewed import creates group only after confirmation', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(800, 1400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final paths = <String>[];
    Map<String, dynamic>? sent;
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((request) async {
        paths.add(request.url.path);
        sent = jsonDecode(request.body) as Map<String, dynamic>;
        return http.Response('{"group_id":"g","created":1}', 200);
      }),
    );
    final setup = GroupSetup(DateTime(2026, 9, 1))
      ..name = 'Группа'
      ..end = DateTime(2026, 9, 30);
    final preview = <String, dynamic>{
      'warnings': [],
      'subjects': [],
      'occurrence_count': 1,
      'series': [
        {
          'id': '0',
          'source_name': 'МатАн',
          'subject': 'МатАн',
          'teacher': '',
          'location': '',
          'subgroup': null,
          'kind': null,
          'selected': true,
          'occurrences': [
            {
              'start': '2026-12-15T10:00:00+03:00',
              'end': '2026-12-15T11:30:00+03:00',
            },
          ],
        },
      ],
    };
    bool? result;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              child: const Text('Открыть'),
              onPressed: () async {
                result = await Navigator.push<bool>(
                  context,
                  MaterialPageRoute(
                    builder: (_) => IcsPreviewPage(
                      api: api,
                      groupSetup: setup,
                      content: 'ZmFrZQ==',
                      preview: preview,
                    ),
                  ),
                );
              },
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Открыть'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('МатАн'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('ics-subject')), 'Математика');
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Продолжить'));
    await tester.pumpAndSettle();
    expect(paths, isEmpty);
    expect(find.textContaining('Вне дат семестра: 1'), findsOneWidget);
    await tester.tap(find.text('Создать группу'));
    await tester.pumpAndSettle();
    expect(paths, ['/account/group-import']);
    expect(sent!['name'], 'Группа');
    expect((sent!['series'] as List)[0]['subject'], 'Математика');
    expect((sent!['series'] as List)[0]['kind'], isNull);
    expect(result, isTrue);
    api.close();
  });
  testWidgets('preview allows missing type and publishes edited subject', (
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
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
    expect(find.text('Математика'), findsOneWidget);
    await tester.tap(find.text('Импортировать'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Применить'));
    await tester.pumpAndSettle();
    expect((sent!['series'] as List)[0]['subject'], 'Математика');
    expect((sent!['series'] as List)[0]['kind'], isNull);
    expect(find.textContaining('Добавлено занятий: 1'), findsOneWidget);
    api.close();
  });
}
