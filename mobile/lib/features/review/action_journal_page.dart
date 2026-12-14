import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../data/usity_api.dart';
import '../../domain/schedule.dart';

String _label(String action) => switch (action) {
  'homework_published' => 'Опубликовано ДЗ',
  'homework_corrected' => 'Изменено ДЗ',
  'homework_cancelled' => 'Отменено ДЗ',
  'homework_restored' => 'Восстановлено ДЗ',
  'material_published' => 'Опубликован материал',
  'material_removed' => 'Удалён материал',
  'schedule_imported' => 'Импортировано расписание',
  _ => 'Событие',
};

String _agentLabel(Object? id) => switch (id) {
  'homework_detection' => 'Поиск ДЗ',
  'schedule_binding' => 'Привязка к расписанию',
  'duplicate_conflict' => 'Дубли и противоречия',
  'material_proposal' => 'Учебные материалы',
  'assignment_change' => 'Изменения и отмены',
  _ => 'Агент',
};

String _agentStatus(Object? status) => switch (status) {
  'proposed' => 'Есть предложение',
  'not_found' => 'Предложений нет',
  'error' => 'Ошибка обработки',
  _ => 'Нет данных',
};

class ActionJournalPage extends StatefulWidget {
  const ActionJournalPage({
    super.key,
    required this.api,
    required this.groupId,
    required this.lessons,
    this.subjectGroupCounts = const {},
  });
  final UsityApi api;
  final String groupId;
  final List<LessonOccurrence> lessons;
  final Map<String, int> subjectGroupCounts;
  @override
  State<ActionJournalPage> createState() => _ActionJournalPageState();
}

class _ActionJournalPageState extends State<ActionJournalPage> {
  late Future<List<dynamic>> entries = _load();
  Future<List<dynamic>> _load() async => await widget.api.request(
    'GET',
    '/groups/${widget.groupId}/action-journal',
  ) as List<dynamic>;
  void refresh() => setState(() => entries = _load());

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text('Журнал действий'),
      actions: [
        IconButton(
          onPressed: refresh,
          icon: const Icon(Icons.refresh),
          tooltip: 'Обновить',
        ),
      ],
    ),
    body: FutureBuilder<List<dynamic>>(
      future: entries,
      builder: (context, snapshot) {
        if (!snapshot.hasData && !snapshot.hasError) {
          return const Center(child: CircularProgressIndicator());
        }
        if (snapshot.hasError) return Center(child: Text('${snapshot.error}'));
        final items = snapshot.data!;
        if (items.isEmpty) return const Center(child: Text('Пока нет событий'));
        return ListView.separated(
          padding: const EdgeInsets.all(20),
          itemCount: items.length,
          separatorBuilder: (_, _) => const SizedBox(height: 12),
          itemBuilder: (context, index) {
            final event = Map<String, dynamic>.from(items[index] as Map);
            final details = Map<String, dynamic>.from(event['details'] as Map);
            return Card(
              child: ListTile(
                title: Text(_label(event['action'] as String)),
                subtitle: Text(
                  [
                    if (details['text'] != null) '${details['text']}',
                    if (details['title'] != null) '${details['title']}',
                    event['checked_at'] == null
                        ? 'Нужно проверить'
                        : 'Проверено',
                  ].join('\n'),
                ),
                trailing: const Icon(Icons.chevron_right),
                onTap: () async {
                  await Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => _ActionDetail(
                        api: widget.api,
                        groupId: widget.groupId,
                        eventId: event['id'] as String,
                        lessons: widget.lessons,
                        subjectGroupCounts: widget.subjectGroupCounts,
                      ),
                    ),
                  );
                  if (mounted) refresh();
                },
              ),
            );
          },
        );
      },
    ),
  );
}

class _ActionDetail extends StatefulWidget {
  const _ActionDetail({
    required this.api,
    required this.groupId,
    required this.eventId,
    required this.lessons,
    required this.subjectGroupCounts,
  });
  final UsityApi api;
  final String groupId, eventId;
  final List<LessonOccurrence> lessons;
  final Map<String, int> subjectGroupCounts;
  @override
  State<_ActionDetail> createState() => _ActionDetailState();
}

