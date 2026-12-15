import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:usity/data/usity_api.dart';
import 'package:usity/features/account/subject_aliases_page.dart';

void main() {
  testWidgets('owner saves alternative names for existing subject', (
    tester,
  ) async {
    Map<String, dynamic>? sent;
    final api = UsityApi(
      baseUrl: 'https://example.test',
      token: 'test',
      client: MockClient((r) async {
        sent = jsonDecode(r.body) as Map<String, dynamic>;
        return http.Response(
          jsonEncode({
            'subject_aliases': {'Дискра': sent!['aliases']},
          }),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: SubjectAliasesPage(
          api: api,
          profile: {
            'subject_names': ['Дискра'],
            'subject_aliases': {'Дискра': []},
          },
        ),
      ),
    );
    await tester.tap(find.byType(DropdownButtonFormField<String>));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Дискра').last);
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byType(TextField),
      'Дискретка, Дискретная математика',
    );
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
    expect(sent, {
      'subject': 'Дискра',
      'aliases': ['Дискретка', 'Дискретная математика'],
    });
    api.close();
  });
}
