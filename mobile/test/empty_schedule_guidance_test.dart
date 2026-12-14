import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:usity/domain/day_plan.dart';
import 'package:usity/features/schedule/day_axis.dart';

void main() {
  testWidgets('empty day offers role-specific guidance and settings', (
    tester,
  ) async {
    final plan = DemoPlan([], []);
    var opened = false;
    Widget screen(bool admin) => MaterialApp(
      home: Scaffold(
        body: DayAxis(
          day: DateTime(2026, 12, 14),
          now: DateTime(2026, 12, 14),
          plan: plan,
          openLesson: (_) {},
          editTask: (_) {},
          canManageSchedule: admin,
          onSettings: () => opened = true,
        ),
      ),
    );
    await tester.pumpWidget(screen(false));
    expect(find.textContaining('Проверьте подгруппы'), findsOneWidget);
    await tester.tap(find.text('Открыть настройки'));
    expect(opened, isTrue);
    await tester.pumpWidget(screen(true));
    expect(find.textContaining('импортируйте расписание'), findsOneWidget);
    plan.dispose();
  });
}