class _ActionDetailState extends State<_ActionDetail> {
  late Future<Map<String, dynamic>> event = _load();
  String get path =>
      '/groups/${widget.groupId}/action-journal/${widget.eventId}';
  Future<Map<String, dynamic>> _load() async =>
      Map<String, dynamic>.from(await widget.api.request('GET', path) as Map);
  Future<void> action(String suffix, [Map<String, dynamic>? body]) async {
    try {
      await widget.api.request('POST', '$path/$suffix', body);
      if (mounted) setState(() => event = _load());
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('$e')));
      }
    }
  }

  Future<void> edit(Map<String, dynamic> assignment) async {
    final controller = TextEditingController(
      text: assignment['text'] as String? ?? '',
    );
    String? lessonId = assignment['lesson_id'] as String?;
    var groups = (assignment['subgroups'] as List? ?? []).cast<int>().toSet();
    final result = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, update) {
          final selected = widget.lessons
              .where((item) => item.id == lessonId)
              .firstOrNull;
          final count = widget.subjectGroupCounts[selected?.subject] ?? 0;
          return AlertDialog(
            title: const Text('Изменить ДЗ'),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  TextField(
                    controller: controller,
                    minLines: 2,
                    maxLines: 5,
                    decoration: const InputDecoration(labelText: 'Задание'),
                  ),
                  DropdownButtonFormField<String>(
                    initialValue: selected?.id,
                    decoration: const InputDecoration(labelText: 'Пара'),
                    items: widget.lessons
                        .map(
                          (lesson) => DropdownMenuItem(
                            value: lesson.id,
                            child: Text(
                              '${lesson.subject} · ${lesson.date.day}.${lesson.date.month} · ${lesson.startTime}',
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                        )
                        .toList(),
                    onChanged: (value) => update(() {
                      if (value != lessonId) groups.clear();
                      lessonId = value;
                    }),
                  ),
                  if (count > 0) ...[
                    const Text('Подгруппы (без выбора — всем)'),
                    Wrap(
                      children: [
                        for (var i = 1; i <= count; i++)
                          FilterChip(
                            label: Text('$i'),
                            selected: groups.contains(i),
                            onSelected: (yes) => update(
                              () => yes ? groups.add(i) : groups.remove(i),
                            ),
                          ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('Назад'),
              ),
              FilledButton(
                onPressed: () {
                  if (lessonId == null || controller.text.trim().isEmpty) {
                    return;
                  }
                  Navigator.pop(context, {
                    'action': 'update',
                    'expected_version': assignment['version'],
                    'text': controller.text.trim(),
                    'lesson_id': lessonId,
                    'subgroups': groups.toList(),
                  });
                },
                child: const Text('Сохранить'),
              ),
            ],
          );
        },
      ),
    );
    controller.dispose();
    if (result != null) await action('homework', result);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Событие')),
    body: FutureBuilder<Map<String, dynamic>>(
      future: event,
      builder: (context, snapshot) {
        if (!snapshot.hasData && !snapshot.hasError) {
          return const Center(child: CircularProgressIndicator());
        }
        if (snapshot.hasError) return Center(child: Text('${snapshot.error}'));
        final value = snapshot.data!;
        final details = Map<String, dynamic>.from(
          value['details'] as Map? ?? {},
        );
        final assignment = value['assignment'] is Map
            ? Map<String, dynamic>.from(value['assignment'] as Map)
            : null;
        final draft = value['draft'] as Map?;
        final source = draft?['source_context'] as Map?;
        final messages = source?['messages'] as List? ?? [];
        final proposalSet = draft?['proposal_set'] as Map?;
        final runs = proposalSet?['runs'] as List? ?? [];
        final lesson = assignment == null
            ? null
            : widget.lessons
                  .where((item) => item.id == assignment['lesson_id'])
                  .firstOrNull;
        return ListView(
          padding: const EdgeInsets.all(20),
          children: [
            Text(
              _label(value['action'] as String),
              style: Theme.of(context).textTheme.titleLarge,
            ),
            const SizedBox(height: 12),
            Text(
              value['actor'] == 'system'
                  ? 'Выполнено автоматически'
                  : 'Изменено администратором',
            ),
            if (value['created_at'] is String)
              Text('Время: ${value['created_at']}'),
            if (details['text'] is String)
              Text('На момент события: ${details['text']}'),
            if (details['previous'] is Map &&
                (details['previous'] as Map)['text'] is String)
              Text('Было: ${(details['previous'] as Map)['text']}'),
            const SizedBox(height: 8),
            if (assignment != null) ...[
              Text('ДЗ: ${assignment['text']}'),
              if (lesson != null)
                Text(
                  'Предмет: ${lesson.subject} · ${lesson.date.day}.${lesson.date.month} · ${lesson.startTime}',
                ),
              if ((assignment['subgroups'] as List? ?? []).isNotEmpty)
                Text(
                  'Подгруппы: ${(assignment['subgroups'] as List).join(', ')}',
                ),
            ] else if (details['title'] != null)
              Text('${details['title']}'),
            const SizedBox(height: 20),
            const Text('Исходные сообщения'),
            for (final item in messages)
              if (item is Map) ...[
                if (item['text'] is String &&
                    (item['text'] as String).isNotEmpty)
                  Text(item['text'] as String),
                if (item['ocr_raw'] is String)
                  Text('Текст с фото: ${item['ocr_raw']}'),
                if (item['id'] is int &&
                    draft?['id'] is String &&
                    (item['attachments'] as List? ?? []).any(
                      (a) => a is Map && a['kind'] == 'photo',
                    ))
                  _JournalPhoto(
                    api: widget.api,
                    groupId: widget.groupId,
                    draftId: draft!['id'] as String,
                    messageId: item['id'] as int,
                  ),
              ],
            if (runs.isNotEmpty)
              ExpansionTile(
                title: const Text('Результаты AI-агентов'),
                children: [
                  for (final run in runs)
                    if (run is Map)
                      ExpansionTile(
                        title: Text(_agentLabel(run['agent_id'])),
                        subtitle: Text(_agentStatus(run['status'])),
                        children: [
                          for (final proposal
                              in (run['proposals'] as List? ?? []))
                            if (proposal is Map)
                              ListTile(
                                title: Text(
                                  '${proposal['reason'] ?? 'Предложение'}',
                                ),
                                subtitle: proposal['fields'] is Map
                                    ? Text(
                                        (proposal['fields'] as Map).entries
                                            .where(
                                              (entry) =>
                                                  entry.value != null &&
                                                  [
                                                    'text',
                                                    'new_text',
                                                    'new_due_date',
                                                    'kind',
                                                  ].contains(entry.key),
                                            )
                                            .map((entry) => '${entry.value}')
                                            .join(' · '),
                                      )
                                    : null,
                              ),
                        ],
                      ),
                ],
              ),
            const SizedBox(height: 20),
            if (assignment != null && assignment['cancelled'] != true) ...[
              OutlinedButton(
                onPressed: () => edit(assignment),
                child: const Text('Изменить ДЗ'),
              ),
              OutlinedButton(
                onPressed: () async {
                  final confirmed = await showDialog<bool>(
                    context: context,
                    builder: (context) => AlertDialog(
                      title: const Text('Отменить ДЗ?'),
                      content: const Text('Задание исчезнет у студентов.'),
                      actions: [
                        TextButton(
                          onPressed: () => Navigator.pop(context, false),
                          child: const Text('Назад'),
                        ),
                        FilledButton(
                          onPressed: () => Navigator.pop(context, true),
                          child: const Text('Отменить ДЗ'),
                        ),
                      ],
                    ),
                  );
                  if (confirmed == true) {
                    await action('homework', {
                      'action': 'cancel',
                      'expected_version': assignment['version'],
                    });
                  }
                },
                child: const Text('Отменить ДЗ'),
              ),
            ],
            if (assignment != null && assignment['cancelled'] == true)
              OutlinedButton(
                onPressed: () => action('homework', {
                  'action': 'restore',
                  'expected_version': assignment['version'],
                }),
                child: const Text('Восстановить ДЗ'),
              ),
            if (value['action'] == 'material_published')
              OutlinedButton(
                onPressed: () async {
                  final confirmed = await showDialog<bool>(
                    context: context,
                    builder: (context) => AlertDialog(
                      title: const Text('Удалить материал?'),
                      content: const Text('Материал исчезнет у студентов.'),
                      actions: [
                        TextButton(
                          onPressed: () => Navigator.pop(context, false),
                          child: const Text('Назад'),
                        ),
                        FilledButton(
                          onPressed: () => Navigator.pop(context, true),
                          child: const Text('Удалить'),
                        ),
                      ],
                    ),
                  );
                  if (confirmed == true) await action('material/remove');
                },
                child: const Text('Удалить материал'),
              ),
            if (value['checked_by'] == null)
              FilledButton(
                onPressed: () => action('checked'),
                child: const Text('Отметить проверенным'),
              )
            else
              const Text('Проверено'),
          ],
        );
      },
    ),
  );
}

class _JournalPhoto extends StatefulWidget {
  const _JournalPhoto({
    required this.api,
    required this.groupId,
    required this.draftId,
    required this.messageId,
  });
  final UsityApi api;
  final String groupId, draftId;
  final int messageId;
  @override
  State<_JournalPhoto> createState() => _JournalPhotoState();
}

class _JournalPhotoState extends State<_JournalPhoto> {
  Future<Uint8List>? image;
  @override
  Widget build(BuildContext context) => image == null
      ? TextButton(
          onPressed: () => setState(
            () => image = widget.api.reviewPhoto(
              widget.groupId,
              widget.draftId,
              widget.messageId,
            ),
          ),
          child: const Text('Показать фото'),
        )
      : FutureBuilder<Uint8List>(
          future: image,
          builder: (context, snapshot) {
            if (snapshot.hasError) {
              return const Text('Не удалось загрузить фото');
            }
            if (!snapshot.hasData) return const CircularProgressIndicator();
            return Image.memory(snapshot.data!);
          },
        );
}
