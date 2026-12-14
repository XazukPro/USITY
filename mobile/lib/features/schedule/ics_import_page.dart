import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';

import '../../data/usity_api.dart';
import '../../domain/group_setup.dart';
import '../../theme/tokens.dart';

class IcsImportPage extends StatefulWidget {
  const IcsImportPage({
    super.key,
    required this.api,
    this.groupId,
    this.groupSetup,
  }) : assert((groupId == null) != (groupSetup == null));
  final UsityApi api;
  final String? groupId;
  final GroupSetup? groupSetup;
  @override
  State<IcsImportPage> createState() => _IcsImportPageState();
}

class _IcsImportPageState extends State<IcsImportPage> {
  bool busy = false;
  String? error;

  Future<void> pick() async {
    try {
      final file = await FilePicker.pickFile(
        type: FileType.custom,
        allowedExtensions: ['ics'],
      );
      if (file == null || !mounted) return;
      final size = file.lengthSync();
      if (size != null && (size <= 0 || size > 2000000)) {
        setState(() => error = 'Выберите непустой файл ICS размером до 2 МБ.');
        return;
      }
      setState(() {
        busy = true;
        error = null;
      });
      final builder = BytesBuilder(copy: false);
      await for (final chunk in file.readAsByteStream()) {
        if (builder.length + chunk.length > 2000000) {
          throw const FormatException('Файл больше 2 МБ.');
        }
        builder.add(chunk);
      }
      final bytes = builder.takeBytes();
      if (bytes.isEmpty || (size != null && bytes.length != size)) {
        throw const FormatException('Не удалось прочитать файл.');
      }
      final content = base64Encode(bytes);
      final preview = Map<String, dynamic>.from(
        await widget.api.request(
          'POST',
          widget.groupSetup == null
              ? '/groups/${widget.groupId}/schedule-import/preview'
              : '/account/group-import/preview',
          {'content': content},
        ) as Map,
      );
      if (!mounted) return;
      final applied = await Navigator.of(context).push<bool>(
        MaterialPageRoute(
          builder: (_) => IcsPreviewPage(
            api: widget.api,
            groupId: widget.groupId,
            groupSetup: widget.groupSetup,
            content: content,
            preview: preview,
          ),
        ),
      );
      if (applied == true && mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) {
        setState(
          () => error = e is ApiException && e.detail is String
              ? e.detail as String
              : 'Не удалось прочитать файл или получить предпросмотр.',
        );
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Импорт расписания')),
    body: ListView(
      padding: const EdgeInsets.all(Metrics.space5),
      children: [
        const Text(
          'Выберите файл .ics из университетского приложения. Проверьте занятия перед импортом.',
        ),
        const SizedBox(height: Metrics.space4),
        Text(
          widget.groupSetup == null
              ? 'Существующие пары и прикреплённые ДЗ сохранятся. Совпадающие или отличающиеся пары не заменяются автоматически.'
              : 'Группа и расписание будут созданы после проверки и подтверждения.',
        ),
        const SizedBox(height: Metrics.space5),
        FilledButton(
          onPressed: busy ? null : pick,
          child: Text(busy ? 'Читаем файл…' : 'Выбрать файл ICS'),
        ),
        if (error != null) ...[
          const SizedBox(height: Metrics.space3),
          Text(error!, style: TextStyle(color: Palette.of(context).dangerInk)),
        ],
      ],
    ),
  );
}

class IcsPreviewPage extends StatefulWidget {
  const IcsPreviewPage({
    super.key,
    required this.api,
    this.groupId,
    this.groupSetup,
    required this.content,
    required this.preview,
  });
  final UsityApi api;
  final String? groupId;
  final GroupSetup? groupSetup;
  final String content;
  final Map<String, dynamic> preview;
  @override
  State<IcsPreviewPage> createState() => _IcsPreviewPageState();
}

class _IcsPreviewPageState extends State<IcsPreviewPage> {
  late final List<Map<String, dynamic>> series = (jsonDecode(
    jsonEncode(widget.preview['series']),
  ) as List).map((item) => Map<String, dynamic>.from(item as Map)).toList();
  final importId = const Uuid().v4();
  bool busy = false;
  String? error;
  Map<String, dynamic>? result;

  Future<void> openSeries(int index) async {
    final updated = await Navigator.of(context).push<Map<String, dynamic>>(
      MaterialPageRoute(
        builder: (_) => _SeriesEditor(
          item: series[index],
          subjects: (widget.preview['subjects'] as List? ?? []).cast<String>(),
        ),
      ),
    );
    if (updated != null && mounted) {
      setState(() {
        series[index] = updated;
        error = null;
      });
    }
  }

  Future<void> publish() async {
    final selected = series.where((s) => s['selected'] == true).toList();
    if (selected.isEmpty) {
      setState(() => error = 'Выберите хотя бы одно занятие.');
      return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    final payload = <String, dynamic>{
      'content': widget.content,
      'import_id': importId,
      'series': series,
    };
    try {
      final setup = widget.groupSetup;
      if (setup != null) {
        final semesterStart = setup.start.toIso8601String().substring(0, 10);
        final semesterEnd = setup.end.toIso8601String().substring(0, 10);
        final selectedDates = selected.expand(
          (item) => (item['occurrences'] as List).where(
            (entry) => (entry as Map)['selected'] != false,
          ),
        );
        final count = selected.fold<int>(
          0,
          (total, item) =>
              total +
              (item['occurrences'] as List)
                  .where((entry) => (entry as Map)['selected'] != false)
                  .length,
        );
        if (count == 0) {
          setState(() => error = 'Выберите хотя бы одно занятие с датой.');
          return;
        }
        final outside = selectedDates.where((entry) {
          final date = ((entry as Map)['start'] as String).substring(0, 10);
          return date.compareTo(semesterStart) < 0 ||
              date.compareTo(semesterEnd) > 0;
        }).length;
        final agree = await showDialog<bool>(
          context: context,
          builder: (context) => AlertDialog(
            title: const Text('Создать группу?'),
            content: Text(
              'Группа «${setup.name.trim()}». Выбрано занятий: $count.'
              '${outside > 0 ? '\nВне дат семестра: $outside. Они тоже будут добавлены; при необходимости вернитесь и измените даты семестра.' : ''}'
              '\nПроверьте даты и названия перед созданием.',
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(context, false),
                child: const Text('Назад'),
              ),
              FilledButton(
                onPressed: () => Navigator.pop(context, true),
                child: const Text('Создать группу'),
              ),
            ],
          ),
        );
        if (agree != true || !mounted) return;
        payload.addAll({
          'name': setup.name.trim(),
          'start': setup.start.toIso8601String().substring(0, 10),
          'end': setup.end.toIso8601String().substring(0, 10),
          'alternating': setup.alternating,
        });
        await widget.api.request('POST', '/account/group-import', payload);
        if (mounted) Navigator.pop(context, true);
        return;
      }
      payload['preview_version'] = widget.preview['preview_version'];
      final compared = Map<String, dynamic>.from(
        await widget.api.request(
          'POST',
          '/groups/${widget.groupId}/schedule-import/compare',
          payload,
        ) as Map,
      );
      if (!mounted) return;
      final conflicts = (compared['conflict_examples'] as List? ?? []);
      final agree = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('Применить импорт?'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('Новых занятий: ${compared['created']}'),
                Text('Уже совпадают: ${compared['unchanged']}'),
                Text(
                  'Отличаются и не будут заменены: ${compared['conflicts']}',
                ),
                const SizedBox(height: 8),
                const Text('Существующие пары и ДЗ не удаляются.'),
                if ((compared['conflicts'] as int) > conflicts.length)
                  const Text('Показаны первые 30 расхождений.'),
                for (final item in conflicts)
                  if (item is Map)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Text(
                        '${item['subject']} · ${item['start']}\n'
                        'Сейчас: ${item['existing_teacher']}, ${item['existing_location']}\n'
                        'В файле: ${item['incoming_teacher']}, ${item['incoming_location']}\n'
                        'Тип: ${item['existing_kind']} → ${item['incoming_kind']}',
                      ),
                    ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Назад'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text('Применить'),
            ),
          ],
        ),
      );
      if (agree != true || !mounted) return;
      final value = await widget.api.request(
        'POST',
        '/groups/${widget.groupId}/schedule-import/publish',
        payload,
      );
      if (mounted) {
        setState(() => result = Map<String, dynamic>.from(value as Map));
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(
          () => error = e.detail is String ? e.detail as String : e.message,
        );
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (result != null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Импорт завершён')),
        body: ListView(
          padding: const EdgeInsets.all(Metrics.space5),
          children: [
            Text('Добавлено занятий: ${result!['created']}'),
            Text('Совпало без изменений: ${result!['unchanged']}'),
            Text('Отличаются и не заменены: ${result!['conflicts']}'),
            const SizedBox(height: Metrics.space4),
            const Text(
              'Проверьте расписание. Конфликтующие занятия остались без изменений.',
            ),
            const SizedBox(height: Metrics.space5),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text('Готово'),
            ),
          ],
        ),
      );
    }
    return Scaffold(
      appBar: AppBar(title: const Text('Предпросмотр импорта')),
      body: ListView(
        padding: const EdgeInsets.all(Metrics.space5),
        children: [
          Text(
            'Найдено записей: ${series.length} · занятий: ${widget.preview['occurrence_count']}',
          ),
          const SizedBox(height: Metrics.space2),
          Text(
            widget.groupSetup == null
                ? 'Проверьте записи и при необходимости исправьте данные. Тип занятия можно оставить неуказанным. Совпадения и ДЗ не изменятся.'
                : 'Проверьте и исправьте записи, снимите ненужные даты. Тип занятия можно оставить неуказанным.',
          ),
          for (final warning in (widget.preview['warnings'] as List? ?? []))
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '$warning',
                style: TextStyle(color: Palette.of(context).warningInk),
              ),
            ),
          const SizedBox(height: Metrics.space4),
          for (var i = 0; i < series.length; i++)
            Card(
              child: ListTile(
                leading: Checkbox(
                  value: series[i]['selected'] == true,
                  onChanged: busy
                      ? null
                      : (value) => setState(
                          () => series[i]['selected'] = value == true,
                        ),
                ),
                title: Text('${series[i]['subject']}'),
                subtitle: Text(
                  [
                    '${(series[i]['occurrences'] as List).length} занятий',
                    if ((series[i]['occurrences'] as List).isNotEmpty)
                      ((series[i]['occurrences'] as List).first as Map)['start']
                          .toString()
                          .substring(0, 16)
                          .replaceFirst('T', ' · '),
                    if ((series[i]['teacher'] as String).isNotEmpty)
                      '${series[i]['teacher']}',
                    if ((series[i]['location'] as String).isNotEmpty)
                      '${series[i]['location']}',
                    if (series[i]['subgroup'] != null)
                      'подгруппа ${series[i]['subgroup']}',
                    if (series[i]['kind'] == null) 'Тип не указан',
                    if ((series[i]['existing_count'] as int? ?? 0) > 0)
                      'Совпадения до правок: ${series[i]['existing_count']}',
                  ].join(' · '),
                ),
                trailing: const Icon(Icons.chevron_right),
                onTap: busy ? null : () => openSeries(i),
              ),
            ),
          if (error != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: Text(
                error!,
                style: TextStyle(color: Palette.of(context).dangerInk),
              ),
            ),
          const SizedBox(height: Metrics.space4),
          FilledButton(
            onPressed: busy ? null : publish,
            child: Text(
              busy
                  ? 'Импортируем…'
                  : widget.groupSetup == null
                  ? 'Импортировать'
                  : 'Продолжить',
            ),
          ),
        ],
      ),
    );
  }
}

