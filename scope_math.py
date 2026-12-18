"""Exact decimal primitives for this local estimate ledger, no locale state."""

from __future__ import annotations

import re

_SCALE = 100
_MAX_NUMBER_CHARS = 32
_FIXED = re.compile(r"[0-9]+(?:[.,][0-9]{1,2})?", re.ASCII)


class ScopeError(ValueError):
    """Controlled validation or calculation rejection."""


def parse_fixed(value, *, field: str, minimum: int, maximum: int) -> int:
    """Parse a bounded nonnegative decimal string as integer hundredths.

    Dot or comma may mark the fractional part; grouping is not recognized.
    Floats/integers are deliberately not ingested so precision is never lost.
    """
    if not isinstance(value, str) or len(value) > _MAX_NUMBER_CHARS:
        raise ScopeError(f"{field}: введите число строкой без разделителей тысяч.")
    value = value.strip()
    if _FIXED.fullmatch(value) is None:
        raise ScopeError(f"{field}: введите целое число или дробь до двух знаков после точки или запятой.")
    whole, _, fraction = value.replace(",", ".").partition(".")
    hundredths = int(whole) * _SCALE + int(fraction.ljust(2, "0"))
    if not minimum <= hundredths <= maximum:
        raise ScopeError(f"{field}: значение от {format_fixed(minimum)} до {format_fixed(maximum)}.")
    return hundredths


def format_fixed(hundredths: int) -> str:
    """Canonical signed, two-place decimal; zero is never negative."""
    whole, frac = divmod(abs(hundredths), _SCALE)
    return f"{'-' if hundredths < 0 else ''}{whole}.{frac:02}"


