import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/domain/schedule.dart';
import 'package:usity/features/schedule/edit_lesson.dart';
import 'package:usity/features/schedule/lesson_detail.dart';

void main() {
  testWidgets('edits one lesson using fresh server version', (tester) async {
    final requests = <http.Request>[];
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((r) async {
        requests.add(r);
        if (r.method == 'GET') {
          return http.Response(
            jsonEncode([
              {
                'id': 'one',
                'starts_at': '2026-12-15T10:00:00Z',
                'ends_at': '2026-12-15T11:30:00Z',
                'teacher': 'Teacher',
                'location': '101',
              },
            ]),
            200,
          );
        }
        return http.Response('{}', 200);
      }),
    );
    final lesson = LessonOccurrence(
      id: 'one',
      date: DateTime(2026, 12, 15),
      startTime: '10:00',
      endTime: '11:30',
      subject: 'Математика',
      teacher: 'Teacher',
      location: '101',
      homework: const [],
    );
    var refreshed = false;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () => Navigator.push<bool>(
                context,
                MaterialPageRoute(
                  builder: (_) => EditLesson(
                    lesson: lesson,
                    config: ManualHomeworkConfig(
                      api: api,
                      groupId: 'group',
                      subjectGroupCounts: const {},
                      onCreated: () => refreshed = true,
                    ),
                  ),
                ),
              ),
              child: const Text('Открыть'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Открыть'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).last, '202');
    await tester.ensureVisible(find.text('Сохранить'));
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
    expect(requests.map((r) => r.method).toList(), ['GET', 'PUT']);
    final body = jsonDecode(requests.last.body) as Map<String, dynamic>;
    expect(body['expected_starts_at'], '2026-12-15T10:00:00Z');
    expect(body['location'], '202');
    expect(refreshed, isTrue);
    api.close();
  });
}
