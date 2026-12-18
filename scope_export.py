"""Deterministic local JSON interchange, version comparison and Markdown."""

from __future__ import annotations

from copy import deepcopy
import json
import re

from scope_math import (ScopeError, approved_addition_sources, calculate_ledger, format_fixed,
                        removal_source, summarize)


MAX_BACKUP_BYTES = 8 * 1024 * 1024
_AMOUNT_KEYS = ('baseline', 'approved', 'pending', 'rejected', 'total')
UNIT_LABELS = {'hour': 'ч', 'item': 'шт.', 'fixed': 'работа'}
_STATUS = {'proposed': 'предложен', 'approved': 'одобрен', 'rejected': 'отклонён'}
_ACTION = {
    'baseline-updated': 'Базовая смета обновлена',
    'baseline-frozen': 'Базовая смета зафиксирована',
    'change-proposed': 'Предложено изменение',
    'change-approved': 'Изменение одобрено',
    'change-rejected': 'Изменение отклонено',
}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ScopeError("В копии JSON есть повторяющиеся поля.")
        result[key] = value
    return result


def _reject_constant(_):
    raise ScopeError("Копия содержит недопустимое числовое значение.")


def decode_backup(raw, validate_state) -> dict:
    """Normalize a local backup through the store's one schema validator."""
    if not isinstance(raw, (bytes, str)) or len(raw) > MAX_BACKUP_BYTES:
        raise ScopeError("Копия должна быть файлом JSON не больше 8 МиБ.")
    try:
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8-sig')
        else:
            if len(raw.encode('utf-8')) > MAX_BACKUP_BYTES:
                raise ScopeError("Копия должна быть файлом JSON не больше 8 МиБ.")
            raw = raw.removeprefix('\ufeff')
        value = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except ScopeError:
        raise
    except (ValueError, RecursionError):
        raise ScopeError("Не удалось прочитать копию: ожидается корректный JSON в UTF-8.") from None
    if not isinstance(value, dict):
        raise ScopeError("Копия должна содержать один объект рабочего пространства.")
    # JSON's escaped lone surrogates parse but cannot enter UTF-8 workspace storage.
    try:
        json.dumps(value, ensure_ascii=False).encode('utf-8')
    except (UnicodeError, RecursionError):
        raise ScopeError("Копия содержит некорректный символ Unicode.") from None
    return validate_state(value)


def encode_backup(state: dict) -> str:
    """Write portable exact data; hide computed summary and cap valid output."""
    payload = {key: value for key, value in state.items() if key != 'summary'}
    try:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n'
        size = len(body.encode('utf-8'))
    except (ValueError, TypeError, RecursionError):
        raise ScopeError("Не удалось сохранить копию рабочего пространства.") from None
    if size > MAX_BACKUP_BYTES:
        raise ScopeError("Копия рабочего пространства превышает предел 8 МиБ.")
    return body


def _compare_rows(before, after):
    old = {row['id']: row for row in before}
    new = {row['id']: row for row in after}
    return {
        'added': [deepcopy(row) for row in after if row['id'] not in old],
        'removed': [deepcopy(row) for row in before if row['id'] not in new],
        'updated': [
            {'id': row['id'], 'fields': sorted(key for key in old[row['id']].keys() | row.keys()
                                               if old[row['id']].get(key) != row.get(key)),
             'before': deepcopy(old[row['id']]), 'after': deepcopy(row)}
            for row in after if row['id'] in old and old[row['id']] != row
        ],
        'orderChanged': [row['id'] for row in before if row['id'] in new] !=
                        [row['id'] for row in after if row['id'] in old],
    }


def _minor(decimal_text: str) -> int:
    return int(decimal_text.replace('.', ''))


def version_diff(before: dict, after: dict) -> dict:
    """Compare two validated snapshots offline, tracking rows by stable ID."""
    old, new = summarize(before), summarize(after)
    return {
        'fromRevision': before['revision'], 'toRevision': after['revision'],
        'project': {key: {'before': before['project'][key], 'after': after['project'][key]}
                    for key in ('name', 'currency') if before['project'][key] != after['project'][key]},
        'baseline': {
            'frozen': {'before': before['baseline']['frozen'], 'after': after['baseline']['frozen']},
            **_compare_rows(before['baseline']['items'], after['baseline']['items']),
        },
        'changes': _compare_rows(before['changes'], after['changes']),
        'amounts': {key: {'before': old[key], 'after': new[key],
                          'delta': format_fixed(_minor(new[key]) - _minor(old[key]))
                          if before['project']['currency'] == after['project']['currency'] else None}
                    for key in _AMOUNT_KEYS},
    }


