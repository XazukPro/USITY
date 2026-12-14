import 'package:flutter/material.dart';

import '../../theme/tokens.dart';

enum GuideRole { student, owner }

extension GuideRoleLabel on GuideRole {
  String get label => this == GuideRole.owner ? 'Староста' : 'Студент';
}

class IntroPreference extends InheritedWidget {
  const IntroPreference({
    super.key,
    required this.completed,
    required this.role,
    required this.complete,
    required super.child,
  });
  final bool completed;
  final GuideRole? role;
  final Future<void> Function(GuideRole) complete;
  static IntroPreference? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<IntroPreference>();
  @override
  bool updateShouldNotify(IntroPreference oldWidget) =>
      completed != oldWidget.completed || role != oldWidget.role;
}

class _Step {
  const _Step(this.title, this.body, this.icon);
  final String title, body;
  final IconData icon;
}

const _studentSteps = [
  _Step(
    'Войдите и вступите в группу',
    'Введите почту и код из письма. Получите у старосты ссылку-приглашение и откройте её в USITY.',
    Icons.mail_outline,
  ),
  _Step(
    'Выберите свои подгруппы',
    'Откройте «Настройки → Мои подгруппы» и выберите подгруппу для каждого предмета. Так вы увидите подходящие пары и ДЗ.',
    Icons.groups_outlined,
  ),
  _Step(
    'Планируйте день',
    'Смахивайте расписание для смены дня или недели. Нажмите на пару, чтобы открыть ДЗ; добавляйте личные задачи кнопкой «+».',
    Icons.calendar_today_outlined,
  ),
];

const _ownerSteps = [
  _Step(
    'Создайте группу',
    'Войдите по почте, создайте группу и укажите семестр, предметы и подгруппы. Сейчас для создания группы нужна хотя бы одна пара — её можно настроить вручную.',
    Icons.groups_outlined,
  ),
  _Step(
    'Добавьте расписание',
    'Создайте заготовки пар и расставьте их по времени. Если университет позволяет выгрузить файл .ics, после создания группы откройте «Настройки → Импорт расписания», проверьте данные и подтвердите импорт.',
    Icons.calendar_today_outlined,
  ),
  _Step(
    'Подключите Telegram',
    'Добавьте @usitybot в учебную супергруппу. В USITY откройте «Настройки → Telegram», получите команду подключения и отправьте её в нужную тему. Затем проверьте статус.',
    Icons.send_outlined,
  ),
  _Step(
    'Пригласите студентов',
    'Скопируйте ссылку в настройках и отправьте группе. ДЗ и материалы из Telegram проверяйте в разделе «Проверка и журнал»; неясные события требуют уточнения.',
    Icons.link,
  ),
];

class IntroGuide extends StatefulWidget {
  const IntroGuide({super.key, required this.onFinish});
  final Future<void> Function(GuideRole) onFinish;

  @override
  State<IntroGuide> createState() => _IntroGuideState();
}

class _IntroGuideState extends State<IntroGuide> {
  GuideRole? role;
  int step = 0;
  bool saving = false;
  String? error;

  Future<void> finish() async {
    final chosen = role;
    if (chosen == null || saving) return;
    setState(() {
      saving = true;
      error = null;
    });
    try {
      await widget.onFinish(chosen);
    } on Exception {
      if (mounted) {
        setState(
          () => error = 'Не удалось сохранить выбор. Попробуйте ещё раз.',
        );
      }
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = Palette.of(context);
    final chosen = role;
    final steps = chosen == GuideRole.owner ? _ownerSteps : _studentSteps;
    return Scaffold(
      appBar: AppBar(
        leading: chosen == null
            ? (Navigator.canPop(context) ? const BackButton() : null)
            : IconButton(
                tooltip: 'Назад',
                onPressed: saving
                    ? null
                    : () => setState(() {
                        if (step == 0) {
                          role = null;
                        } else {
                          step--;
                        }
                      }),
                icon: const Icon(Icons.arrow_back),
              ),
        automaticallyImplyLeading: false,
        title: const Text('Знакомство с USITY'),
        actions: [
          if (chosen != null)
            TextButton(
              onPressed: saving ? null : finish,
              child: const Text('Пропустить'),
            ),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(Metrics.space5),
          children: chosen == null
              ? [
                  const SizedBox(height: Metrics.space5),
                  Text(
                    'Кто вы в группе?',
                    style: TypeScale.titleLg.copyWith(color: p.ink),
                  ),
                  const SizedBox(height: Metrics.space2),
                  Text(
                    'Покажем подходящую инструкцию. Выбор можно изменить в настройках.',
                    style: TypeScale.callout.copyWith(color: p.inkMuted),
                  ),
                  const SizedBox(height: Metrics.space6),
                  for (final option in GuideRole.values) ...[
                    Material(
                      color: p.surface,
                      borderRadius: BorderRadius.circular(Metrics.space6),
                      clipBehavior: Clip.antiAlias,
                      child: ListTile(
                        key: ValueKey('intro-role-${option.name}'),
                        contentPadding: const EdgeInsets.all(Metrics.space4),
                        leading: CircleAvatar(
                          backgroundColor: p.accentTint,
                          foregroundColor: p.accentInk,
                          child: Icon(
                            option == GuideRole.owner
                                ? Icons.groups_outlined
                                : Icons.person_outline,
                          ),
                        ),
                        title: Text(
                          option == GuideRole.owner
                              ? 'Я староста'
                              : 'Я студент',
                          style: TypeScale.bodyStrong,
                        ),
                        subtitle: Text(
                          option == GuideRole.owner
                              ? 'Создам группу и настрою расписание'
                              : 'Вступлю в группу по приглашению',
                        ),
                        trailing: const Icon(Icons.chevron_right),
                        onTap: () => setState(() {
                          role = option;
                          step = 0;
                        }),
                      ),
                    ),
                    const SizedBox(height: Metrics.space3),
                  ],
                  Text(
                    'Выбор меняет только инструкцию. Права в группе определяются отдельно.',
                    style: TypeScale.caption.copyWith(color: p.inkMuted),
                  ),
                ]
              : [
                  Text(
                    '${chosen.label} · ${step + 1} из ${steps.length}',
                    style: TypeScale.caption.copyWith(color: p.accentInk),
                  ),
                  const SizedBox(height: Metrics.space5),
                  Container(
                    width: 56,
                    height: 56,
                    alignment: Alignment.centerLeft,
                    child: CircleAvatar(
                      radius: 28,
                      backgroundColor: p.accentTint,
                      foregroundColor: p.accentInk,
                      child: Icon(steps[step].icon),
                    ),
                  ),
                  const SizedBox(height: Metrics.space5),
                  Text(
                    steps[step].title,
                    style: TypeScale.titleLg.copyWith(color: p.ink),
                  ),
                  const SizedBox(height: Metrics.space4),
                  Text(
                    steps[step].body,
                    style: TypeScale.callout.copyWith(color: p.ink),
                  ),
                  const SizedBox(height: Metrics.space6),
                  if (error != null)
                    Text(error!, style: TextStyle(color: p.dangerInk)),
                  FilledButton(
                    onPressed: saving
                        ? null
                        : () => step + 1 == steps.length
                              ? finish()
                              : setState(() => step++),
                    child: Text(step + 1 == steps.length ? 'Начать' : 'Далее'),
                  ),
                ],
        ),
      ),
    );
  }
}