class _SeriesEditor extends StatefulWidget {
  const _SeriesEditor({required this.item, required this.subjects});
  final Map<String, dynamic> item;
  final List<String> subjects;
  @override
  State<_SeriesEditor> createState() => _SeriesEditorState();
}

class _SeriesEditorState extends State<_SeriesEditor> {
  late final Map<String, dynamic> item = Map<String, dynamic>.from(
    jsonDecode(jsonEncode(widget.item)) as Map,
  );
  late final TextEditingController subject = TextEditingController(
    text: item['subject'] as String,
  );
  late final TextEditingController teacher = TextEditingController(
    text: item['teacher'] as String,
  );
  late final TextEditingController location = TextEditingController(
    text: item['location'] as String,
  );
  late final TextEditingController subgroup = TextEditingController(
    text: item['subgroup']?.toString() ?? '',
  );
  late final List<Map<String, dynamic>> dates = (item['occurrences'] as List)
      .map((o) => Map<String, dynamic>.from(o as Map))
      .toList();
  late final TextEditingController start = TextEditingController(
    text: dates.isEmpty
        ? ''
        : (dates.first['start'] as String).substring(11, 16),
  );
  late final TextEditingController end = TextEditingController(
    text: dates.isEmpty ? '' : (dates.first['end'] as String).substring(11, 16),
  );
  String? kind, error;
  @override
  void initState() {
    super.initState();
    kind = widget.item['kind'] as String?;
  }

