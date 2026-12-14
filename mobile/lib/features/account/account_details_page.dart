import 'package:flutter/material.dart';

import '../../data/usity_api.dart';
import '../../theme/tokens.dart';

class AccountDetailsPage extends StatefulWidget {
  const AccountDetailsPage({
    super.key,
    required this.profile,
    required this.api,
  });

  final Map<String, dynamic> profile;
  final UsityApi api;

  @override
  State<AccountDetailsPage> createState() => _AccountDetailsPageState();
}

class _AccountDetailsPageState extends State<AccountDetailsPage> {
  bool busy = false;

  Future<void> transferOwnership() async {
    setState(() => busy = true);
    try {
      final result = await widget.api.request(
        'GET',
        '/account/ownership-candidates',
      );
      if (!mounted) return;
      final candidates = (result as List).cast<Map<String, dynamic>>();
      final candidate = await showDialog<Map<String, dynamic>>(
        context: context,
        builder: (context) => SimpleDialog(
          title: const Text('Выберите нового старосту'),
          children: [
            if (candidates.isEmpty)
              const Padding(
                padding: EdgeInsets.all(16),
                child: Text('В группе пока нет других участников.'),
              ),
            for (final item in candidates)
              SimpleDialogOption(
                onPressed: () => Navigator.pop(context, item),
                child: Text(item['email'] as String),
              ),
          ],
        ),
      );
      if (candidate == null || !mounted) return;
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('Передать права?'),
          content: Text(
            '${candidate['email']} станет старостой, а вы — администратором.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text('Передать'),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
      final profile = await widget.api.request(
        'POST',
        '/account/transfer-ownership',
        {'user_id': candidate['user_id']},
      );
      widget.profile.addAll(Map<String, dynamic>.from(profile as Map));
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('Права переданы.')));
        Navigator.pop(context, false);
      }
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(
              'Не удалось передать права. Обновите экран и проверьте результат.',
            ),
          ),
        );
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> logout() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Выйти из аккаунта?'),
        content: const Text('Для повторного входа потребуется код из письма.'),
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
    if (confirmed != true || !mounted) return;
    setState(() => busy = true);
    try {
      await widget.api.logout();
      if (mounted) Navigator.pop(context, true);
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(
              'Не удалось выйти. Проверьте соединение и повторите.',
            ),
          ),
        );
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> deleteInfo() => showDialog<void>(
    context: context,
    builder: (context) => AlertDialog(
      title: const Text('Удаление аккаунта пока недоступно'),
      content: Text(
        widget.profile['role'] == 'owner'
            ? 'Перед удалением старосте потребуется передать права. Удаление аккаунта ещё не реализовано.'
            : 'Безопасное удаление аккаунта и личных данных ещё не реализовано.',
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Понятно'),
        ),
      ],
    ),
  );

  Future<void> deleteAccount() async {
    if (widget.profile['role'] == 'owner') return deleteInfo();
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Удалить аккаунт?'),
        content: const Text(
          'Личные задачи и материалы будут удалены, вы выйдете из группы.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Отмена'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Удалить'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() => busy = true);
    try {
      await widget.api.request('DELETE', '/account');
      if (mounted) Navigator.pop(context, 'deleted');
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(
              'Не удалось удалить аккаунт. Проверьте соединение и повторите.',
            ),
          ),
        );
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = Palette.of(context);
    final name = widget.profile['name'];
    final role = switch (widget.profile['role']) {
      'owner' => 'Староста',
      'admin' => 'Администратор',
      'student' => 'Студент',
      _ => 'Не указана',
    };
    Widget field(String label, String value) => ListTile(
      title: Text(label, style: TypeScale.caption.copyWith(color: p.inkMuted)),
      subtitle: Text(value, style: TypeScale.bodyStrong.copyWith(color: p.ink)),
    );
    return Scaffold(
      appBar: AppBar(title: const Text('Аккаунт')),
      body: ListView(
        padding: const EdgeInsets.all(Metrics.space5),
        children: [
          Material(
            color: p.surface,
            borderRadius: BorderRadius.circular(Metrics.space6),
            child: Column(
              children: [
                field(
                  'Группа',
                  widget.profile['group_name'] as String? ?? 'Не указана',
                ),
                field(
                  'Имя',
                  name is String && name.trim().isNotEmpty
                      ? name
                      : 'Не указано',
                ),
                field(
                  'Почта',
                  widget.profile['email'] as String? ?? 'Не указана',
                ),
                field('Роль', role),
              ],
            ),
          ),
          const SizedBox(height: Metrics.space4),
          if (widget.profile['role'] == 'owner')
            OutlinedButton(
              onPressed: busy ? null : transferOwnership,
              child: const Text('Передать права старосты'),
            ),
          OutlinedButton(
            onPressed: busy ? null : logout,
            child: const Text('Выйти из аккаунта'),
          ),
          TextButton(
            onPressed: busy ? null : deleteAccount,
            style: TextButton.styleFrom(foregroundColor: p.dangerInk),
            child: const Text('Удалить аккаунт'),
          ),
        ],
      ),
    );
  }
}
