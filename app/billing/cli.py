"""Operator commands: ``flask billing <command>``.

    seed-plans [--retire-legacy]   insert the recommended plans that are missing
    sync-plans                     create/verify the Razorpay plan for each paid plan
    reconcile                      repair state from Razorpay (runs daily through the
                                   Vercel cron endpoint /internal/cron/daily)
    refund PAYMENT_ID [--amount]   refund a subscription payment
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import click
from flask.cli import AppGroup

from app.billing import effects as side_effects
from app.billing import lifecycle, razorpay_service
from app.billing.pricing import quote
from app.extensions import db
from app.models import payments, plans, subscription

billing_cli = AppGroup('billing', help='Subscription billing maintenance.')


@billing_cli.command('seed-plans')
@click.option('--retire-legacy', is_flag=True, help='Hide plans without a code from new purchases.')
def seed_plans(retire_legacy):
    """Insert missing catalogue plans. Existing plans are never changed."""
    from app.billing.seed import seed_plans_to_db
    result = seed_plans_to_db(retire_legacy=retire_legacy)
    click.echo(f"Inserted {result['inserted']} plan(s); retired {result['retired']} legacy plan(s).")


@billing_cli.command('sync-plans')
def sync_plans():
    """Create a Razorpay plan for each paid plan that has none, and check the others' amounts."""
    problems = 0
    for plan in plans.query.filter(plans.is_active.is_(True)).order_by(plans.sort_order).all():
        if plan.is_free:
            continue
        expected = quote(plan).total_paise
        if not plan.razorpay_plan_id:
            remote = razorpay_service.create_plan(plan)
            plan.razorpay_plan_id, plan.razorpay_amount = remote['id'], int(remote['item']['amount'])
            lifecycle.log_event('plan.synced', source='system', gateway_ref=remote['id'],
                                message=f'Created Razorpay plan for {plan.name} ({plan.billing_period}).')
            click.echo(f'created  {plan.code or plan.name:<14} {remote["id"]}  ₹{expected / 100:,.2f}')
        else:
            remote = razorpay_service.fetch_plan(plan.razorpay_plan_id)
            plan.razorpay_amount = int((remote.get('item') or {}).get('amount') or 0)
            ok = plan.razorpay_amount == expected
            problems += not ok
            click.echo(f'{"ok" if ok else "MISMATCH":<8} {plan.code or plan.name:<14} {plan.razorpay_plan_id}  '
                       f'Razorpay ₹{plan.razorpay_amount / 100:,.2f} / LABCORE ₹{expected / 100:,.2f}')
        db.session.commit()
    if problems:
        click.echo('\nRazorpay plans cannot be edited. For each mismatch either restore the LABCORE price, or '
                   'clear razorpay_plan_id on that row and run sync-plans again to create a new Razorpay plan '
                   '(existing subscribers stay on the old one).')
        raise SystemExit(1)


@billing_cli.command('reconcile')
@click.option('--limit', default=200, show_default=True)
def reconcile(limit):
    """Expire abandoned checkouts, refresh subscriptions whose renewal is overdue, retry remote cancels."""
    result = reconcile_all(limit, report=click.echo)
    click.echo(f"Expired {result['expired']} checkout(s); refreshed {result['refreshed']} subscription(s); "
               f"cancelled {result['cancelled']} replaced subscription(s).")


def reconcile_all(limit: int = 200, report=None) -> dict:
    """The daily repair pass. Used by ``flask billing reconcile`` and the cron endpoint."""
    report = report or (lambda message: None)
    now = lifecycle.utcnow()
    expired = 0
    # Open checkouts: pick up payments whose webhooks were lost, expire the rest.
    for row in subscription.query.filter(subscription.status == 'created').limit(limit).all():
        effects = _safe_sync(row)
        deadline = lifecycle.aware(row.checkout_expires_at)
        if row.status == 'created' and deadline and deadline < now:
            row.status = 'expired'
            lifecycle.log_event('checkout.expired', source='system', sub=row,
                                message='Checkout was not completed before it expired.')
            expired += 1
        db.session.commit()
        side_effects.run(effects)

    today = now.date()
    stale = (subscription.query
             .filter(subscription.status.in_(('active', 'pending', 'halted', 'authenticated')),
                     ~subscription.subscription_id.like('free_%'))
             .filter((subscription.paid_through.is_(None)) | (subscription.paid_through < today + timedelta(days=1)))
             .limit(limit).all())
    for row in stale:
        effects = _safe_sync(row)
        db.session.commit()
        side_effects.run(effects)

    retried = 0
    for row in subscription.query.filter(subscription.remote_cancel_pending.is_(True)).limit(limit).all():
        try:
            retried += side_effects.cancel_remote(row.id)
        except Exception as exc:
            db.session.rollback()
            report(f'cancel failed for {row.subscription_id}: {exc}')
    return {'expired': expired, 'refreshed': len(stale), 'cancelled': retried}


def _safe_sync(row):
    try:
        return lifecycle.reconcile_from_gateway(row)
    except razorpay_service.GatewayError as exc:
        click.echo(f'fetch failed for {row.subscription_id}: {exc}')
        return lifecycle.Effects()


@billing_cli.command('refund')
@click.argument('payment_id')
@click.option('--amount', type=Decimal, help='Rupees to refund; default is the full remaining amount.')
@click.option('--end-access', is_flag=True, help='Also cancel the subscription and end paid access today.')
@click.option('--yes', is_flag=True, help='Do not ask for confirmation.')
def refund(payment_id, amount, end_access, yes):
    """Refund a subscription payment through Razorpay. The refund.processed webhook records it."""
    row = payments.query.filter_by(payment_id=payment_id).first()
    if not row:
        raise click.ClickException('No such payment.')
    remaining = Decimal(row.amount) - Decimal(row.amount_refunded or 0)
    amount = amount or remaining
    if amount <= 0 or amount > remaining:
        raise click.ClickException(f'Refund must be between ₹0.01 and ₹{remaining}.')
    if not yes:
        click.confirm(f'Refund ₹{amount} of {payment_id} ({row.subscription.organization.name})?', abort=True)
    result = razorpay_service.refund_payment(payment_id, int(amount * 100), {'reason': 'labcore_operator'})
    lifecycle.log_event('refund.requested', source='system', sub=row.subscription, gateway_ref=result.get('id'),
                        message=f'Operator refund of ₹{amount} on {payment_id}.')
    if end_access:
        sub = row.subscription
        try:
            razorpay_service.cancel_subscription(sub.subscription_id, at_cycle_end=False)
        except razorpay_service.GatewayError as exc:
            click.echo(f'Cancel at Razorpay failed ({exc}); cancel it from the dashboard.')
        sub.paid_through = min(sub.paid_through or lifecycle.utcnow().date(), lifecycle.utcnow().date())
        sub.cancel_at_period_end = True
        lifecycle.log_event('subscription.access_ended', source='system', sub=sub,
                            message='Paid access ended by operator after refund.')
    db.session.commit()
    click.echo(f'Refund {result.get("id")} requested ({result.get("status")}).')
