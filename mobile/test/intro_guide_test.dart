import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:usity/features/onboarding/intro_guide.dart';
import 'package:usity/shell/settings.dart';

void main() {
  testWidgets('student sees student steps and can finish', (tester) async {
    GuideRole? result;
    await tester.pumpWidget(
      MaterialApp(
        home: IntroGuide(
          onFinish: (role) async {
            result = role;
          },
        ),
      ),
    );
    expect(find.text('Кто вы в группе?'), findsOneWidget);
    await tester.tap(find.text('Я студент'));
    await tester.pumpAndSettle();
    expect(find.text('Войдите и вступите в группу'), findsOneWidget);
    expect(find.text('Подключите Telegram'), findsNothing);
    await tester.tap(find.text('Далее'));
    await tester.pumpAndSettle();
    expect(find.text('Выберите свои подгруппы'), findsOneWidget);
    await tester.tap(find.text('Далее'));
    await tester.pumpAndSettle();
    expect(find.text('Планируйте день'), findsOneWidget);
    await tester.tap(find.text('Начать'));
    await tester.pumpAndSettle();
    expect(result, GuideRole.student);
  });

  testWidgets('owner sees schedule and Telegram instructions and can skip', (
    tester,
  ) async {
    GuideRole? result;
    await tester.pumpWidget(
      MaterialApp(
        home: IntroGuide(
          onFinish: (role) async {
            result = role;
          },
        ),
      ),
    );
    await tester.tap(find.text('Я староста'));
    await tester.pumpAndSettle();
    expect(find.text('Создайте группу'), findsOneWidget);
    await tester.tap(find.text('Далее'));
    await tester.pumpAndSettle();
    expect(find.text('Добавьте расписание'), findsOneWidget);
    expect(find.textContaining('.ics'), findsOneWidget);
    await tester.tap(find.text('Далее'));
    await tester.pumpAndSettle();
    expect(find.text('Подключите Telegram'), findsOneWidget);
    await tester.tap(find.text('Пропустить'));
    await tester.pumpAndSettle();
    expect(result, GuideRole.owner);
  });

  testWidgets(
    'settings can choose another introduction without changing group role',
    (tester) async {
      GuideRole? result;
      await tester.pumpWidget(
        MaterialApp(
          home: IntroPreference(
            completed: true,
            role: GuideRole.student,
            complete: (role) async {
              result = role;
            },
            child: const SettingsPage(roleLabel: 'Студент'),
          ),
        ),
      );
      await tester.scrollUntilVisible(
        find.text('Знакомство с приложением'),
        200,
      );
      await tester.tap(find.text('Знакомство с приложением'));
      await tester.pumpAndSettle();
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      expect(result, isNull);
      await tester.tap(find.text('Знакомство с приложением'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Я староста'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Пропустить'));
      await tester.pumpAndSettle();
      expect(result, GuideRole.owner);
      expect(find.text('Студент'), findsWidgets);
    },
  );
}
