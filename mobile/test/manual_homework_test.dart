import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/domain/day_plan.dart';
import 'package:usity/domain/schedule.dart';
import 'package:usity/features/schedule/lesson_detail.dart';

void main() {
  LessonOccurrence lesson({String? subgroup, bool past = false}) =>
      LessonOccurrence(
        id: 'lesson-1',
        date: DateTime.now().add(Duration(days: past ? -2 : 2)),
        startTime: '12:00',
        endTime: '13:00',
        subject: 'Алгебра',
        teacher: '',
        location: '',
        subgroup: subgroup,
        homework: const [],
      );

  Future<void> open(
    WidgetTester tester,
    LessonOccurrence row,
    ManualHomeworkConfig? config,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        home: LessonDetail(
          lesson: row,
          plan: DemoPlan([row], []),
          manualHomework: config,
        ),
      ),
    );
    if (config != null) {
      await tester.tap(find.text('Добавить ДЗ'));
      await tester.pumpAndSettle();
    }
  }

  testWidgets('student cannot create homework', (tester) async {
    await open(tester, lesson(), null);
    expect(find.text('Добавить ДЗ'), findsNothing);
  });

  testWidgets('admin publishes chosen subgroups and refreshes once', (
    tester,
  ) async {
    final requests = <http.Request>[];
    var refreshes = 0;
    final api = UsityApi(
      baseUrl: 'https://example.com',
      token: 'token',
      client: MockClient((r) async {
        requests.add(r);
        return http.Response('{"assignment_id":"new"}', 201);
      }),
    );
    await open(
      tester,
      lesson(),
      ManualHomeworkConfig(
        api: api,
        groupId: 'group-1',
        subjectGroupCounts: const {'Алгебра': 3},
        onCreated: () => refreshes++,
      ),
    );
    expect(
      tester
          .widget<FilledButton>(
            find.widgetWithText(FilledButton, 'Опубликовать'),
          )
          .onPressed,
      isNull,
    );
    await tester.enterText(find.byType(TextField), '  Решить задачи  ');
    await tester.pump();
    await tester.tap(find.widgetWithText(FilterChip, 'Подгруппа 1'));
    await tester.pump();
    await tester.tap(find.widgetWithText(FilterChip, 'Подгруппа 3'));
    await tester.pump();
    await tester.tap(find.text('Опубликовать'));
    await tester.pumpAndSettle();
    expect(requests, hasLength(1));
    expect(requests.single.url.path, '/groups/group-1/assignments/manual');
    expect(requests.single.method, 'POST');
    expect(jsonDecode(requests.single.body), {
      'lesson_id': 'lesson-1',
      'text': 'Решить задачи',
      'subgroups': [1, 3],
    });
    expect(refreshes, 1);
    expect(find.text('Новое домашнее задание'), findsNothing);
    api.close();
  });

  testWidgets(
    'subgroup lesson sends empty audience and server errors stay visible',
    (tester) async {
      Map<String, dynamic>? body;
      var refreshes = 0;
      final api = UsityApi(
        baseUrl: 'https://example.com',
        token: '',
        client: MockClient((r) async {
          body = jsonDecode(r.body) as Map<String, dynamic>;
          return http.Response('{}', 403);
        }),
      );
      await open(
        tester,
        lesson(subgroup: '2'),
        ManualHomeworkConfig(
          api: api,
          groupId: 'g',
          subjectGroupCounts: const {'Алгебра': 3},
          onCreated: () => refreshes++,
        ),
      );
      expect(find.byType(FilterChip), findsNothing);
      await tester.enterText(find.byType(TextField), 'Задача');
      await tester.pump();
      await tester.tap(find.text('Опубликовать'));
      await tester.pumpAndSettle();
      expect(body!['subgroups'], isEmpty);
      expect(
        find.text('Недостаточно прав для этого действия.'),
        findsOneWidget,
      );
      expect(refreshes, 0);
      api.close();
    },
  );

  testWidgets('past lessons cannot be submitted', (tester) async {
    final api = UsityApi(
      baseUrl: 'https://example.com',
      token: '',
      client: MockClient((r) async => http.Response('{}', 201)),
    );
    await open(
      tester,
      lesson(past: true),
      ManualHomeworkConfig(
        api: api,
        groupId: 'g',
        subjectGroupCounts: const {},
        onCreated: () {},
      ),
    );
    await tester.enterText(find.byType(TextField), 'Задача');
    await tester.pump();
    expect(
      find.text('ДЗ можно добавить только к будущей паре.'),
      findsOneWidget,
    );
    expect(
      tester
          .widget<FilledButton>(
            find.widgetWithText(FilledButton, 'Опубликовать'),
          )
          .onPressed,
      isNull,
    );
    api.close();
  });
}