  @override
  void dispose() {
    subject.dispose();
    teacher.dispose();
    location.dispose();
    subgroup.dispose();
    start.dispose();
    end.dispose();
    super.dispose();
  }

  bool validTime(String value) {
    final match = RegExp(r'^(\d{2}):(\d{2})$').firstMatch(value);
    return match != null &&
        int.parse(match[1]!) < 24 &&
        int.parse(match[2]!) < 60;
  }

  String timeAt(String value, String clock) =>
      '${value.substring(0, 11)}$clock${value.substring(16)}';
  Future<void> changeDate(int index) async {
    final oldStart = dates[index]['start'] as String;
    final oldEnd = dates[index]['end'] as String;
    final current = DateTime.parse(oldStart.substring(0, 10));
    final next = await showDatePicker(
      context: context,
      initialDate: current,
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (next == null) return;
    String dateString(DateTime d) =>
        '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
    final endOffset = DateTime.parse(oldEnd.substring(0, 10))
        .difference(current)
        .inDays;
    setState(() {
      dates[index]['start'] = '${dateString(next)}${oldStart.substring(10)}';
      dates[index]['end'] =
          '${dateString(next.add(Duration(days: endOffset)))}${oldEnd.substring(10)}';
    });
  }

  void save() {
    final group = subgroup.text.trim().isEmpty
        ? null
        : int.tryParse(subgroup.text.trim());
    if (subject.text.trim().isEmpty ||
        (subgroup.text.trim().isNotEmpty &&
            (group == null || group < 1 || group > 100)) ||
        (dates.isNotEmpty &&
            (!validTime(start.text) ||
                !validTime(end.text) ||
                start.text.compareTo(end.text) >= 0))) {
      setState(() => error = 'Проверьте название, подгруппу и время занятия.');
      return;
    }
    item.addAll({
      'subject': subject.text.trim(),
      'teacher': teacher.text.trim(),
      'location': location.text.trim(),
      'subgroup': group,
      'kind': kind,
      'occurrences': [
        for (final entry in dates)
          {
            ...entry,
            'start': timeAt(entry['start'] as String, start.text),
            'end': timeAt(entry['end'] as String, end.text),
          },
      ],
    });
    Navigator.pop(context, item);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Данные занятия')),
    body: ListView(
      padding: const EdgeInsets.all(Metrics.space5),
      children: [
        Text('В файле: ${item['source_name']}'),
        TextField(
          key: const Key('ics-subject'),
          controller: subject,
          decoration: const InputDecoration(labelText: 'Предмет'),
        ),
        if (widget.subjects.isNotEmpty)
          DropdownButtonFormField<String>(
            decoration: const InputDecoration(
              labelText: 'Выбрать существующий предмет',
            ),
            items: [
              for (final s in widget.subjects)
                DropdownMenuItem(
                  value: s,
                  child: Text(s, overflow: TextOverflow.ellipsis),
                ),
            ],
            onChanged: (value) {
              if (value != null) setState(() => subject.text = value);
            },
          ),
        TextField(
          controller: teacher,
          decoration: const InputDecoration(labelText: 'Преподаватель'),
        ),
        TextField(
          controller: location,
          decoration: const InputDecoration(labelText: 'Аудитория или ссылка'),
        ),
        TextField(
          controller: subgroup,
          keyboardType: TextInputType.number,
          decoration: const InputDecoration(labelText: 'Подгруппа (если есть)'),
        ),
        DropdownButtonFormField<String>(
          key: const Key('ics-kind'),
          initialValue: kind ?? '',
          decoration: const InputDecoration(labelText: 'Тип занятия'),
          items: const [
            DropdownMenuItem(value: '', child: Text('Не указан')),
            DropdownMenuItem(value: 'lecture', child: Text('Лекция')),
            DropdownMenuItem(value: 'seminar', child: Text('Практика')),
            DropdownMenuItem(value: 'lab', child: Text('Лабораторная')),
          ],
          onChanged: (value) =>
              setState(() => kind = value == '' ? null : value),
        ),
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: start,
                decoration: const InputDecoration(labelText: 'Начало, ЧЧ:ММ'),
              ),
            ),
            const SizedBox(width: 16),
            Expanded(
              child: TextField(
                controller: end,
                decoration: const InputDecoration(
                  labelText: 'Окончание, ЧЧ:ММ',
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: Metrics.space4),
        if ((item['excluded_dates'] as List? ?? []).isNotEmpty)
          Text(
            'Исключённые даты: ${(item['excluded_dates'] as List).map((value) => value.toString().substring(0, 10)).join(', ')}',
          ),
        ExpansionTile(
          title: Text('Даты занятий · ${dates.length}'),
          subtitle: const Text(
            'Нажмите на дату, чтобы изменить; снимите отметку, чтобы пропустить',
          ),
          children: [
            for (var i = 0; i < dates.length; i++)
              ListTile(
                leading: Checkbox(
                  value: dates[i]['selected'] != false,
                  onChanged: (value) =>
                      setState(() => dates[i]['selected'] = value == true),
                ),
                title: Text((dates[i]['start'] as String).substring(0, 10)),
                trailing: const Icon(Icons.edit_calendar_outlined),
                onTap: () => changeDate(i),
              ),
          ],
        ),
        if (error != null)
          Text(error!, style: TextStyle(color: Palette.of(context).dangerInk)),
        const SizedBox(height: Metrics.space4),
        FilledButton(onPressed: save, child: const Text('Сохранить')),
      ],
    ),
  );
}