_INLINE = frozenset('\\`*_{}[]<>()#+-.!|&:~=')


def markdown_inline(text: str) -> str:
    # Table/punctuation isolation also stops user titles becoming Markdown links.
    return ''.join(f'&#{ord(char)};' if char in _INLINE else char for char in ' '.join(text.split()))


def _literal_block(text: str) -> list[str]:
    if not text:
        return []
    fence = '`' * max(3, 1 + max((len(run) for run in re.findall(r'`+', text)), default=0))
    return [fence, text, fence, '']


def render_markdown(state: dict) -> str:
    """Operator-readable version report. It is not a signed agreement."""
    summary, baseline_amount, change_amount = calculate_ledger(state)
    project, baseline = state['project'], state['baseline']
    currency = markdown_inline(project['currency'])
    lines = [
        '# Смета: ' + markdown_inline(project['name']), '',
        f"Версия {state['revision']}. Валюта: {currency}.", '',
        'Это рабочий отчёт по смете, не подписанный договор и не счёт на оплату.', '',
        '## Итоги', '',
        '| Что | Сумма |', '| --- | ---: |',
        f"| {'Зафиксированная' if baseline['frozen'] else 'Черновая'} базовая смета | {summary['baseline']} {currency} |",
        f"| Одобренные изменения | {summary['approved']} {currency} |",
        f"| Текущая смета | {summary['total']} {currency} |",
        f"| Открытые запросы (оценка, вне итога) | {summary['pending']} {currency} |",
        f"| Отклонённые запросы (оценка, вне итога) | {summary['rejected']} {currency} |", '',
        '## Базовые позиции', '',
    ]
    if not baseline['items']:
        lines.extend(['Нет строк.', ''])
    else:
        lines.extend(['| Позиция | Единица | Количество | Ставка | Сумма | Остаток |',
                      '| --- | --- | ---: | ---: | ---: | ---: |'])
        for item in baseline['items']:
            item_id = item['id']
            lines.append(f"| {markdown_inline(item['label'])} | {UNIT_LABELS[item['unit']]} | {item['quantity']} | {item['rate']} | {baseline_amount[item_id]} | {summary['removable'][item_id]} |")
        lines.append('')
    lines.extend(['## Изменения', ''])
    source = {'baselineId': {item['id']: item for item in baseline['items']},
              'addedItemId': {ident: item for ident,(item,_) in approved_addition_sources(state).items()}}
    if not state['changes']:
        lines.extend(['Нет запросов.', ''])
    for change in state['changes']:
        change_id = change['id']
        status = _STATUS[change['status']]
        if change['decidedRevision'] is not None:
            status += f", решение в версии {change['decidedRevision']}"
        lines.extend([f"### {markdown_inline(change['title'])}", '',
                      f"Статус: {status}. Изменение сметы: {summary['byChange'][change_id]} {currency}.", ''])
        if change['reason']:
            lines.extend(['Причина:', '', *_literal_block(change['reason'])])
        lines.extend(['| Действие | Позиция | Единица | Количество | Ставка | Сумма |',
                      '| --- | --- | --- | ---: | ---: | ---: |'])
        for item in change['items']:
            is_remove = item['direction'] == 'remove'
            if is_remove:
                kind, ident = removal_source(item)
                terms = source[kind][ident]
            else:
                terms = item
            lines.append(f"| {'Убрать' if is_remove else 'Добавить'} | {markdown_inline(terms['label'])} | {UNIT_LABELS[terms['unit']]} | {item['quantity']} | {terms['rate']} | {change_amount[change_id][item['id']]} |")
        lines.append('')
    if state['events']:
        lines.extend(['## Хронология', ''])
        titles = {change['id']: change['title'] for change in state['changes']}
        for event in state['events']:
            action = _ACTION.get(event['action']) or markdown_inline(event['action'])
            title = titles.get(event.get('changeId'))
            lines.append(f"- Версия {event['revision']}, `{event['at']}`: {action}" + (f" · {markdown_inline(title)}" if title else ''))
        lines.append('')
    lines.append('Одобренные снятия рассчитаны по остатку исходной строки; округлённые оценки отдельных строк могут отличаться от итоговой суммы решения.')
    return '\n'.join(lines) + '\n'
