import 'package:flutter/material.dart';

import '../theme/tokens.dart';
import '../design/catalog_card.dart';
import '../domain/day_plan.dart';
import '../domain/group_setup.dart';
import '../features/onboarding/intro_guide.dart';

import 'package:flutter/services.dart';

const themeLabels = {
  ThemeMode.system: 'Как в системе',
  ThemeMode.light: 'Светлая',
  ThemeMode.dark: 'Тёмная',
};

class ThemePreference extends InheritedWidget {
  const ThemePreference({
    super.key,
    required this.mode,
    required this.select,
    required this.notifications,
    required this.setNotifications,
    required super.child,
  });
  final ThemeMode mode;
  final bool notifications;
  final ValueChanged<bool> setNotifications;
  final ValueChanged<ThemeMode> select;
  @override
  bool updateShouldNotify(ThemePreference oldWidget) =>
      mode != oldWidget.mode || notifications != oldWidget.notifications;
}

class SettingsPage extends StatelessWidget {
  const SettingsPage({
    super.key,
    this.onReview,
    this.pending = 0,
    this.plan,
    this.onExit,
    this.group,
    this.onCreateGroup,
    this.profileLabel,
    this.roleLabel,
    this.onAccount,
    this.onRefresh,
    this.onTelegram,
    this.onSubgroups,
    this.onSubjectAliases,
    this.onScheduleImport,
    this.onInvite,
  });
  final VoidCallback? onReview, onExit;
  final DemoPlan? plan;
  final GroupSetup? group;
  final VoidCallback? onCreateGroup;
  final String? profileLabel, roleLabel;
  final VoidCallback? onAccount, onRefresh;
  final VoidCallback? onTelegram;
  final VoidCallback? onSubgroups;
  final VoidCallback? onSubjectAliases;
  final VoidCallback? onScheduleImport;
  final VoidCallback? onInvite;
  final int pending;

