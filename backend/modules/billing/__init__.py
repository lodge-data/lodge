"""Stripe billing for self-serve tenants.

Lodge's own ledger and rater (``backend.modules.metering``) decide what a
tenant owes. Stripe stores the card, delivers the invoice, charges it, and
retries failed payments. A tenant whose payment stays unpaid past the grace
period, or whose month-to-date amount reaches its spend cap, becomes
read-only until billing is resolved.
"""
