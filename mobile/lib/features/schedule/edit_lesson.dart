import 'package:flutter/material.dart';

import '../../data/usity_api.dart';
import '../../domain/schedule.dart';
import 'lesson_detail.dart';

class EditLesson extends StatefulWidget {
  const EditLesson({super.key, required this.lesson, required this.config});
  final LessonOccurrence lesson;
  final ManualHomeworkConfig config;
  @override
  State<EditLesson> createState() => _EditLessonState();
}

class _EditLessonState extends State<EditLesson> {
  late final teacher = TextEditingController(text: widget.lesson.teacher);
  late final location = TextEditingController(text: widget.lesson.location);
  DateTime? start, end;
  String? originalStart, originalEnd, error;
  List<Map<String, dynamic>> alternatives = [];
  final Set<String> selected = {};
  bool busy = true;

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() async {
    try {
      final rows = await widget.config.api.request(
        'GET',
        '/groups/${widget.config.groupId}/lessons',
      ) as List;
      final row = rows.cast<Map<String, dynamic>>().firstWhere(
        (row) => row['id'] == widget.lesson.id,
      );
      originalStart = row['starts_at'] as String;
      originalEnd = row['ends_at'] as String;
      teacher.text = row['teacher'] as String? ?? '';
      location.text = row['location'] as String? ?? '';
      start = DateTime.parse(originalStart!).toLocal();
      end = DateTime.parse(originalEnd!).toLocal();
      alternatives = rows.cast<Map<String, dynamic>>().where((candidate) {
        final at = DateTime.parse(candidate['starts_at'] as String).toLocal();
        return candidate['id'] != row['id'] &&
            candidate['subject'] == row['subject'] &&
            candidate['kind'] == row['kind'] &&
            candidate['subgroup'] == row['subgroup'] &&
            at.isAfter(start!) &&
            at.weekday == start!.weekday &&
            at.hour == start!.hour &&
            at.minute == start!.minute;
      }).toList();
    } catch (_) {
      error = 'Не удалось загрузить пару. Обновите расписание.';
    }
    if (mounted) setState(() => busy = false);
  }

  Future<void> selectStart() async {
    final current = start!;
    final day = await showDatePicker(
      context: context,
      initialDate: current,
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (day == null || !mounted) return;
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(current),
    );
    if (time == null || !mounted) return;
    final next = DateTime(day.year, day.month, day.day, time.hour, time.minute);
    final duration = end!.difference(current);
    setState(() {
      start = next;
      end = next.add(duration);
    });
  }

  Future<void> selectEnd() async {
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(end!),
    );
    if (time == null || !mounted) return;
    setState(
      () => end = DateTime(
        start!.year,
        start!.month,
        start!.day,
        time.hour,
        time.minute,
      ),
    );
  }

  Future<void> save() async {
    if (!end!.isAfter(start!)) {
      setState(() => error = 'Окончание должно быть после начала.');
      return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final primary = {
        'expected_starts_at': originalStart,
        'expected_ends_at': originalEnd,
        'starts_at': start!.toUtc().toIso8601String(),
        'ends_at': end!.toUtc().toIso8601String(),
        'teacher': teacher.text,
        'location': location.text,
      };
      if (selected.isNotEmpty) {
        final shift = start!.difference(
          DateTime.parse(originalStart!).toLocal(),
        );
        final duration = end!.difference(start!);
        await widget.config.api.request(
          'PUT',
          '/groups/${widget.config.groupId}/schedule/batch',
          {
            'lessons': [
              {'id': widget.lesson.id, ...primary},
              for (final item in alternatives.where(
                (item) => selected.contains(item['id']),
              ))
                {
                  'id': item['id'],
                  'expected_starts_at': item['starts_at'],
                  'expected_ends_at': item['ends_at'],
                  'starts_at': DateTime.parse(item['starts_at'] as String)
                      .add(shift)
                      .toUtc()
                      .toIso8601String(),
                  'ends_at': DateTime.parse(item['starts_at'] as String)
                      .add(shift)
                      .add(duration)
                      .toUtc()
                      .toIso8601String(),
                  'teacher': teacher.text,
                  'location': location.text,
                },
            ],
          },
        );
      } else {
        await widget.config.api.request(
          'PUT',
          '/groups/${widget.config.groupId}/lessons/${widget.lesson.id}',
          primary,
        );
      }
      widget.config.onCreated();
      if (mounted) Navigator.pop(context, true);
    } on ApiException catch (e) {
      error = e.message;
    } catch (_) {
      error =
          'Не удалось сохранить. Обновите расписание и проверьте результат.';
    }
    if (mounted) setState(() => busy = false);
  }

  @override
  void dispose() {
    teacher.dispose();
    location.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Изменить пару')),
    body: Padding(
      padding: const EdgeInsets.all(20),
      child: ListView(
        children: [
          Text(
            widget.lesson.subject,
            style: Theme.of(context).textTheme.titleLarge,
          ),
          const SizedBox(height: 12),
          const Text(
            'ДЗ останется прикреплённым к занятиям. Для повторяющихся пар выберите даты ниже.',
          ),
          if (start != null) ...[
            ListTile(
              title: const Text('Начало'),
              subtitle: Text(
                '${MaterialLocalizations.of(context).formatMediumDate(start!)} · ${TimeOfDay.fromDateTime(start!).format(context)}',
              ),
              onTap: busy ? null : selectStart,
            ),
            ListTile(
              title: const Text('Окончание'),
              subtitle: Text(TimeOfDay.fromDateTime(end!).format(context)),
              onTap: busy ? null : selectEnd,
            ),
            TextField(
              controller: teacher,
              decoration: const InputDecoration(labelText: 'Преподаватель'),
            ),
            if (alternatives.isNotEmpty) ...[
              const SizedBox(height: 16),
              const Text('Применить также к выбранным занятиям'),
              for (final item in alternatives)
                CheckboxListTile(
                  value: selected.contains(item['id']),
                  title: Text(
                    MaterialLocalizations.of(context).formatMediumDate(
                      DateTime.parse(item['starts_at'] as String).toLocal(),
                    ),
                  ),
                  onChanged: busy
                      ? null
                      : (checked) => setState(() {
                          if (checked == true) {
                            selected.add(item['id'] as String);
                          } else {
                            selected.remove(item['id']);
                          }
                        }),
                ),
            ],
            TextField(
              controller: location,
              decoration: const InputDecoration(
                labelText: 'Аудитория или ссылка',
              ),
            ),
            const SizedBox(height: 20),
            FilledButton(
              onPressed: busy ? null : save,
              child: const Text('Сохранить'),
            ),
          ],
          if (busy) const LinearProgressIndicator(),
          if (error != null)
            Text(
              error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
        ],
      ),
    ),
  );
}
