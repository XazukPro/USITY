import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/data/schedule_store.dart';
import 'package:usity/data/offline_plan.dart';
import 'package:usity/data/task_store.dart';
import 'package:usity/domain/schedule.dart';

void main() {
  test(
    'owner sees their subgroup while retaining all lessons for review',
    () async {
      sqfliteFfiInit();
      final db = await databaseFactoryFfi.openDatabase(inMemoryDatabasePath);
      addTearDown(db.close);
      final plan = OfflinePlan(
        TaskStore(db, 'u'),
        ScheduleStore(db, 'scope', 'u', 'g'),
        () {},
        (_) {},
      );
      addTearDown(plan.dispose);
      LessonOccurrence lesson(String id, String? subgroup) => LessonOccurrence(
        id: id,
        date: DateTime(2026, 12, 14),
        startTime: '10:00',
        endTime: '11:30',
        subject: 'English',
        teacher: '',
        location: '',
        homework: const [],
        subgroup: subgroup,
      );
      plan.lessons.addAll([
        lesson('all', null),
        lesson('first', '1'),
        lesson('second', '2'),
      ]);
      plan.personalChoices = {'English': 2};
      expect(plan.visibleLessons.map((l) => l.id), ['all', 'second']);
      expect(plan.lessons.length, 3);
      final profile = {
        'group_id': 'g',
        'role': 'student',
        'choices': {'English': 1},
      };
      final first = OfflinePlan.scopeFor(profile);
      profile['choices'] = {'English': 2};
      expect(OfflinePlan.scopeFor(profile), isNot(first));
    },
  );
  test(
    'offline completion survives reopening and newer homework wins on replay',
    () async {
      sqfliteFfiInit();
      final db = await databaseFactoryFfi.openDatabase(inMemoryDatabasePath);
      addTearDown(db.close);
      await ScheduleStore.createTables(db);
      final store = ScheduleStore(db, 'scope', 'u', 'g');
      var version = 1;
      final sent = <Map>[];
      final api = UsityApi(
        baseUrl: 'https://example.test',
        token: 'example',
        client: MockClient((r) async {
          if (r.method == 'PUT') {
            sent.add(jsonDecode(r.body) as Map);
            return http.Response('{"detail":"revision changed"}', 409);
          }
          final result = switch (r.url.path) {
            '/me' => {'user_id': 'u', 'group_id': 'g', 'role': 'student'},
            '/groups/g/lessons' => [
              {
                'id': 'l',
                'subject': 'Math',
                'teacher': '',
                'location': '',
                'starts_at': '2026-11-09T07:00:00Z',
                'ends_at': '2026-11-09T08:00:00Z',
              },
            ],
            '/groups/g/assignments' => [
              {
                'id': 'hw',
                'lesson_id': 'l',
                'text': 'problem',
                'version': version,
                'completed': false,
              },
            ],
            _ => throw StateError('unexpected request'),
          };
          return http.Response(jsonEncode(result), 200);
        }),
      );
      await store.sync(api);
      final item = (await store.read())!.lessons.single.homework.single;
      await store.mark(item, true);
      final reopened = ScheduleStore(db, 'scope', 'u', 'g');
      expect(
        (await reopened.read())!.lessons.single.homework.single.completed,
        isTrue,
      );
      expect(await ScheduleStore(db, 'other', 'other', 'g').read(), isNull);
      version = 2;
      await reopened.sync(api);
      final updated = (await reopened.read())!.lessons.single.homework.single;
      expect(updated.version, 2);
      expect(updated.completed, isFalse);
      expect(sent.single, {'version': 1, 'completed': true});
      expect(await reopened.pending(), 0);
    },
  );
}
