"""Schema comparison for the PartnerFiles Schema Monitor — Requirement 2.

This is a genuinely new comparison, not a reuse of validator.check_schema
(core/validator.py): that function only does order-independent name-set
membership checking (missing/unexpected column names) as a pass/fail gate for
row-level validation. It has no notion of order, type, or rename — it's the
wrong tool for producing a structured previous-vs-current diff, so this module
does not wrap or extend it.

Deterministic only — no AI involved, per the spec's Requirement 2.
"""

from __future__ import annotations

from core.partner_models import (
    ColumnAdded,
    ColumnRemoved,
    ColumnRenameCandidate,
    ColumnReordered,
    ColumnTypeChanged,
    PartnerSchemaDiff,
    PartnerSchemaSnapshot,
)


def _find_rename_candidates(
    removed: list,
    added: list,
) -> tuple[list[ColumnRenameCandidate], list, list]:
    """Same exact order index + same data_type => rename candidate.

    Deliberately conservative: "same position" is exact order-index equality,
    not proximity. An unrelated insert/delete earlier in the file shifting
    everything after it means a genuine rename further down won't match here
    and instead surfaces as a plain add+remove — a missed candidate is safer
    than a wrong one, per the spec's "flag ambiguity, don't guess."
    """
    removed_by_order = {c.order: c for c in removed}
    added_by_order = {c.order: c for c in added}

    candidates: list[ColumnRenameCandidate] = []
    matched_orders: list[int] = []
    for order, removed_column in removed_by_order.items():
        added_column = added_by_order.get(order)
        if added_column is not None and added_column.data_type == removed_column.data_type:
            candidates.append(
                ColumnRenameCandidate(
                    previous_name=removed_column.name,
                    current_name=added_column.name,
                    order=order,
                    data_type=removed_column.data_type,
                )
            )
            matched_orders.append(order)

    remaining_removed = [c for c in removed if c.order not in matched_orders]
    remaining_added = [c for c in added if c.order not in matched_orders]
    return candidates, remaining_removed, remaining_added


def compare_schemas(
    baseline: PartnerSchemaSnapshot, current: PartnerSchemaSnapshot
) -> PartnerSchemaDiff:
    baseline_by_name = {c.name: c for c in baseline.columns}
    current_by_name = {c.name: c for c in current.columns}

    reordered: list[ColumnReordered] = []
    type_changed: list[ColumnTypeChanged] = []
    for name in baseline_by_name.keys() & current_by_name.keys():
        baseline_column = baseline_by_name[name]
        current_column = current_by_name[name]
        if baseline_column.order != current_column.order:
            reordered.append(
                ColumnReordered(
                    name=name,
                    previous_order=baseline_column.order,
                    current_order=current_column.order,
                )
            )
        if baseline_column.data_type != current_column.data_type:
            type_changed.append(
                ColumnTypeChanged(
                    name=name,
                    previous_type=baseline_column.data_type,
                    current_type=current_column.data_type,
                )
            )

    removed_pool = [c for name, c in baseline_by_name.items() if name not in current_by_name]
    added_pool = [c for name, c in current_by_name.items() if name not in baseline_by_name]
    rename_candidates, removed_pool, added_pool = _find_rename_candidates(removed_pool, added_pool)

    added = [ColumnAdded(name=c.name, order=c.order, data_type=c.data_type) for c in added_pool]
    removed = [ColumnRemoved(name=c.name, order=c.order, data_type=c.data_type) for c in removed_pool]

    reordered.sort(key=lambda r: r.current_order)
    type_changed.sort(key=lambda t: t.name)
    added.sort(key=lambda a: a.order)
    removed.sort(key=lambda r: r.order)

    has_changes = bool(added or removed or rename_candidates or reordered or type_changed)

    return PartnerSchemaDiff(
        market=current.market,
        partner_code=current.partner_code,
        et=current.et,
        baseline_yymm=baseline.captured_yymm,
        current_yymm=current.captured_yymm,
        is_bootstrap_baseline=False,  # set by the caller (partner_monitor) when applicable
        has_changes=has_changes,
        added=added,
        removed=removed,
        rename_candidates=rename_candidates,
        reordered=reordered,
        type_changed=type_changed,
    )


def format_diff_summary(diff: PartnerSchemaDiff) -> str:
    """Human-readable bullet-list rendering of a PartnerSchemaDiff."""

    header = (
        f"Schema check for {diff.market}/{diff.partner_code}/{diff.et}: "
        f"baseline={diff.baseline_yymm} vs current={diff.current_yymm}"
        + (" (baseline was bootstrapped from a prior month)" if diff.is_bootstrap_baseline else "")
    )
    if diff.preamble_drift_note:
        header = f"{header}\nNote (not a schema change): {diff.preamble_drift_note}"

    if not diff.has_changes:
        return f"{header}\nNo schema changes detected."

    lines = [header, "Schema changes detected:"]

    if diff.added:
        lines.append("  Added columns:")
        lines += [f"    + {c.name} (position {c.order}, {c.data_type.value})" for c in diff.added]
    if diff.removed:
        lines.append("  Removed columns:")
        lines += [f"    - {c.name} (position {c.order}, {c.data_type.value})" for c in diff.removed]
    if diff.rename_candidates:
        lines.append("  Rename candidates (unconfirmed — verify before acting):")
        lines += [
            f"    ~ {c.previous_name} -> {c.current_name} (position {c.order}, {c.data_type.value})"
            for c in diff.rename_candidates
        ]
    if diff.reordered:
        lines.append("  Reordered columns:")
        lines += [
            f"    * {c.name}: position {c.previous_order} -> {c.current_order}" for c in diff.reordered
        ]
    if diff.type_changed:
        lines.append("  Type changes:")
        lines += [
            f"    * {c.name}: {c.previous_type.value} -> {c.current_type.value}" for c in diff.type_changed
        ]

    return "\n".join(lines)
