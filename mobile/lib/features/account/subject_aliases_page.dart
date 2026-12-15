import 'package:flutter/material.dart';

import '../../data/usity_api.dart';
import '../../theme/tokens.dart';

class SubjectAliasesPage extends StatefulWidget {
  const SubjectAliasesPage({
    super.key,
    required this.api,
    required this.profile,
  });
  final UsityApi api;
  final Map<String, dynamic> profile;
  @override
  State<SubjectAliasesPage> createState() => _SubjectAliasesPageState();
}

class _SubjectAliasesPageState extends State<SubjectAliasesPage> {
  final aliases = TextEditingController();
  String? subject, error;
  bool busy = false;
  late Map<String, dynamic> catalog = Map<String, dynamic>.from(
    widget.profile['subject_aliases'] as Map? ?? {},
  );

  void select(String? value) {
    setState(() {
      subject = value;
      aliases.text = (catalog[value] as List? ?? []).join(', ');
      error = null;
    });
  }

  Future<void> save() async {
    if (subject == null || busy) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final values = aliases.text
          .split(',')
          .map((s) => s.trim())
          .where((s) => s.isNotEmpty)
          .toList();
      final result = await widget.api.setSubjectAliases(subject!, values);
      catalog = Map<String, dynamic>.from(result['subject_aliases'] as Map);
      widget.profile['subject_aliases'] = catalog;
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('Сокращения сохранены')));
      }
    } on ApiException catch (e) {
      error = e.message;
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  void dispose() {
    aliases.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Названия предметов')),
    body: ListView(
      padding: const EdgeInsets.all(Metrics.space5),
      children: [
        const Text(
          'Добавьте сокращения и другие названия через запятую. Они помогут находить предмет в сообщениях.',
        ),
        const SizedBox(height: Metrics.space4),
        DropdownButtonFormField<String>(
          initialValue: subject,
          isExpanded: true,
          decoration: const InputDecoration(labelText: 'Предмет'),
          items: [
            for (final name
                in (widget.profile['subject_names'] as List? ?? [])
                    .cast<String>())
              DropdownMenuItem(value: name, child: Text(name)),
          ],
          onChanged: busy ? null : select,
        ),
        const SizedBox(height: Metrics.space4),
        TextField(
          controller: aliases,
          enabled: subject != null && !busy,
          decoration: const InputDecoration(
            labelText: 'Другие названия',
            hintText: 'Дискретка, дискретная математика',
          ),
        ),
        const SizedBox(height: Metrics.space4),
        FilledButton(
          onPressed: busy || subject == null ? null : save,
          child: const Text('Сохранить'),
        ),
        if (error != null)
          Text(
            error!,
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
      ],
    ),
  );
}
