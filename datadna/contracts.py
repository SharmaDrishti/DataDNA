"""Public request contracts."""
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class Failure(StrEnum):
    duplicate = "duplicate_transactions"
    null = "null_critical_fields"
    schema = "schema_change"
    currency = "currency_conversion"
    reference = "referential_integrity"
    timestamp = "invalid_timestamps"
    datatype = "type_mismatch"
    drift = "distribution_drift"
    spike = "transaction_spike"
    delay = "pipeline_delay"
    customer = "customer_identifiers"
    price = "incorrect_pricing"
    shipping = "geographic_shipping"
    inventory = "missing_inventory"
    reconcile = "payment_reconciliation"


SCENARIOS = {
    Failure.duplicate: ("Duplicate financial transactions", "payments"),
    Failure.null: ("Missing critical fields", "orders"),
    Failure.schema: ("Breaking schema change", "pipeline"),
    Failure.currency: ("Incorrect currency conversion", "payments"),
    Failure.reference: ("Broken foreign reference", "orders"),
    Failure.timestamp: ("Invalid event timestamp", "orders"),
    Failure.datatype: ("Data type mismatch", "orders"),
    Failure.drift: ("Transaction distribution drift", "payments"),
    Failure.spike: ("Sudden transaction spike", "payments"),
    Failure.delay: ("Delayed pipeline events", "pipeline"),
    Failure.customer: ("Inconsistent customer identifiers", "customers"),
    Failure.price: ("Incorrect product pricing", "products"),
    Failure.shipping: ("Geographically inconsistent shipments", "shipping"),
    Failure.inventory: ("Missing inventory updates", "inventory"),
    Failure.reconcile: ("Payment/order mismatch", "payments"),
}


class DatasetRequest(BaseModel):
    size: Literal["small", "medium", "large"] = "small"
    seed: int = Field(42, ge=0, le=2147483647)


class SimulationRequest(BaseModel):
    dataset_id: str
    failures: list[Failure] = Field(min_length=1, max_length=15)
    target: str = "auto"
    percentage: float = Field(3, gt=0, le=100)
    severity: Literal["low", "medium", "high", "critical"] = "high"
    duration_minutes: int = Field(43200, ge=1, le=525600)
    seed: int = Field(42, ge=0, le=2147483647)
    propagate: bool = True

    @model_validator(mode="after")
    def supported_targets(self):
        if len(set(self.failures)) != len(self.failures):
            raise ValueError("Select distinct failure types")
        if self.target != "auto" and any(SCENARIOS[f][1] != self.target for f in self.failures):
            raise ValueError("The target must support all selected failures")
        return self


class RecoveryRequest(BaseModel):
    preview_id: str
    approved: Literal[True]

    @field_validator("approved", mode="before")
    @classmethod
    def require_explicit_approval(cls, value):
        if value is not True:
            raise ValueError("Recovery requires explicit approval")
        return value
