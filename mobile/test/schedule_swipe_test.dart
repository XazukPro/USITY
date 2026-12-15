import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:usity/design/components.dart';
import 'package:usity/domain/day_plan.dart';
import 'package:usity/features/schedule/planner_page.dart';

void main() {
  testWidgets('swipes switch days and weeks across month and year boundaries', (
    tester,
  ) async {
    final today = DateTime(2026, 12, 31);
    await tester.pumpWidget(
      MaterialApp(
        home: PlannerPage(today: today, plan: samplePlan(today)),
      ),
    );
    final area = find.byKey(const ValueKey('schedule-swipe-area'));
    DateTime selected() =>
        tester.widget<DayStrip>(find.byType(DayStrip)).selected;

    await tester.drag(area, const Offset(-300, 0));
    await tester.pumpAndSettle();
    expect(selected(), DateTime(2027, 1, 1));
    await tester.drag(area, const Offset(300, 0));
    await tester.pumpAndSettle();
    expect(selected(), today);

    await tester.tap(find.text('Неделя'));
    await tester.pumpAndSettle();
    await tester.drag(area, const Offset(-300, 0));
    await tester.pumpAndSettle();
    expect(selected(), DateTime(2027, 1, 7));
    await tester.drag(area, const Offset(300, 0));
    await tester.pumpAndSettle();
    expect(selected(), today);

    await tester.drag(area, const Offset(0, -250));
    await tester.pumpAndSettle();
    expect(selected(), today);
  });

  testWidgets('long press dragging a personal task does not change the date', (
    tester,
  ) async {
    final today = DateTime(2026, 12, 14);
    final plan = samplePlan(today);
    await tester.pumpWidget(
      MaterialApp(
        home: PlannerPage(today: today, plan: plan),
      ),
    );
    final task = find.text('Позвонить в деканат');
    await tester.ensureVisible(task);
    final drag = await tester.startGesture(tester.getCenter(task));
    await tester.pump(const Duration(milliseconds: 600));
    await drag.moveBy(const Offset(100, 20));
    await tester.pump();
    await drag.up();
    await tester.pumpAndSettle();
    expect(tester.widget<DayStrip>(find.byType(DayStrip)).selected, today);
  });
}
