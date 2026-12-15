import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../data/offline_plan.dart';
import '../../data/usity_api.dart';
import '../../domain/day_plan.dart';
import '../../shell/settings.dart';
import '../../shell/tabs.dart';
import '../materials/live_materials.dart';
import '../review/review_page.dart';
import '../account/telegram_page.dart';
import '../account/subject_aliases_page.dart';
import '../account/account_details_page.dart';
import 'demo_tasks.dart';
import 'planner_page.dart';
import 'lesson_detail.dart';
import 'ics_import_page.dart';

class AccountPlannerPage extends StatefulWidget {
  const AccountPlannerPage({
    super.key,
    required this.api,
    required this.profile,
    this.onSessionEnd,
  });
  final UsityApi api;
  final Map<String, dynamic> profile;
  final ValueChanged<String>? onSessionEnd;
  @override
  State<AccountPlannerPage> createState() => _AccountPlannerState();
}

class _AccountPlannerState extends State<AccountPlannerPage>
    with WidgetsBindingObserver {
  OfflinePlan? plan;
  int tab = 0;
  bool syncing = false,
      again = false,
      foreground = true,
      changingSubgroups = false;
  String? problem;
  Timer? retry, expiry;
  DateTime? get expires =>
      DateTime.tryParse(widget.profile['session_expires_at'] ?? '');
  String get group => widget.profile['group_id'] as String;
  late Map<String, int> choices = Map<String, int>.from(
    widget.profile['choices'] as Map? ?? {},
  );

  Future<void> chooseSubgroup(String subject, int? subgroup) async {
    if (syncing || changingSubgroups) {
      throw const ApiException(0, 'Дождитесь завершения синхронизации.');
    }
    changingSubgroups = true;
    final next = Map<String, int>.from(choices);
    if (subgroup == null) {
      next.remove(subject);
    } else {
      next[subject] = subgroup;
    }
    try {
      await widget.api.chooseGroups(next);
      if (!mounted) return;
      setState(() {
        choices = next;
        widget.profile['choices'] = Map<String, int>.from(next);
      });
      await plan?.changeSubgroups(widget.profile);
    } finally {
      changingSubgroups = false;
    }
    await sync();
  }

  Future<void> showSubgroups() async {
    final catalog = (widget.profile['subjects'] as List? ?? []);
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (context) => SafeArea(
        child: StatefulBuilder(
          builder: (context, update) => ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.all(20),
            children: [
              const Text('Мои подгруппы'),
              for (final item in catalog)
                DropdownButtonFormField<int>(
                  key: ValueKey('${item['name']}-${choices[item['name']]}'),
                  initialValue: choices[item['name']] ?? 0,
                  decoration: InputDecoration(
                    labelText: item['name'] as String,
                  ),
                  items: [
                    const DropdownMenuItem(value: 0, child: Text('Не выбрана')),
                    for (var n = 1; n <= (item['groups'] as int); n++)
                      DropdownMenuItem(value: n, child: Text('Подгруппа $n')),
                  ],
                  onChanged: (value) async {
                    try {
                      await chooseSubgroup(
                        item['name'] as String,
                        value == 0 ? null : value,
                      );
                      if (context.mounted) update(() {});
                    } on Exception catch (e) {
                      if (context.mounted) {
                        ScaffoldMessenger.of(context)
                            .showSnackBar(SnackBar(content: Text('$e')));
                      }
                    }
                  },
                ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(open());
    final until = expires;
    if (until != null) expiry = Timer(until.difference(DateTime.now()), deny);
    retry = Timer.periodic(const Duration(seconds: 30), (_) {
      if (foreground && (problem != null || (plan?.pending ?? 0) > 0)) sync();
    });
  }

  Future<void> open() async {
    try {
      final p = await OfflinePlan.open(widget.api, widget.profile, sync, fail);
      await p.reload();
      if (!mounted) {
        p.dispose();
        return;
      }
      setState(() => plan = p);
      p.addListener(updated);
      await sync();
    } on Exception {
      fail('Не удалось открыть локальную базу.');
    }
  }

  void updated() {
    if (mounted) setState(() {});
  }

  void fail(String value) {
    if (mounted) setState(() => problem = value);
  }

  void deny() {
    if (!mounted) return;
    final nav = Navigator.of(context), route = ModalRoute.of(context);
    nav.popUntil((r) => r == route || r.isFirst);
    if (widget.onSessionEnd != null) {
      widget.onSessionEnd!('denied');
    } else {
      nav.pop('denied');
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    foreground = state == AppLifecycleState.resumed;
    if (foreground) {
      if (expires?.isBefore(DateTime.now()) == true) {
        deny();
        return;
      }
      sync();
    }
  }

  Future<void> sync() async {
    final p = plan;
    if (!mounted || p == null || changingSubgroups) return;
    if (syncing) {
      again = true;
      return;
    }
    setState(() => syncing = true);
    try {
      do {
        again = false;
        await p.sync(widget.api);
        if (!mounted) return;
        problem = null;
      } while (again);
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.status == 401 || e.status == 403) {
        deny();
        return;
      }
      fail(
        e.status == 0
            ? 'Офлайн · изменения сохранены на устройстве'
            : e.message,
      );
    } on Exception {
      fail('Не удалось синхронизировать данные.');
    } finally {
      if (mounted) setState(() => syncing = false);
    }
  }

  Future<void> review() async {
    final data = plan?.snapshot;
    if (data == null || !data.canReview) return;
    await Navigator.push<void>(
      context,
      MaterialPageRoute(
        builder: (_) => ReviewPage(
          api: widget.api,
          groupId: group,
          lessons: data.lessons,
          subjectGroupCounts: data.subjectGroupCounts,
        ),
      ),
    );
    if (mounted) await sync();
  }

  String describe(Map row) {
    final start = row['start'] as int?;
    return [
      row['title'],
      if (start == null)
        'Без срока'
      else
        '${row['day']} · ${clockTime(start)}–${clockTime(start + (row['duration'] as int))}',
      row['completed_at'] == null ? 'Активна' : 'Выполнена',
      if (row['remind'] == true) 'Напоминание включено',
    ].join('\n');
  }

  Future<void> chooseVersion() async {
    final p = plan!;
    if (p.conflicts.isEmpty) return;
    final conflict = p.conflicts.first;
    final remote = conflict['remote'] as Map?;
    final local = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Выберите версию задачи'),
        content: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('На устройстве', style: Theme.of(c).textTheme.titleSmall),
              Text(describe(conflict['local'] as Map)),
              const SizedBox(height: 12),
              Text('На сервере', style: Theme.of(c).textTheme.titleSmall),
              Text(
                remote == null ? 'Задача больше недоступна' : describe(remote),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(c, false),
            child: const Text('Принять с сервера'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(c, true),
            child: Text(
              remote == null ? 'Сохранить как новую' : 'Оставить мою',
            ),
          ),
        ],
      ),
    );
    if (local != null && mounted) p.resolve(conflict['id'] as String, local);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    retry?.cancel();
    expiry?.cancel();
    plan?.removeListener(updated);
    plan?.dispose();
    widget.api.close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final p = plan;
    if (p == null) {
      return Scaffold(
        body: Center(
          child: problem == null
              ? const CircularProgressIndicator()
              : Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(problem!),
                    TextButton(onPressed: open, child: const Text('Повторить')),
                  ],
                ),
        ),
      );
    }
    final snap = p.snapshot;
    final canReview = snap?.canReview ?? false;
    final manualHomework = canReview
        ? ManualHomeworkConfig(
            api: widget.api,
            groupId: group,
            subjectGroupCounts: snap!.subjectGroupCounts,
            onCreated: () => unawaited(sync()),
          )
        : null;
    final conflicts = p.conflicts.isNotEmpty;
    final message = conflicts
        ? 'Задача изменена на другом устройстве'
        : problem ??
              (p.pending > 0 ? 'Ожидают синхронизации · ${p.pending}' : null);
    final subjects =
        (widget.profile['subject_names'] as List?)?.cast<String>() ??
        p.lessons.map((l) => l.subject).toSet().toList();
    Widget materials([String? subject]) => LiveMaterials(
      api: widget.api,
      groupId: group,
      userId: widget.profile['user_id'] as String,
      canReview: canReview,
      subjects: subjects,
      initialSubject: subject,
      subjectGroupCounts: {
        for (final s in (widget.profile['subjects'] as List? ?? []))
          s['name'] as String: s['groups'] as int,
      },
      subjectChoices: choices,
      onChooseSubgroup: chooseSubgroup,
    );
    void openMaterials(String subject) => Navigator.push<void>(
      context,
      MaterialPageRoute(builder: (_) => materials(subject)),
    );

    return Scaffold(
      body: SafeArea(
        bottom: false,
        child: Column(
          children: [
            if (canReview && (snap?.pendingReviewCount ?? 0) > 0)
              ListTile(
                leading: const Icon(Icons.fact_check_outlined),
                title: Text('Нужно проверить: ${snap!.pendingReviewCount}'),
                subtitle: const Text('Откройте события и уточнения'),
                trailing: const Icon(Icons.chevron_right),
                onTap: review,
              ),
            if (message != null)
              Material(
                color: Theme.of(context).colorScheme.surfaceContainer,
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  child: Row(
                    children: [
                      Expanded(child: Text(message)),
                      TextButton(
                        onPressed: conflicts ? chooseVersion : sync,
                        child: Text(conflicts ? 'Сравнить' : 'Обновить'),
                      ),
                    ],
                  ),
                ),
              ),
            Expanded(
              child: IndexedStack(
                index: tab,
                children: [
                  PlannerPage(
                    today: DateTime.now(),
                    plan: p,
                    onMaterials: openMaterials,
                    manualHomework: manualHomework,
                    onEmptySettings: () => setState(() => tab = 3),
                    canManageSchedule: canReview,
                  ),
                  DemoTasks(
                    plan: p,
                    onMaterials: openMaterials,
                    manualHomework: manualHomework,
                  ),
                  if (tab == 2) materials() else const SizedBox.shrink(),
                  SettingsPage(
                    pending: snap?.pendingReviewCount ?? 0,
                    onReview: canReview ? review : null,
                    profileLabel: widget.profile['group_name'] as String?,
                    roleLabel: switch (widget.profile['role']) {
                      'owner' => 'Староста',
                      'admin' => 'Администратор',
                      _ => 'Студент',
                    },
                    onAccount: () async {
                      final loggedOut = await Navigator.push<Object?>(
                        context,
                        MaterialPageRoute(
                          builder: (_) => AccountDetailsPage(
                            profile: widget.profile,
                            api: widget.api,
                          ),
                        ),
                      );
                      if ((loggedOut == true || loggedOut == 'deleted') &&
                          context.mounted) {
                        if (widget.onSessionEnd != null) {
                          widget.onSessionEnd!(
                            loggedOut == 'deleted' ? 'deleted' : 'logout',
                          );
                        } else {
                          Navigator.pop(context, 'logout');
                        }
                      } else if (loggedOut == false && context.mounted) {
                        setState(() {});
                      }
                    },
                    onRefresh: sync,
                    onInvite: widget.profile['invite_url'] is String
                        ? () async {
                            await Clipboard.setData(
                              ClipboardData(
                                text: widget.profile['invite_url'] as String,
                              ),
                            );
                            if (context.mounted) {
                              ScaffoldMessenger.of(context).showSnackBar(
                                const SnackBar(
                                  content: Text('Приглашение скопировано'),
                                ),
                              );
                            }
                          }
                        : null,
                    onScheduleImport: canReview
                        ? () async {
                            final changed = await Navigator.push<bool>(
                              context,
                              MaterialPageRoute(
                                builder: (_) => IcsImportPage(
                                  api: widget.api,
                                  groupId: group,
                                ),
                              ),
                            );
                            if (changed == true && mounted) {
                              try {
                                final fresh = await widget.api.account();
                                if (!mounted) return;
                                setState(() {
                                  widget.profile.addAll(fresh);
                                });
                                await plan?.changeSubgroups(widget.profile);
                                await sync();
                              } on Exception catch (e) {
                                if (context.mounted) {
                                  ScaffoldMessenger.of(
                                    context,
                                  ).showSnackBar(SnackBar(content: Text('$e')));
                                }
                              }
                            }
                          }
                        : null,
                    onSubjectAliases: widget.profile['role'] == 'owner'
                        ? () => Navigator.push<void>(
                            context,
                            MaterialPageRoute(
                              builder: (_) => SubjectAliasesPage(
                                api: widget.api,
                                profile: widget.profile,
                              ),
                            ),
                          )
                        : null,
                    onSubgroups:
                        (widget.profile['subjects'] as List? ?? []).isNotEmpty
                        ? showSubgroups
                        : null,
                    onTelegram: widget.profile['role'] == 'owner'
                        ? () => Navigator.push<void>(
                            context,
                            MaterialPageRoute(
                              builder: (_) =>
                                  TelegramPage(api: widget.api, groupId: group),
                            ),
                          )
                        : null,
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
      bottomNavigationBar: UsityTabs(
        index: tab,
        onSelect: (i) => setState(() => tab = i),
        pending: canReview ? snap!.pendingReviewCount : 0,
      ),
    );
  }
}
