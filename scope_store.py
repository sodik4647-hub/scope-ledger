"""Private Scope Ledger state, compare-and-set edits and conserved approvals."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import re
import secrets
from threading import RLock
import unicodedata

from scope_disk import DiskError, WorkspaceDisk
from scope_export import MAX_BACKUP_BYTES, decode_backup, encode_backup, render_markdown
from scope_math import (ScopeError, approved_addition_sources, calculate_ledger,
                        normalize_quantity, normalize_rate, summarize)

MAX_BASELINE = 100
MAX_CHANGES = 100
MAX_POSITIONS = 20
MAX_EVENTS = 256
MAX_REVISION = 9_007_199_254_740_991
CURRENCIES = frozenset({"RUB", "USD", "EUR"})
STATUSES = frozenset({"proposed", "approved", "rejected"})
LEGACY_SCHEMA = 1
EXTENDED_SCHEMA = 2
LINE_FIELDS = frozenset({"label", "unit", "quantity", "rate"})
ID = re.compile(r"[a-f0-9]{32}\Z", re.ASCII)
WHEN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z", re.ASCII)
ACTIONS = frozenset({"baseline-updated", "baseline-frozen", "change-proposed", "change-approved", "change-rejected"})


class Rejected(RuntimeError):
    """Known input/business failure safe for the local UI."""
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code, self.status = code, status


def _text(value, label, limit, *, multiline=False):
    if not isinstance(value, str) or len(value) > limit * 4:
        raise ScopeError(f"{label}: введите текст до {limit} символов.")
    for char in value:
        if unicodedata.category(char) in {"Cc", "Cs"} and not (multiline and char in "\t\r\n"):
            raise ScopeError(f"{label}: недопустимый управляющий символ.")
    if multiline:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = unicodedata.normalize("NFC", value).strip()
    if not value or len(value) > limit or not any(unicodedata.category(char) != "Cf" and not char.isspace() for char in value):
        raise ScopeError(f"{label}: введите текст от 1 до {limit} символов.")
    return value


def _require_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ScopeError("Идентификатор записи некорректен.")
    return value


def _list(value, limit, title, *, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= limit:
        raise ScopeError(f"{title}: количество строк от {minimum} до {limit}.")
    return value


def _project(name, currency):
    if not isinstance(currency, str) or currency not in CURRENCIES:
        raise ScopeError("Выберите валюту RUB, USD или EUR.")
    return {"name": _text(name, "Название проекта", 100), "currency": currency}


def _line(values):
    unit = values["unit"]
    if not isinstance(unit, str):
        raise ScopeError("Укажите допустимую единицу измерения.")
    return {"label": _text(values["label"], "Название позиции", 120), "unit": unit,
            "quantity": normalize_quantity(values["quantity"], unit), "rate": normalize_rate(values["rate"])}


def _new_id(used):
    ident = secrets.token_hex(16)
    while ident in used:
        ident = secrets.token_hex(16)
    used.add(ident)
    return ident


def _claim(used, ident):
    ident = _require_id(ident)
    if ident in used:
        raise ScopeError("В рабочем файле повторяется идентификатор.")
    used.add(ident)
    return ident


def _approved_items(changes):
    # During backup validation, collect only source candidates. They still
    # pass normal line/ID validation and the chronological audit below.
    output = {}
    for change in changes:
        if not isinstance(change, dict) or change.get("status") != "approved":
            continue
        for line in _list(change.get("items"), MAX_POSITIONS, "Позиции заявки", minimum=1):
            if isinstance(line, dict) and line.get("direction") == "add":
                if set(line) != LINE_FIELDS | {"id", "direction"}:
                    raise ScopeError("В копии повреждена добавленная позиция.")
                ident = _require_id(line["id"])
                if ident in output:
                    raise ScopeError("В рабочем файле повторяется идентификатор.")
                output[ident] = _line(line)
    return output


def _change_rows(raw, sources, used, *, stored=False, additions=None):
    output = []
    removed = set()
    for value in _list(raw, MAX_POSITIONS, "Позиции заявки", minimum=1):
        if not isinstance(value, dict):
            raise ScopeError("Позиция заявки должна содержать поля.")
        direction = value.get("direction")
        prior = {"id"} if stored else set()
        if direction == "add" and set(value) == prior | LINE_FIELDS | {"direction"}:
            fields = _line(value)
        elif direction == "remove":
            required = prior | {"direction", "quantity"}
            if set(value) == required | {"baselineId"}:
                field, available = "baselineId", sources
            elif additions is not None and set(value) == required | {"addedItemId"}:
                field, available = "addedItemId", additions
            else:
                raise ScopeError("Для снятия выберите ровно одну допустимую исходную позицию.")
            source_id = _require_id(value[field])
            if source_id not in available:
                if field == "addedItemId":
                    raise ScopeError("Позиция для снятия должна быть добавлена и одобрена ранее.")
                raise ScopeError("Исходная строка для снятия не найдена.")
            if source_id in removed:
                raise ScopeError("Одну исходную строку можно снять только одной позицией в заявке.")
            removed.add(source_id)
            fields = {field: source_id, "quantity": normalize_quantity(value["quantity"], available[source_id]["unit"])}
        else:
            raise ScopeError("Проверьте вид и обязательные поля позиции заявки.")
        ident = _claim(used, value["id"]) if stored else _new_id(used)
        output.append({"id": ident, "direction": direction, **fields})
    return output


def _signature(change):
    parts = [json.dumps({key: value for key, value in item.items() if key != "id"},
                        ensure_ascii=False, sort_keys=True, separators=(",", ":")) for item in change["items"]]
    return (change["title"].casefold(), change["reason"], tuple(sorted(parts)))


def empty_state():
    return {"schema": LEGACY_SCHEMA, "revision": 0, "project": {"name": "Новый проект", "currency": "RUB"},
            "baseline": {"frozen": False, "items": []}, "changes": [], "events": []}


def validate_state(value):
    """Validate a local backup and every reference under the same schema as startup."""
    keys = {"schema", "revision", "project", "baseline", "changes", "events"}
    if (not isinstance(value, dict) or set(value) != keys or type(value["schema"]) is not int
            or value["schema"] not in {LEGACY_SCHEMA, EXTENDED_SCHEMA}):
        raise ScopeError("Формат рабочего JSON не поддерживается.")
    schema = value["schema"]
    revision = value["revision"]
    if type(revision) is not int or not 0 <= revision <= MAX_REVISION:
        raise ScopeError("Ревизия рабочего JSON некорректна.")
    raw_project = value["project"]
    if not isinstance(raw_project, dict) or set(raw_project) != {"name", "currency"}:
        raise ScopeError("В копии отсутствуют поля проекта.")
    project = _project(raw_project["name"], raw_project["currency"])
    raw_baseline = value["baseline"]
    if not isinstance(raw_baseline, dict) or set(raw_baseline) != {"frozen", "items"} or type(raw_baseline["frozen"]) is not bool:
        raise ScopeError("В копии повреждён формат базы.")
    used = set()
    lines = []
    for item in _list(raw_baseline["items"], MAX_BASELINE, "Базовая смета"):
        if not isinstance(item, dict) or set(item) != LINE_FIELDS | {"id"}:
            raise ScopeError("В копии повреждена строка базы.")
        lines.append({"id": _claim(used, item["id"]), **_line(item)})
    baseline = {"frozen": raw_baseline["frozen"], "items": lines}
    if baseline["frozen"] and not lines:
        raise ScopeError("Нельзя восстановить пустую согласованную базу.")
    sources = {item["id"]: item for item in lines}
    changes = []
    signatures = set()
    decisions = set()
    raw_changes = _list(value["changes"], MAX_CHANGES, "Заявки")
    additions = _approved_items(raw_changes) if schema == EXTENDED_SCHEMA else None
    for change in raw_changes:
        if not baseline["frozen"]:
            raise ScopeError("У несогласованной базы не должно быть заявок.")
        if not isinstance(change, dict) or set(change) != {"id", "title", "reason", "status", "items", "decidedRevision"}:
            raise ScopeError("В копии повреждена заявка.")
        ident = _claim(used, change["id"])
        status, decision = change["status"], change["decidedRevision"]
        if not isinstance(status, str) or status not in STATUSES:
            raise ScopeError("В копии неизвестный статус заявки.")
        if status == "proposed":
            if decision is not None:
                raise ScopeError("Предложенная заявка не может иметь номер решения.")
        elif type(decision) is not int or not 1 <= decision <= revision or decision in decisions:
            raise ScopeError("В копии неверный или повторный номер решения.")
        else:
            decisions.add(decision)
        normalized = {"id": ident, "title": _text(change["title"], "Название заявки", 120),
                      "reason": _text(change["reason"], "Причина", 1000, multiline=True), "status": status,
                      "decidedRevision": decision, "items": _change_rows(change["items"], sources, used, stored=True, additions=additions)}
        sig = _signature(normalized)
        if sig in signatures:
            raise ScopeError("В копии есть повторяющиеся заявки.")
        signatures.add(sig)
        changes.append(normalized)

    events = []
    by_id = {change["id"]: change for change in changes}
    raw_events = _list(value["events"], MAX_EVENTS, "История")
    if len(raw_events) != min(revision, MAX_EVENTS):
        raise ScopeError("В копии не хватает событий текущего журнала.")
    first_seen = revision - len(raw_events) + 1
    frozen_logged = False
    proposed_logged = set()
    decisions_logged = set()
    approved_additions_logged = set()
    for offset, event in enumerate(raw_events):
        if not isinstance(event, dict):
            raise ScopeError("В копии повреждено событие.")
        action = event.get("action")
        if not isinstance(action, str) or action not in ACTIONS:
            raise ScopeError("В копии неизвестное событие.")
        changed = action.startswith("change-")
        if set(event) != ({"revision", "at", "action", "changeId"} if changed else {"revision", "at", "action"}):
            raise ScopeError("В копии повреждена история.")
        event_revision, at = event["revision"], event["at"]
        if type(event_revision) is not int or event_revision != first_seen + offset:
            raise ScopeError("Ревизии в истории идут в неверном порядке.")
        if not isinstance(at, str) or not WHEN.fullmatch(at):
            raise ScopeError("Дата события в истории некорректна.")
        try:
            datetime.fromisoformat(at[:-1] + "+00:00")
        except ValueError as exc:
            raise ScopeError("Дата события в истории некорректна.") from exc
        if action == "baseline-frozen":
            if frozen_logged:
                raise ScopeError("Согласование базы повторяется в истории.")
            frozen_logged = True
        elif action == "baseline-updated" and frozen_logged:
            raise ScopeError("История меняет уже согласованную базу.")
        elif changed:
            if not frozen_logged:
                raise ScopeError("История меняет объём до согласования базы.")
            ident = _require_id(event["changeId"])
            if ident not in by_id:
                raise ScopeError("Событие ссылается на отсутствующую заявку.")
            c = by_id[ident]
            if action == "change-proposed":
                if ident in proposed_logged:
                    raise ScopeError("В истории повторяется предложение заявки.")
                if any("addedItemId" in row and row["addedItemId"] not in approved_additions_logged
                       for row in c["items"]):
                    raise ScopeError("Добавленная позиция ещё не была одобрена на момент заявки о снятии.")
                proposed_logged.add(ident)
            else:
                if (ident not in proposed_logged or ident in decisions_logged or c["decidedRevision"] != event_revision
                        or action != f"change-{c['status']}"):
                    raise ScopeError("Решение в истории не совпадает с заявкой.")
                decisions_logged.add(ident)
                if action == "change-approved":
                    approved_additions_logged.update(row["id"] for row in c["items"] if row["direction"] == "add")
        events.append(dict(event))
    if (frozen_logged != baseline["frozen"] or proposed_logged != set(by_id)
            or decisions_logged != {change["id"] for change in changes if change["status"] != "proposed"}):
        raise ScopeError("В истории отсутствуют согласование базы или решения по заявкам.")
    state = {"schema": schema, "revision": revision, "project": project,
             "baseline": baseline, "changes": changes, "events": events}
    summarize(state)  # Reject impossible removals/decisions before opening any working copy.
    return state


class ScopeStore:
    """One ledger; every mutation builds and validates a new atomic snapshot."""

    def __init__(self, path):
        self._lock = RLock()
        self._disk = WorkspaceDisk(path, MAX_BACKUP_BYTES)
        try:
            raw = self._disk.load()
            self._state = empty_state() if raw is None else decode_backup(raw, validate_state)
        except ScopeError as exc:
            self._disk.close()
            raise DiskError("Рабочий JSON не прошёл проверку. Исходный файл не изменён. Проверьте копию.") from exc
        except BaseException:
            self._disk.close()
            raise

    def close(self):
        with self._lock:
            self._disk.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def _check(self, revision):
        if type(revision) is not int or not 0 <= revision <= MAX_REVISION:
            raise ScopeError("Номер ревизии должен быть целым.")
        if revision != self._state["revision"]:
            raise Rejected("stale", "Смета уже изменилась. Обновите данные и повторите решение.")

    def _public(self):
        return copy.deepcopy(self._state) | {"summary": summarize(self._state)}

    def get(self):
        with self._lock:
            return self._public()

    def _ids(self):
        return ({row["id"] for row in self._state["baseline"]["items"]}
                | {change["id"] for change in self._state["changes"]}
                | {row["id"] for change in self._state["changes"] for row in change["items"]})

    def _commit(self, action, change_id=None, **fields):
        revision = self._state["revision"] + 1
        if revision > MAX_REVISION:
            raise DiskError("Исчерпан диапазон ревизий рабочего JSON.")
        event = {"revision": revision, "action": action,
                 "at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
        if change_id is not None:
            event["changeId"] = change_id
        candidate = self._state | fields | {"revision": revision, "events": (self._state["events"] + [event])[-MAX_EVENTS:]}
        try:
            summarize(candidate)
        except ScopeError as exc:
            if action == "change-approved":
                raise Rejected("overdraw", str(exc)) from exc
            raise
        self._disk.write(encode_backup(candidate).encode("utf-8"))
        self._state = candidate
        return self._public()

    def put_baseline(self, revision, name, currency, items):
        with self._lock:
            self._check(revision)
            old = self._state["baseline"]
            if old["frozen"]:
                raise Rejected("frozen", "База уже согласована. Создайте отдельное изменение объёма.")
            project = _project(name, currency)
            old_ids = {row["id"] for row in old["items"]}
            used = set(old_ids)
            reused = set()
            normalized = []
            for item in _list(items, MAX_BASELINE, "Базовая смета"):
                if not isinstance(item, dict) or not LINE_FIELDS <= item.keys() <= LINE_FIELDS | {"id"}:
                    raise ScopeError("Проверьте поля строки базы.")
                ident = item.get("id")
                if ident in (None, ""):
                    ident = _new_id(used)
                else:
                    ident = _require_id(ident)
                    if ident not in old_ids or ident in reused:
                        raise ScopeError("Исходная строка не найдена или повторяется.")
                    reused.add(ident)
                normalized.append({"id": ident, **_line(item)})
            if project == self._state["project"] and normalized == old["items"]:
                return self._public()
            return self._commit("baseline-updated", project=project, baseline={"frozen": False, "items": normalized})

    def freeze(self, revision):
        with self._lock:
            self._check(revision)
            baseline = self._state["baseline"]
            if baseline["frozen"]:
                raise Rejected("frozen", "База уже согласована.")
            if not baseline["items"]:
                raise ScopeError("Сначала добавьте хотя бы одну строку базы.")
            return self._commit("baseline-frozen", baseline=baseline | {"frozen": True})

    def propose(self, revision, title, reason, items):
        with self._lock:
            self._check(revision)
            baseline, changes = self._state["baseline"], self._state["changes"]
            if not baseline["frozen"]:
                raise Rejected("not-frozen", "Сначала согласуйте базу.")
            if len(changes) >= MAX_CHANGES:
                raise ScopeError(f"В одном плане допускается до {MAX_CHANGES} заявок.")
            used = self._ids()
            sources = {row["id"]: row for row in baseline["items"]}
            additions = {ident: row for ident, (row, _) in approved_addition_sources(self._state).items()}
            change = {"id": _new_id(used), "title": _text(title, "Название заявки", 120),
                      "reason": _text(reason, "Причина", 1000, multiline=True),
                      "status": "proposed", "decidedRevision": None,
                      "items": _change_rows(items, sources, used, additions=additions)}
            signature = _signature(change)
            if any(_signature(old) == signature for old in changes):
                raise Rejected("duplicate", "Заявка с такими же данными уже есть. Смета не изменена.")
            schema = (EXTENDED_SCHEMA if any("addedItemId" in row for row in change["items"])
                      else self._state["schema"])
            return self._commit("change-proposed", change["id"], schema=schema, changes=changes + [change])

    def _plan_decision(self, revision, ident, status):
        self._check(revision)
        ident = _require_id(ident)
        if not isinstance(status, str) or status not in {"approved", "rejected"}:
            raise ScopeError("Выберите «Одобрено» или «Отклонено».")
        changes = self._state["changes"]
        position = next((i for i, row in enumerate(changes) if row["id"] == ident), None)
        if position is None:
            raise ScopeError("Заявка не найдена.")
        prior = changes[position]
        if prior["status"] != "proposed":
            raise Rejected("already-decided", "Решение по этой заявке уже сохранено.")
        decided = prior | {"status": status, "decidedRevision": revision + 1}
        return changes[:position] + [decided] + changes[position+1:]

    def approval_preview(self, revision, id):
        with self._lock:
            changes = self._plan_decision(revision, id, "approved")
            try:
                future, _, positions = calculate_ledger(self._state | {"changes": changes})
            except ScopeError as exc:
                raise Rejected("overdraw", str(exc)) from exc
            return {"revision": revision, "preview": {
                "id": id, "changeAmount": future["byChange"][id], "currentTotal": summarize(self._state)["total"],
                "nextTotal": future["total"], "removable": future["removable"],
                "removableAdditions": future["removableAdditions"], "items": positions[id],
            }}

    def decide(self, revision, id, status):
        with self._lock:
            changes = self._plan_decision(revision, id, status)
            return self._commit(f"change-{status}", id, changes=changes)

    def compare_versions(self, revision, fromRevision, toRevision):
        from scope_history import compare_approved

        with self._lock:
            self._check(revision)
            if (type(fromRevision) is not int or type(toRevision) is not int
                    or not 1 <= fromRevision <= toRevision <= revision):
                raise ScopeError("Выберите начальную и конечную версии в хронологическом порядке.")
            try:
                comparison = compare_approved(self._state, fromRevision, toRevision)
            except ScopeError as exc:
                raise Rejected("history-unavailable", str(exc)) from exc
            return {"revision": revision, "comparison": comparison}

    def current_scope(self, revision, *, markdown=False):
        from scope_composition import effective_scope, render_scope_handoff

        with self._lock:
            self._check(revision)
            if not self._state["baseline"]["frozen"]:
                raise Rejected("not-frozen", "Сначала согласуйте базу. У черновика нет утверждённого состава.")
            composition = effective_scope(self._state)
            if markdown:
                return render_scope_handoff(self._state, composition)
            return {"revision": revision, "composition": composition}

    def backup(self):
        with self._lock:
            return encode_backup(self._state)

    def report(self):
        with self._lock:
            return render_markdown(self._state)


def inspect_summary(state):
    full = summarize(state)
    return {"schema": state["schema"], "revision": state["revision"], "frozen": state["baseline"]["frozen"],
            "baselineCount": len(state["baseline"]["items"]), "changesCount": len(state["changes"]),
            "eventsCount": len(state["events"]),
            "summary": {key: full[key] for key in ("baseline", "approved", "pending", "rejected", "total")}}