  Future<void> _theme(BuildContext context, ThemePreference? pref) async {
    final mode = pref?.mode ?? ThemeMode.system;
    final next = await showModalBottomSheet<ThemeMode>(
      context: context,
      showDragHandle: true,
      builder: (context) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (final entry in themeLabels.entries)
              ListTile(
                title: Text(entry.value),
                selected: entry.key == mode,
                trailing: entry.key == mode ? const Icon(Icons.check) : null,
                onTap: () => Navigator.pop(context, entry.key),
              ),
          ],
        ),
      ),
    );
    if (next != null && context.mounted) pref?.select(next);
  }

  void _subgroups(BuildContext context, DemoPlan plan) {
    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (_) => SafeArea(
        child: ListenableBuilder(
          listenable: plan,
          builder: (context, _) => ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.all(Metrics.space5),
            children: [
              const Text('Подгруппы по предметам', style: TypeScale.title),
              for (final subject in plan.subgroupChoices.keys) ...[
                SectionCaption(subject),
                Wrap(
                  spacing: Metrics.space2,
                  children: [
                    for (final group in plan.availableSubgroups[subject]!)
                      ChoiceChip(
                        label: Text('Подгруппа $group'),
                        selected: plan.subgroupChoices[subject] == group,
                        onSelected: (_) => plan.chooseSubgroup(subject, group),
                      ),
                  ],
                ),
              ],
              const SizedBox(height: Metrics.space4),
              FilledButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('Готово'),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _exit(BuildContext context) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Выйти из демо?'),
        content: const Text(
          'Задачи и отметки этой учебной сессии будут сброшены.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Отмена'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Выйти'),
          ),
        ],
      ),
    );
    if (yes == true && context.mounted) onExit?.call();
  }

  @override
  Widget build(BuildContext context) {
    final pref = context.dependOnInheritedWidgetOfExactType<ThemePreference>();
    final intro = IntroPreference.maybeOf(context);
    final p = Palette.of(context);
    Widget group(List<Widget> rows) => Padding(
      padding: const EdgeInsets.only(bottom: Metrics.space3),
      child: Material(
        color: p.surface,
        borderRadius: BorderRadius.circular(Metrics.space6),
        clipBehavior: Clip.antiAlias,
        child: Column(
          children: [
            for (var i = 0; i < rows.length; i++) ...[
              if (i > 0) Divider(height: 1, indent: 64, color: p.border),
              rows[i],
            ],
          ],
        ),
      ),
    );
    Widget row(
      IconData icon,
      String name, {
      VoidCallback? tap,
      String? value,
      Widget? trailing,
      bool danger = false,
    }) => ListTile(
      leading: Container(
        width: Metrics.space10,
        height: Metrics.space10,
        decoration: BoxDecoration(
          color: danger ? p.dangerTint : p.accentTint,
          borderRadius: BorderRadius.circular(Metrics.radiusSm),
        ),
        child: Icon(
          icon,
          color: danger ? p.dangerInk : p.accentInk,
          size: Metrics.space5,
        ),
      ),
      title: Text(
        name,
        style: TypeScale.bodyStrong.copyWith(
          color: danger ? p.dangerInk : p.ink,
        ),
      ),
      trailing:
          trailing ??
          (value == null
              ? Icon(Icons.chevron_right, color: p.inkMuted)
              : Text(
                  value,
                  style: TypeScale.caption.copyWith(color: p.inkMuted),
                )),
      onTap: tap,
    );
    final isDemo = plan != null;
    Widget content() => ListView(
      padding: const EdgeInsets.fromLTRB(
        Metrics.space5,
        Metrics.space2,
        Metrics.space5,
        96,
      ),
      children: [
        Container(
          padding: const EdgeInsets.all(Metrics.space5),
          decoration: BoxDecoration(
            color: p.accentTint,
            borderRadius: BorderRadius.circular(Metrics.space6),
          ),
          child: Row(
            children: [
              CircleAvatar(
                radius: 28,
                backgroundColor: p.accent,
                foregroundColor: p.onFill,
                child: const Icon(Icons.person_outline),
              ),
              const SizedBox(width: Metrics.space4),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      isDemo
                          ? (this.group == null ? 'Алексей Петров' : 'Вы')
                          : profileLabel ?? 'Учебный профиль',
                      style: TypeScale.heading,
                    ),
                    Text(
                      isDemo
                          ? (this.group == null
                                ? 'Студент · демогруппа'
                                : 'Староста · 1 участник')
                          : roleLabel ??
                                (onReview == null
                                    ? 'Студент'
                                    : 'Администратор'),
                      style: TypeScale.callout,
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: Metrics.space4),
        if (onAccount != null || onRefresh != null)
          group([
            if (onAccount != null)
              row(Icons.person_outline, 'Аккаунт', tap: onAccount),
            if (onSubgroups != null)
              row(Icons.group_outlined, 'Мои подгруппы', tap: onSubgroups),
            if (onRefresh != null)
              row(Icons.sync, 'Синхронизировать', tap: onRefresh),
            if (onTelegram != null)
              row(Icons.send_outlined, 'Telegram', tap: onTelegram),
            if (onInvite != null)
              row(Icons.link, 'Пригласить в группу', tap: onInvite),
            if (onScheduleImport != null)
              row(
                Icons.upload_file_outlined,
                'Импорт расписания',
                tap: onScheduleImport,
              ),
            if (onSubjectAliases != null)
              row(
                Icons.edit_outlined,
                'Названия предметов',
                tap: onSubjectAliases,
              ),
          ]),
        if (this.group case final owner?)
          group([
            ListTile(
              leading: const Icon(Icons.send_outlined),
              title: const Text('Telegram'),
              subtitle: Text(
                owner.telegramDemoConnected
                    ? 'Демо · подключено'
                    : 'Подключение пропущено',
              ),
            ),
            row(
              Icons.link,
              'Пригласить в группу',
              tap: () async {
                await Clipboard.setData(ClipboardData(text: owner.invite));
                if (context.mounted) {
                  ScaffoldMessenger.of(context).showSnackBar(
                    const SnackBar(
                      content: Text('Демонстрационная ссылка скопирована'),
                    ),
                  );
                }
              },
            ),
          ]),
        if (onReview != null)
          group([
            row(
              Icons.fact_check_outlined,
              'Проверка и журнал',
              value: '$pending',
              tap: onReview,
            ),
          ]),
        group([
          if (plan != null && plan!.subgroupChoices.isNotEmpty)
            row(
              Icons.people_outline,
              'Подгруппы',
              value: plan!.subgroupChoices.length == 1
                  ? 'Подгруппа ${plan!.subgroupChoices.values.single}'
                  : null,
              tap: () => _subgroups(context, plan!),
            ),
          if (isDemo)
            row(
              Icons.notifications_outlined,
              'Уведомления',
              trailing: Switch(
                value: pref?.notifications ?? true,
                onChanged: pref?.setNotifications,
              ),
            ),
          row(
            Icons.dark_mode_outlined,
            'Тема',
            value: themeLabels[pref?.mode ?? ThemeMode.system],
            tap: () => _theme(context, pref),
          ),
          if (intro != null)
            row(
              Icons.menu_book_outlined,
              'Знакомство с приложением',
              value: intro.role?.label,
              tap: () => Navigator.push<void>(
                context,
                MaterialPageRoute(
                  builder: (_) => IntroGuide(
                    onFinish: (role) async {
                      await intro.complete(role);
                      if (context.mounted) Navigator.pop(context);
                    },
                  ),
                ),
              ),
            ),
        ]),
        if (onExit != null)
          group([
            row(
              Icons.logout,
              'Выйти из демо',
              danger: true,
              tap: () => _exit(context),
            ),
          ]),
        if (onCreateGroup != null)
          group([
            row(Icons.group_add_outlined, 'Демо старосты', tap: onCreateGroup),
          ]),
      ],
    );
    return Scaffold(
      appBar: AppBar(
        title: const Text('Настройки', style: TypeScale.titleLg),
        backgroundColor: p.bg,
      ),
      body: plan == null
          ? content()
          : ListenableBuilder(listenable: plan!, builder: (_, _) => content()),
    );
  }
}
