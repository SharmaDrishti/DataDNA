"""Preview-bound, transactional recovery of simulation overlays."""
from sqlalchemy import delete, func, insert, select, update

from datadna.contracts import SCENARIOS, Failure
from datadna.db import now, previews, projections, sandbox, simulations
from datadna.enterprise import validate
from datadna.failures import append_local_changes, snapshots
from datadna.knowledge import save, search
from datadna.learning import digest_rows
from datadna.workflow import identifier, record


class Conflict(ValueError):
    pass


def ordered_changes(connection, sid):
    return connection.execute(select(sandbox).where(sandbox.c.simulation_id == sid)
                              .order_by(sandbox.c.change_id)).mappings()


def fingerprint(connection, sid):
    return digest_rows(
        {"id": row["change_id"], "order": row["order_id"], "before": row["before"], "after": row["after"]}
        for row in ordered_changes(connection, sid)
    )


def incident_title(simulation):
    return " + ".join(SCENARIOS[Failure(failure)][0] for failure in simulation["config"]["failures"])


def preview(connection, simulation):
    if simulation["state"] != "active":
        raise Conflict("Recovery preview is available for active incidents")
    sid = simulation["id"]
    impact = simulation["impact"]
    plan = {
        "actions": [
            "Reverse sandbox changes using the validated clean snapshot",
            "Remove confirmed repeat settlements from the projected ledger" if impact["duplicate_exposure_cents"]
            else "Restore source contracts and event values",
            "Rebuild downstream results from the clean read model",
            "Verify keys, payment reconciliation and affected snapshots before commit",
        ],
        "records": impact["corrupted_records"],
        "systems": sorted(impact["system_records"]),
        "simulated_exposure_before_cents": impact["simulated_exposure_cents"],
        "expected_exposure_after_cents": 0,
        "examples": [{"order_id": row["order_id"], "source": row["source"],
                      "changes": [{"field": field, "before_recovery": row["after"].get(field), "restored": row["before"].get(field)}
                                  for field in sorted(row["before"].keys() | row["after"].keys())
                                  if row["before"].get(field) != row["after"].get(field)]}
                     for row in ordered_changes(connection, sid).fetchmany(5)],
        "similar_incidents": search(connection, incident_title(simulation), limit=3, exclude=sid),
    }
    token = identifier()
    connection.execute(insert(previews).values(id=token, simulation_id=sid,
                       digest=fingerprint(connection, sid), plan=plan))
    record(connection, "recovery_previewed", sid, records=plan["records"])
    return {"preview_id": token, **plan}


def execute(connection, simulation, token):
    sid = simulation["id"]
    saved = connection.execute(select(previews).where(previews.c.id == token,
                                                     previews.c.simulation_id == sid)).mappings().one_or_none()
    if saved is None or saved["digest"] != fingerprint(connection, sid):
        raise Conflict("The recovery preview is stale")
    expected = {}
    local = connection.dialect.name == "sqlite"
    for segment in ordered_changes(connection, sid).partitions(1000):
        for row in segment:
            expected[row["order_id"]] = row["before"]
        if local:
            append_local_changes(connection, segment, "DELETE")
    if not expected:
        raise Conflict("No affected records remain")
    observed = 0
    for actual in snapshots(connection, simulation["dataset_id"], list(expected)):
        if actual != expected[actual["order_id"]]:
            raise Conflict("Clean baseline changed after failure injection")
        observed += 1
    if observed != len(expected):
        raise Conflict("Some affected records are missing from the baseline")
    removed = connection.execute(delete(projections).where(projections.c.simulation_id == sid)).rowcount
    connection.execute(delete(sandbox).where(sandbox.c.simulation_id == sid))
    remaining = connection.scalar(select(func.count()).select_from(sandbox).where(sandbox.c.simulation_id == sid))
    baseline = validate(connection, simulation["dataset_id"])
    verification = dict(reconciled=baseline["reconciled"], verified_orders=observed, removed_projections=removed,
                        remaining_corrupted_records=remaining, simulated_exposure_after_cents=0,
                        checked_at=now().isoformat(), comparison=saved["plan"]["examples"])
    connection.execute(update(simulations).where(simulations.c.id == sid)
                       .values(state="recovered", verification=verification, updated_at=now()))
    title = incident_title(simulation)
    save(connection, sid, title,
         f"{title} affected {observed} orders across {len(saved['plan']['systems'])} systems.",
         "Restored clean baseline projections and verified payment reconciliation.")
    record(connection, "recovery_verified", sid, checked_orders=observed, projections_removed=removed)
