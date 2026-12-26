# =============================================================================
# === backend/apps/core/models.py
# =============================================================================
"""
Arthasee — Core

Same tenant-scoping pattern proven across every DevelopIndo sprint:
one abstract base every real model inherits from, one hook point for
models that derive their org from a relation instead of expecting
the caller to set it explicitly.
"""
import functools
import uuid
from datetime import timedelta

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction
from django.utils import timezone


def locks_row(*fields):
    """
    26 Dec 2026 — for a model method that may only ever happen once: approve,
    close, cancel, complete. Runs the method in its own transaction with this
    row locked and `fields` re-read, so its own "already done?" check sees
    the truth. A second device waits, then gets that check's normal message.

        @locks_row("status")
        def approve(self, ...):
            if self.status != "PENDING": raise ValueError(...)

    Lock order, everywhere, so two actions never wait for each other: the
    document first (goods received note, then its supplier invoice), then the
    accounting period, then number sequences and parts.
    """
    def decorate(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            with transaction.atomic():
                self.lock_row(*fields)
                return method(self, *args, **kwargs)
        return wrapper
    return decorate


class TenantScopedModel(models.Model):
    """
    Abstract base for every model that belongs to exactly one
    Organization. Paired with TenantScopedAPIView (see views.py) —
    together they're the only two places tenant isolation actually
    gets enforced, which is deliberate: one mechanism, reused
    everywhere, rather than each view reinventing its own scoping.

    _resolve_organization() is the override point for models that
    derive their organization from a related object rather than
    being set explicitly by the caller — e.g. a ServiceRecord derives
    its org from its own Vehicle, the same way DevelopIndo's
    CommissionTier derived its org from its own CommissionPolicy.
    """
    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.CASCADE,
    )

    class Meta:
        abstract = True

    def _resolve_organization(self):
        return None

    def lock_row(self, *fields):
        """
        Locks this row until the surrounding transaction ends and re-reads
        `fields` onto this instance (a foreign key by its column name, e.g.
        "supplier_invoice_id"). Must run inside transaction.atomic(). See
        locks_row() above for the usual way to use it and the lock order.
        """
        fresh = type(self)._base_manager.select_for_update().values(*fields).get(pk=self.pk)
        for name, value in fresh.items():
            setattr(self, name, value)
        # Lines loaded before the lock may be out of date: read them again.
        self._prefetched_objects_cache = {}

    def save(self, *args, **kwargs):
        if self.organization_id is None:
            resolved = self._resolve_organization()
            if resolved is not None:
                self.organization = resolved
        super().save(*args, **kwargs)


# 26 Dec 2026 — a PENDING event older than this is stuck: the action was saved,
# but the process stopped before its journal was posted. One definition, used
# by the platform overview and by replay_failed_events.
OUTBOX_STUCK_AFTER = timedelta(minutes=10)


class Outbox(TenantScopedModel):
    """
    One durable row per published DomainEvent — the "Transactional
    Safety" / "reliable delivery" guarantee from the event-bus
    architecture (see apps/core/events/bus.py, apps/core/events/
    dispatcher.py). Written in the SAME transaction as whatever
    business action produced the event, so the event's existence is
    never dependent on any handler actually succeeding, or even
    existing yet.

    Deliberately defined here rather than in apps/core/events/
    outbox.py, even though that's this concept's real conceptual
    home: Django only auto-discovers models that live in (or are
    imported by) <app>.models at startup — defining it in the events
    subpackage instead would mean it silently never gets registered
    unless something else happens to import that module first. See
    apps/core/events/outbox.py for the thin re-export that keeps the
    import path the roadmap specifies (apps.core.events.outbox.Outbox)
    working anyway.

    organization is always set explicitly by EventBus.publish() (every
    DomainEvent already carries organization_id) — _resolve_organization
    is never invoked here, same as Part/Customer elsewhere.
    """
    class Status(models.TextChoices):
        PENDING   = "PENDING", "Pending"
        PROCESSED = "PROCESSED", "Processed"
        FAILED    = "FAILED", "Failed"

    id         = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_id   = models.UUIDField(unique=True, editable=False, verbose_name="Event ID")
    event_type = models.CharField(max_length=100, db_index=True, verbose_name="Tipe Event")
    # DjangoJSONEncoder handles Decimal/UUID/datetime out of the box
    # (encodes them as strings) — exactly the payload shapes real
    # domain events will carry from Sprint 2 onward (amounts,
    # quantities, related-object ids), no custom encoder needed.
    payload = models.JSONField(encoder=DjangoJSONEncoder, verbose_name="Payload")
    occurred_at = models.DateTimeField(verbose_name="Waktu Kejadian")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING,
        db_index=True, verbose_name="Status",
    )
    attempts   = models.PositiveIntegerField(default=0, verbose_name="Percobaan")
    last_error = models.TextField(blank=True, default="", verbose_name="Error Terakhir")
    processed_at = models.DateTimeField(null=True, blank=True, verbose_name="Waktu Diproses")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Outbox Event"
        verbose_name_plural  = "Outbox Events"
        ordering             = ["-created_at"]

    def __str__(self):
        return f"{self.event_type} ({self.status}) — {self.event_id}"

    def mark_processed(self):
        self.status = self.Status.PROCESSED
        self.processed_at = timezone.now()
        self.save(update_fields=["status", "processed_at"])

    def mark_failed(self, error_message: str):
        # F()-expression increment, not read-modify-write — same
        # reasoning as PartUsage.save()'s own stock deduction: avoids
        # a race if a retry path and a fresh dispatch somehow overlap.
        self.attempts = models.F("attempts") + 1
        self.status = self.Status.FAILED
        self.last_error = error_message
        self.save(update_fields=["status", "attempts", "last_error"])
