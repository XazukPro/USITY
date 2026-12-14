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
            ? 'Перед удалением старосте потребуется передать права. Передача прав и удаление аккаунта ещё не реализованы.'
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
          OutlinedButton(
            onPressed: busy ? null : logout,
            child: const Text('Выйти из аккаунта'),
          ),
          TextButton(
            onPressed: busy ? null : deleteInfo,
            style: TextButton.styleFrom(foregroundColor: p.dangerInk),
            child: const Text('Удалить аккаунт'),
          ),
        ],
      ),
    );
  }
}
