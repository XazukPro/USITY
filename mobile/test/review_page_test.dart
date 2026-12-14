import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/domain/schedule.dart';
import 'package:usity/features/review/review_page.dart';

void main() {
  testWidgets('admin edits homework and selects lesson before publishing', (
    tester,
  ) async {
    Map<String, dynamic>? decision;
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((request) async {
        if (request.method == 'POST') {
          decision = jsonDecode(request.body) as Map<String, dynamic>;
          return http.Response('{"status":"approved"}', 200);
        }
        return http.Response(
          jsonEncode(
            decision == null
                ? [
                    {
                      'id': 'd',
                      'text': 'ДЗ из модели',
                      'version': 1,
                      'source_context': {
                        'messages': [
                          {'text': 'К математике номера 4 и 5'},
                        ],
                      },
                    },
                  ]
                : [],
          ),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: ReviewPage(
          api: api,
          groupId: 'g',
          lessons: [
            LessonOccurrence(
              id: 'lesson',
              date: DateTime(2030, 1, 1),
              startTime: '10:00',
              endTime: '11:30',
              subject: 'Математика',
              teacher: '',
              location: '',
              homework: const [],
            ),
            LessonOccurrence(
              id: 'physics',
              date: DateTime(2030, 1, 2),
              startTime: '12:00',
              endTime: '13:30',
              subject: 'Физика',
              teacher: '',
              location: '',
              homework: const [],
            ),
          ],
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('ДЗ из модели'));
    await tester.pumpAndSettle();
    expect(find.text('К математике номера 4 и 5'), findsOneWidget);
    expect(
      tester
          .widget<FilledButton>(
            find.widgetWithText(FilledButton, 'Опубликовать'),
          )
          .onPressed,
      isNull,
    );
    await tester.enterText(find.byType(TextFormField), 'Решить номера 4 и 5');
    await tester.tap(find.byKey(const Key('review-subject')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Математика').last);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(DropdownButtonFormField<String>).last);
    await tester.pumpAndSettle();
    expect(find.text('2.1 · 12:00'), findsNothing);
    await tester.tap(find.text('1.1 · 10:00').last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Опубликовать'));
    await tester.pumpAndSettle();
    expect(decision, {
      'action': 'approve',
      'expected_version': 1,
      'text': 'Решить номера 4 и 5',
      'lesson_id': 'lesson',
    });
    expect(find.text('Всё проверено'), findsOneWidget);
  });

  testWidgets('photo remains available after OCR failure and retries', (
    tester,
  ) async {
    var requests = 0;
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'secret',
      client: MockClient((request) async {
        requests++;
        expect(request.url.path, '/groups/g/review/d/photos/42');
        expect(request.headers['Authorization'], 'Bearer secret');
        return http.Response('unavailable', 503);
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: ReviewEditor(
          api: api,
          groupId: 'g',
          lessons: const [],
          draft: const ReviewDraft(
            id: 'd',
            text: 'Фото',
            version: 1,
            messages: [],
            summary: ReviewSummary(
              state: 'needs_review',
              missingFields: ['photo_ocr'],
            ),
            sourceMessages: [
              {
                'id': 42,
                'text': '',
                'attachments': [
                  {'id': '42', 'kind': 'photo'},
                ],
              },
            ],
          ),
        ),
      ),
    );
    expect(find.textContaining('Ошибка распознавания фото'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Показать фото'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.tap(find.text('Показать фото'));
    await tester.pumpAndSettle();
    expect(requests, 1);
    await tester.tap(find.text('Не удалось загрузить фото · Повторить'));
    await tester.pumpAndSettle();
    expect(find.text('Показать фото'), findsOneWidget);
  });

  testWidgets('photo OCR text is visible before agent details', (tester) async {
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((_) async => http.Response('{}', 200)),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: ReviewEditor(
          api: api,
          groupId: 'g',
          lessons: const [],
          draft: const ReviewDraft(
            id: 'd',
            text: 'Фото',
            version: 1,
            messages: [],
            sourceMessages: [
              {
                'id': 42,
                'text': '',
                'ocr_raw': 'Решить номер 5',
                'ocr_alternative': 'Решить номер 8',
                'ocr_alternative_model': 'gigachat:GigaChat-2-Pro',
                'attachments': [
                  {'id': '42', 'kind': 'photo'},
                ],
              },
            ],
          ),
        ),
      ),
    );
    expect(find.text('Текст с фотографии'), findsOneWidget);
    expect(find.text('Решить номер 5'), findsOneWidget);
    expect(find.text('Решить номер 8'), findsOneWidget);
    expect(find.textContaining('Результаты отличаются'), findsOneWidget);
    expect(find.text('Различаются: 5, 8'), findsOneWidget);
    expect(find.text('Показать фото'), findsOneWidget);
    api.close();
  });

  testWidgets('expired selection is cleared without crashing the editor', (
    tester,
  ) async {
    var now = DateTime(2030, 1, 1, 9);
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((r) async => http.Response('{}', 200)),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: ReviewEditor(
          api: api,
          groupId: 'g',
          draft: const ReviewDraft(
            id: 'd',
            text: 'ДЗ',
            version: 1,
            messages: [],
          ),
          now: () => now,
          lessons: [
            for (final hour in [10, 12])
              LessonOccurrence(
                id: '$hour',
                date: DateTime(2030, 1, 1),
                startTime: '$hour:00',
                endTime: '13:00',
                subject: 'Математика',
                teacher: '',
                location: '',
                homework: const [],
              ),
          ],
        ),
      ),
    );
    await tester.tap(find.byKey(const Key('review-subject')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Математика').last);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(DropdownButtonFormField<String>).last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('1.1 · 10:00').last);
    await tester.pumpAndSettle();
    now = DateTime(2030, 1, 1, 11);
    await tester.enterText(find.byType(TextFormField), 'Правки');
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(
      tester
          .widget<FilledButton>(
            find.widgetWithText(FilledButton, 'Опубликовать'),
          )
          .onPressed,
      isNull,
    );
  });

  testWidgets('review editor shows all five AI-agent results', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: ReviewEditor(
          api: UsityApi(baseUrl: 'https://example.test', token: 'test'),
          groupId: 'g',
          draft: const ReviewDraft(
            id: 'd',
            text: 'Черновики',
            version: 1,
            messages: [],
            agents: [
              ReviewAgentRun('homework_detection', 'proposed'),
              ReviewAgentRun('schedule_binding', 'proposed'),
              ReviewAgentRun('duplicate_conflict', 'not_found'),
              ReviewAgentRun('material_proposal', 'not_found'),
              ReviewAgentRun('assignment_change', 'not_found'),
            ],
          ),
          lessons: const [],
        ),
      ),
    );

    for (final label in [
      '5 AI-агентов',
      'Поиск ДЗ',
      'Привязка к расписанию',
      'Дубли и противоречия',
      'Учебные материалы',
      'Изменения и отмены',
    ]) {
      await tester.scrollUntilVisible(
        find.text(label),
        120,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text(label), findsOneWidget);
    }
  });
}
