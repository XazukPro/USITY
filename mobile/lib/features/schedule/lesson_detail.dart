import 'package:flutter/material.dart';

import '../../design/components.dart';
import '../../domain/day_plan.dart';
import '../../domain/schedule.dart';
import '../../theme/tokens.dart';
import '../../design/lesson_appearance.dart';
import '../../data/usity_api.dart';
export '../../design/lesson_appearance.dart';
import '../materials/material_tile.dart';
import 'edit_lesson.dart';

class LessonDetail extends StatelessWidget {
  const LessonDetail({
    super.key,
    required this.lesson,
    required this.plan,
    this.onMaterials,
    this.manualHomework,
  });
  final ManualHomeworkConfig? manualHomework;
  final ValueChanged<String>? onMaterials;
  final LessonOccurrence lesson;
  final DemoPlan plan;
  @override
  Widget build(BuildContext context) {
    final p = Palette.of(context);
    return Scaffold(
      appBar: AppBar(
        leading: BackButton(onPressed: () => Navigator.pop(context)),
        actions: [
          if (manualHomework != null)
            IconButton(
              tooltip: 'Изменить пару',
              icon: const Icon(Icons.edit_outlined),
              onPressed: () => Navigator.push(
                context,
                MaterialPageRoute<bool>(
                  builder: (_) =>
                      EditLesson(lesson: lesson, config: manualHomework!),
                ),
              ),
            ),
        ],
      ),
      body: ListenableBuilder(
        listenable: plan,
        builder: (context, _) {
          final lesson = plan.visibleLessons
              .where((row) => row.id == this.lesson.id)
              .firstOrNull;
          if (lesson == null) {
            return const Center(child: Text('Пара недоступна'));
          }
          return ListView(
            padding: const EdgeInsets.all(Metrics.space5),
            children: [
              Container(
                padding: const EdgeInsets.all(Metrics.space6),
                decoration: BoxDecoration(
                  color: lesson.kind.tint(p),
                  borderRadius: BorderRadius.circular(Metrics.radiusLg),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Icon(lesson.kind.icon, color: lesson.kind.ink(p)),
                        const SizedBox(width: Metrics.space2),
                        Text(
                          lesson.kind.label.toUpperCase(),
                          style: TypeScale.caption.copyWith(
                            color: lesson.kind.ink(p),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: Metrics.space3),
                    Text(lesson.subject, style: TypeScale.titleLg),
                    const SizedBox(height: Metrics.space3),
                    Text(
                      '${lesson.startTime}–${lesson.endTime} · ${MaterialLocalizations.of(context).formatMediumDate(lesson.date)}',
                      style: TypeScale.time,
                    ),
                    Text(lesson.location, style: TypeScale.time),
                    Text(lesson.teacher, style: TypeScale.callout),
                    if (lesson.subgroup != null)
                      Text(
                        'Подгруппа ${lesson.subgroup}',
                        style: TypeScale.caption,
                      ),
                  ],
                ),
              ),
              const SizedBox(height: Metrics.space6),
              Wrap(
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  const Text('Домашнее задание', style: TypeScale.heading),
                  if (lesson.homework.isNotEmpty)
                    Text(
                      '${lesson.homework.length - plan.remaining(lesson)} из ${lesson.homework.length} выполнено',
                      style: TypeScale.caption,
                    ),
                ],
              ),
              const SizedBox(height: Metrics.space2),
              if (lesson.homework.isEmpty) const Text('Заданий нет'),
              Material(
                color: p.surface,
                borderRadius: BorderRadius.circular(Metrics.space6),
                child: Column(
                  children: [
                    for (final h in lesson.homework)
                      ListTile(
                        title: Text(
                          h.text,
                          style: TypeScale.body.copyWith(
                            color: plan.done(h) ? p.inkMuted : p.ink,
                            decoration: plan.done(h)
                                ? TextDecoration.lineThrough
                                : null,
                          ),
                        ),
                        trailing: TaskCheck(
                          label: h.text,
                          done: plan.done(h),
                          personal: false,
                          onTap: () => plan.toggleHomework(h),
                        ),
                      ),
                  ],
                ),
              ),
              if (manualHomework != null) ...[
                const SizedBox(height: Metrics.space2),
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    onPressed: () => showModalBottomSheet<void>(
                      context: context,
                      isScrollControlled: true,
                      isDismissible: false,
                      enableDrag: false,
                      builder: (_) => _ManualHomeworkSheet(
                        lesson: lesson,
                        config: manualHomework!,
                      ),
                    ),
                    icon: const Icon(Icons.add),
                    label: const Text('Добавить ДЗ'),
                  ),
                ),
              ],
              const SizedBox(height: Metrics.space6),
              const Text('Материалы', style: TypeScale.heading),
              const SizedBox(height: Metrics.space2),
              if (onMaterials != null)
                ListTile(
                  leading: const Icon(Icons.folder_outlined),
                  title: Text(lesson.subject),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => onMaterials!(lesson.subject),
                )
              else if (lesson.materials.isEmpty)
                const Text('Материалов пока нет'),
              for (final item in lesson.materials)
                MaterialTile(item: item, lesson: lesson),
            ],
          );
        },
      ),
    );
  }
}

