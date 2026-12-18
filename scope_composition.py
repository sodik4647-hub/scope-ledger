"""Current approved scope and an intentionally narrow handoff document."""

from __future__ import annotations

from scope_export import UNIT_LABELS, markdown_inline
from scope_math import ScopeError, calculate_ledger, format_fixed, line_cents


def effective_scope(state: dict) -> dict:
    """List remaining quantities of frozen and approved rows.

    This is a read-only projection of the ledger, not a quote revision, edit,
    approval or transfer. Remaining subtotal uses the reducer's original-rate
    invariant across both baseline rows and previously approved additions.
    """
    if not state['baseline']['frozen']:
        raise ScopeError('Сначала зафиксируйте базовую смету, чтобы увидеть согласованный объём.')
    summary, _, _ = calculate_ledger(state)
    items = []
    total_minor = 0
    for item in state['baseline']['items']:
        quantity = summary['removable'][item['id']]
        if quantity == '0.00':
            continue
        cents = line_cents(quantity, item['rate'], item['unit'])
        total_minor += cents
        items.append({'id':item['id'], 'source':'baseline', 'label':item['label'], 'unit':item['unit'],
                      'quantity':quantity, 'rate':item['rate'], 'amount':format_fixed(cents)})
    baseline_count = len(items)
    approved = sorted((change for change in state['changes'] if change['status'] == 'approved'),
                      key=lambda change: change['decidedRevision'])
    for change in approved:
        for item in change['items']:
            if item['direction'] != 'add':
                continue
            quantity = summary['removableAdditions'][item['id']]
            if quantity == '0.00':
                continue
            cents = line_cents(quantity, item['rate'], item['unit'])
            total_minor += cents
            items.append({'id':item['id'], 'source':'approved-addition', 'label':item['label'], 'unit':item['unit'],
                          'quantity':quantity, 'rate':item['rate'], 'amount':format_fixed(cents), 'changeId':change['id']})
    total = format_fixed(total_minor)
    if total != summary['total']:
        raise ScopeError('Не удалось сверить текущий объём с итогом сметы.')
    return {'currency':state['project']['currency'], 'total':total,
            'baselineCount':baseline_count,'additionCount':len(items)-baseline_count,'items':items}


def render_scope_handoff(state: dict, composition: dict) -> str:
    """Render current terms only; internal history, request reasons/IDs stay out."""
    title = markdown_inline(state['project']['name'])
    currency = markdown_inline(composition['currency'])
    lines = [f'# Текущий согласованный объём: {title}', '',
             f"Версия {state['revision']}. Валюта: {currency}.", '',
             'Справочная смета. Это не счёт на оплату и не подписанный договор.', '']
    if composition['items']:
        lines.extend(['| Позиция | Единица | Количество | Ставка | Сумма |',
                      '| --- | --- | ---: | ---: | ---: |'])
        for item in composition['items']:
            label, unit = markdown_inline(item['label']), UNIT_LABELS[item['unit']]
            lines.append(f"| {label} | {unit} | {item['quantity']} | {item['rate']} | {item['amount']} |")
        lines.append('')
    else:
        lines.extend(['Нет действующих позиций.', ''])
    lines.append(f"**Итого: {composition['total']} {currency}.**")
    return '\n'.join(lines) + '\n'