def round_product(quantity_hundredths: int, rate_minor: int) -> int:
    """Round one line, half away from zero, at the currency minor unit."""
    product = quantity_hundredths * rate_minor
    rounded = (abs(product) + _SCALE // 2) // _SCALE
    return -rounded if product < 0 else rounded


def removal_credit(original_quantity: int, rate_minor: int, removed_before: int, remove_now: int) -> int:
    """Return the exact credit from one removal without crediting a cent twice.

    Compare two separately rounded subtotals of the same original line. Taking
    the difference telescopes across decisions even for half-cent quantities.
    """
    if remove_now <= 0 or removed_before < 0 or removed_before + remove_now > original_quantity:
        raise ScopeError("Нельзя убрать больше остатка исходной строки.")
    previous = original_quantity - removed_before
    return round_product(previous, rate_minor) - round_product(previous - remove_now, rate_minor)


UNITS = ('hour', 'item', 'fixed')
MAX_QUANTITY_HUNDREDTHS = 100_000 * _SCALE
MAX_RATE_MINOR = 10_000_000 * _SCALE


def _get_qty(value, unit: str) -> int:
    if unit not in UNITS:
        raise ScopeError("Выберите единицу: час, штука или фиксированная работа.")
    quantity = parse_fixed(value, field='Количество', minimum=1, maximum=MAX_QUANTITY_HUNDREDTHS)
    if unit == 'item' and quantity % _SCALE != 0:
        raise ScopeError("Для штук нужно целое количество.")
    if unit == 'fixed' and quantity != _SCALE:
        raise ScopeError("Для фиксированной работы количество должно быть равно 1.")
    return quantity


def _get_rate(value) -> int:
    return parse_fixed(value, field='Ставка', minimum=0, maximum=MAX_RATE_MINOR)


def normalize_quantity(value, unit: str) -> str:
    return format_fixed(_get_qty(value, unit))


def normalize_rate(value) -> str:
    return format_fixed(_get_rate(value))


def line_cents(quantity, rate, unit: str = 'hour') -> int:
    return round_product(_get_qty(quantity, unit), _get_rate(rate))


def approved_addition_sources(state: dict) -> dict:
    """Return immutable approved add rows keyed by their globally stable item ID."""
    sources = {}
    for change in state['changes']:
        if change['status'] != 'approved':
            continue
        revision = change['decidedRevision']
        if type(revision) is not int or revision <= 0:
            raise ScopeError("Номер одобрения источника некорректен.")
        for item in change['items']:
            if item['direction'] == 'add':
                ident = item['id']
                if ident in sources:
                    raise ScopeError("Идентификатор добавленной строки повторяется.")
                sources[ident] = (item, revision)
    return sources


def removal_source(item: dict) -> tuple[str, str]:
    fields = ['baselineId' if 'baselineId' in item else None,
              'addedItemId' if 'addedItemId' in item else None]
    fields = [key for key in fields if key is not None]
    if len(fields) != 1 or not isinstance(item[fields[0]], str) or not item[fields[0]]:
        raise ScopeError("Выберите ровно один источник снимаемой строки.")
    return fields[0], item[fields[0]]


def calculate_ledger(state: dict) -> tuple[dict, dict, dict]:
    """Return decimal summary, baseline amounts and per-item change amounts.

    Removals use the original fixed terms of one baseline or approved addition.
    Only earlier decisions can create an addition that a later approval consumes.
    Pending/rejected estimates are independent and do not reserve any quantity.
    """
    sources, consumed, baseline_items = {}, {}, {}
    for item in state['baseline']['items']:
        item_id, unit = item['id'], item['unit']
        quantity, rate = _get_qty(item['quantity'], unit), _get_rate(item['rate'])
        key = ('baselineId', item_id)
        sources[key] = (quantity, rate, unit, 0)
        consumed[key] = 0
        baseline_items[item_id] = format_fixed(round_product(quantity, rate))
    baseline = sum(round_product(qty, rate) for qty, rate, _, _ in sources.values())
    for item_id, (item, revision) in approved_addition_sources(state).items():
        unit = item['unit']
        quantity, rate = _get_qty(item['quantity'], unit), _get_rate(item['rate'])
        key = ('addedItemId', item_id)
        sources[key] = (quantity, rate, unit, revision)
        consumed[key] = 0

    deltas, by_change, change_items, intents = dict.fromkeys(('approved', 'pending', 'rejected'), 0), {}, {}, {}
    approved = []
    used_decisions = set()
    for change in state['changes']:
        change_id, status, decision = change['id'], change['status'], change['decidedRevision']
        if status not in ('proposed', 'approved', 'rejected'):
            raise ScopeError("Неизвестный статус изменения.")
        if status == 'proposed':
            if decision is not None:
                raise ScopeError("Открытый запрос не может иметь номер решения.")
        else:
            if type(decision) is not int or decision <= 0 or decision in used_decisions:
                raise ScopeError("Номер решения в истории неверен или повторяется.")
            used_decisions.add(decision)
        if status == 'approved':
            approved.append((decision, change_id))
        line_plan, seen_sources = [], set()
        for item in change['items']:
            item_id, direction = item['id'], item['direction']
            if direction == 'add':
                line_plan.append((item_id, None, 0, line_cents(item['quantity'], item['rate'], item['unit'])))
            elif direction == 'remove':
                source_key = removal_source(item)
                if source_key not in sources:
                    raise ScopeError("Снимаемая строка не найдена среди базы или одобренных добавлений.")
                if source_key in seen_sources:
                    raise ScopeError("Объедините удаления одной строки в одну позицию запроса.")
                seen_sources.add(source_key)
                original, rate, unit, source_revision = sources[source_key]
                if decision is not None and decision <= source_revision:
                    raise ScopeError("Добавленная позиция должна быть одобрена раньше связанного снятия.")
                quantity = _get_qty(item['quantity'], unit)
                if quantity > original:
                    raise ScopeError("Количество на удаление больше исходного.")
                line_plan.append((item_id, source_key, quantity, -round_product(quantity, rate)))
            else:
                raise ScopeError("Неизвестный вид позиции изменения.")
        intents[change_id] = line_plan
        if status != 'approved':
            amount = sum(line[3] for line in line_plan)
            deltas['pending' if status == 'proposed' else 'rejected'] += amount
            by_change[change_id] = format_fixed(amount)
            change_items[change_id] = {line[0]: format_fixed(line[3]) for line in line_plan}

    for _, change_id in sorted(approved):
        positions = {}
        amount = 0
        for item_id, source_key, quantity, line_amount in intents[change_id]:
            if source_key is not None:
                original, rate, _, _ = sources[source_key]
                line_amount = -removal_credit(original, rate, consumed[source_key], quantity)
                consumed[source_key] += quantity
            positions[item_id] = format_fixed(line_amount)
            amount += line_amount
        by_change[change_id], change_items[change_id] = format_fixed(amount), positions
        deltas['approved'] += amount

    remaining = {'baselineId': {}, 'addedItemId': {}}
    for (field, ident), (quantity, _, _, _) in sources.items():
        remaining[field][ident] = format_fixed(quantity - consumed[(field, ident)])
    summary = {
        'baseline': format_fixed(baseline),
        **{key: format_fixed(value) for key, value in deltas.items()},
        'total': format_fixed(baseline + deltas['approved']),
        'byChange': {change['id']: by_change[change['id']] for change in state['changes']},
        'removable': remaining['baselineId'],
        'removableAdditions': remaining['addedItemId'],
    }
    return summary, baseline_items, change_items


def summarize(state: dict) -> dict:
    return calculate_ledger(state)[0]