class ManualHomeworkConfig {
  const ManualHomeworkConfig({
    required this.api,
    required this.groupId,
    required this.subjectGroupCounts,
    required this.onCreated,
  });
  final UsityApi api;
  final String groupId;
  final Map<String, int> subjectGroupCounts;
  final VoidCallback onCreated;
}

class _ManualHomeworkSheet extends StatefulWidget {
  const _ManualHomeworkSheet({required this.lesson, required this.config});
  final LessonOccurrence lesson;
  final ManualHomeworkConfig config;
  @override
  State<_ManualHomeworkSheet> createState() => _ManualHomeworkSheetState();
}

class _ManualHomeworkSheetState extends State<_ManualHomeworkSheet> {
  final text = TextEditingController();
  final subgroups = <int>{};
  bool busy = false, uncertain = false;
  String? error;

  @override
  void dispose() {
    text.dispose();
    super.dispose();
  }

  Future<void> submit() async {
    final value = text.text.trim();
    if (busy || uncertain || value.isEmpty) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await widget.config.api.request(
        'POST',
        '/groups/${widget.config.groupId}/assignments/manual',
        {
          'lesson_id': widget.lesson.id,
          'text': value,
          'subgroups': subgroups.toList()..sort(),
        },
      );
      widget.config.onCreated();
      if (mounted) Navigator.pop(context);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          error = e.message;
          uncertain = e.status == 0;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          error = 'Не удалось проверить результат. Обновите расписание.';
          uncertain = true;
        });
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final lesson = widget.lesson;
    final count = widget.config.subjectGroupCounts[lesson.subject] ?? 0;
    final parts = lesson.startTime.split(':');
    final start = DateTime(
      lesson.date.year,
      lesson.date.month,
      lesson.date.day,
      int.parse(parts[0]),
      int.parse(parts[1]),
    );
    final past = !start.isAfter(DateTime.now());
    return PopScope(
      canPop: !busy,
      child: Padding(
        padding: EdgeInsets.fromLTRB(
          20,
          20,
          20,
          20 + MediaQuery.viewInsetsOf(context).bottom,
        ),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text('Новое домашнее задание', style: TypeScale.heading),
              const SizedBox(height: 12),
              Text(lesson.subject, style: TypeScale.callout),
              const SizedBox(height: 12),
              TextField(
                controller: text,
                enabled: !busy && !uncertain,
                minLines: 3,
                maxLines: 8,
                maxLength: 20000,
                onChanged: (_) => setState(() {}),
                decoration: const InputDecoration(
                  labelText: 'Текст ДЗ',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
              ),
              if (lesson.subgroup == null && count > 0) ...[
                const Text('Кому задано'),
                Wrap(
                  spacing: 8,
                  children: [
                    ChoiceChip(
                      label: const Text('Всем'),
                      selected: subgroups.isEmpty,
                      onSelected: busy || uncertain
                          ? null
                          : (_) => setState(subgroups.clear),
                    ),
                    for (var g = 1; g <= count; g++)
                      FilterChip(
                        label: Text('Подгруппа $g'),
                        selected: subgroups.contains(g),
                        onSelected: busy || uncertain
                            ? null
                            : (selected) => setState(() {
                                if (selected) {
                                  subgroups.add(g);
                                } else {
                                  subgroups.remove(g);
                                }
                              }),
                      ),
                  ],
                ),
              ] else if (lesson.subgroup != null)
                Text('Подгруппа ${lesson.subgroup}'),
              if (past) const Text('ДЗ можно добавить только к будущей паре.'),
              if (error != null)
                Text(
                  error!,
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              const SizedBox(height: 16),
              FilledButton(
                onPressed: busy || uncertain || past || text.text.trim().isEmpty
                    ? null
                    : submit,
                child: Text(busy ? 'Публикация…' : 'Опубликовать'),
              ),
              TextButton(
                onPressed: busy ? null : () => Navigator.pop(context),
                child: const Text('Закрыть'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
