"""Read-only financial comparison of reliably known approval milestones."""

from __future__ import annotations

from scope_math import ScopeError, format_fixed, summarize


_UNAVAILABLE = 'Эта версия недоступна: сравнивайте зафиксированную базу и сохранённые одобрения.'


def compare_approved(state: dict, from_revision: int, to_revision: int) -> dict:
    """Compute exact approval deltas; never reconstruct an old draft or proposal.

    One immutable baseline and all retained successful approvals provide enough
    information to reproduce quoted totals at those milestones. Proposal/reject
    events are deliberately not comparison checkpoints. Invalid or incomplete
    history cannot be guessed from current text.
    """
    if type(from_revision) is not int or type(to_revision) is not int or not 1 <= from_revision <= to_revision:
        raise ScopeError('Укажите две версии от ранней к поздней.')
    if not state['baseline']['frozen'] or to_revision > state['revision']:
        raise ScopeError(_UNAVAILABLE)
    freeze_events = [event for event in state['events'] if event['action'] == 'baseline-frozen']
    if len(freeze_events) != 1:
        raise ScopeError(_UNAVAILABLE)
    frozen_event = freeze_events[0]
    frozen_revision = frozen_event['revision']
    approvals = [event for event in state['events'] if event['action'] == 'change-approved']
    approval_by_revision = {event['revision']: event for event in approvals}
    approved_changes = [change for change in state['changes'] if change['status'] == 'approved']
    if len(approval_by_revision) != len(approvals) or len(approvals) != len(approved_changes):
        raise ScopeError(_UNAVAILABLE)
    for change in approved_changes:
        decision = change['decidedRevision']
        if (type(decision) is not int or decision <= frozen_revision or decision > state['revision']
                or decision not in approval_by_revision or approval_by_revision[decision].get('changeId') != change['id']):
            raise ScopeError(_UNAVAILABLE)
    events_by_revision = {frozen_revision: frozen_event, **approval_by_revision}
    if from_revision not in events_by_revision or to_revision not in events_by_revision:
        raise ScopeError(_UNAVAILABLE)
    approved_changes.sort(key=lambda change: change['decidedRevision'])

    def as_of(revision):
        accepted = [change for change in approved_changes if change['decidedRevision'] <= revision]
        summary = summarize({'baseline': state['baseline'], 'changes': accepted})
        version = {'revision': revision, 'at': events_by_revision[revision]['at'], 'approved': summary['approved'],
                   'total': summary['total'], 'approvedCount': len(accepted)}
        return version, summary

    before, _ = as_of(from_revision)
    after, approved_summary = as_of(to_revision)
    difference = int(after['total'].replace('.', '')) - int(before['total'].replace('.', ''))
    return {
        'currency': state['project']['currency'], 'baseline': approved_summary['baseline'],
        'from': before, 'to': after, 'delta': format_fixed(difference),
        'added': [{'id': change['id'], 'title': change['title'], 'decidedRevision': change['decidedRevision'],
                   'amount': approved_summary['byChange'][change['id']]}
                  for change in approved_changes if from_revision < change['decidedRevision'] <= to_revision],
    }
