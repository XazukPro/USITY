import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../data/usity_api.dart';
import '../../theme/tokens.dart';

class TelegramPage extends StatefulWidget {
  const TelegramPage({super.key, required this.api, required this.groupId});
  final UsityApi api;
  final String groupId;

  @override
  State<TelegramPage> createState() => _TelegramPageState();
}

class _TelegramPageState extends State<TelegramPage> {
  bool? connected;
  bool busy = false;
  String? code, error;
  DateTime? expires;

  @override
  void initState() {
    super.initState();
    refresh();
  }

  Future<void> run(Future<void> Function() action) async {
    if (busy) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await action();
    } on ApiException catch (e) {
      error = e.message;
    } on Exception {
      error = 'Не удалось связаться с сервером.';
    }
    if (mounted) setState(() => busy = false);
  }

  Future<void> refresh() => run(() async {
    final result = await widget.api.telegramStatus(widget.groupId);
    connected = result['connected'] == true;
    if (connected!) {
      code = null;
      expires = null;
    }
  });

  Future<void> generate() => run(() async {
    final result = await widget.api.telegramCode(widget.groupId);
    code = result['code'] as String;
    expires = DateTime.tryParse(result['expires_at'] as String? ?? '')
        ?.toLocal();
  });

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Telegram')),
    body: ListView(
      padding: const EdgeInsets.all(Metrics.space5),
      children: [
        Text(
          connected == null
              ? 'Проверяем подключение…'
              : connected!
              ? 'Тема подключена'
              : 'Тема не подключена',
          style: Theme.of(context).textTheme.titleLarge,
        ),
        const SizedBox(height: Metrics.space4),
        if (connected != null) ...[
          const Text(
            'Добавьте @usitybot в учебную супергруппу. Откройте нужную тему и отправьте в неё команду подключения. После передачи прав новый староста может подтвердить управление этой темой.',
          ),
          const SizedBox(height: Metrics.space4),
          FilledButton(
            onPressed: busy ? null : generate,
            child: Text(
              code == null ? 'Получить код подключения' : 'Создать новый код',
            ),
          ),
          if (code != null) ...[
            const SizedBox(height: Metrics.space3),
            SelectableText(
              '/connect $code',
              key: const Key('telegram-command'),
            ),
            if (expires != null)
              Text(
                'Код действует до ${TimeOfDay.fromDateTime(expires!).format(context)}.',
              ),
            TextButton.icon(
              onPressed: busy
                  ? null
                  : () async {
                      await Clipboard.setData(
                        ClipboardData(text: '/connect $code'),
                      );
                      if (context.mounted) {
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('Команда скопирована')),
                        );
                      }
                    },
              icon: const Icon(Icons.copy),
              label: const Text('Скопировать команду'),
            ),
          ],
        ],
        const SizedBox(height: Metrics.space3),
        OutlinedButton(
          onPressed: busy ? null : refresh,
          child: const Text('Проверить подключение'),
        ),
        if (busy) const LinearProgressIndicator(),
        if (error != null)
          Text(
            error!,
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
      ],
    ),
  );
}
