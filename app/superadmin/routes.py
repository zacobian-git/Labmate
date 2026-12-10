"""Platform console views. Business logic lives in ``services``.

Every POST is covered by the app-wide CSRFProtect; every action form in the
templates asks for confirmation (``data-confirm``) before it submits.
"""
from __future__ import annotations

import uuid
from datetime import date

from flask import Response, abort, flash, g, redirect, render_template, request, session, url_for

from app.auth import login_required
from app.models import plans
from app.superadmin import services, superadmin_bp, totp
from app.superadmin.decorators import super_admin_required
from app.superadmin.services import SuperAdminError


def _actor():
    return g.current_user


def _page() -> int:
    return max(1, request.args.get('page', 1, type=int) or 1)


def _date(value) -> date | None:
    try:
        return date.fromisoformat((value or '').strip()) if value else None
    except ValueError:
        return None


def _uuid(value):
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def _org_or_404(org_id):
    org = services.get_org(org_id)
    if org is None:
        abort(404)
    return org


def _user_or_404(user_id):
    user = services.get_user(user_id)
    if user is None:
        abort(404)
    return user


def _plan(value) -> plans | None:
    from app.extensions import db
    pid = _uuid(value)
    return db.session.get(plans, pid) if pid else None


def _run(action, success: str | None = None):
    """Call a service; flash its refusal instead of failing the request."""
    try:
        result = action()
    except SuperAdminError as e:
        flash(e.message, 'danger')
        return None, False
    if success:
        flash(success, 'success')
    return result, True


# ── Dashboard ─────────────────────────────────────────────────────────────────

@superadmin_bp.route('/')
@super_admin_required
def dashboard():
    return render_template('superadmin/dashboard.html', stats=services.dashboard_v2())


# ── Organisations ─────────────────────────────────────────────────────────────

@superadmin_bp.route('/organizations')
@super_admin_required
def organizations():
    q = request.args.get('q', '')
    state = request.args.get('state', 'all')
    sub_status = request.args.get('sub', '')
    pagination, rows = services.list_organizations(q, state, sub_status, _page())
    return render_template('superadmin/organizations.html', pagination=pagination, rows=rows,
                           q=q, state=state, sub_status=sub_status, statuses=services.SUBSCRIPTION_STATUSES)


@superadmin_bp.route('/organizations/<uuid:org_id>')
@super_admin_required
def organization_detail(org_id):
    org = _org_or_404(org_id)
    return render_template('superadmin/organization_detail.html', org=org, today=date.today(),
                           **services.organization_detail(org))


def _back_to_org(org):
    return redirect(url_for('superadmin.organization_detail', org_id=org.id))


@superadmin_bp.route('/organizations/<uuid:org_id>/suspend', methods=['POST'])
@super_admin_required
def suspend_org(org_id):
    org = _org_or_404(org_id)
    _run(lambda: services.suspend_org(_actor(), org, request.form.get('reason', '')),
         f'"{org.name}" suspended. Its members were signed out.')
    return _back_to_org(org)


@superadmin_bp.route('/organizations/<uuid:org_id>/reactivate', methods=['POST'])
@super_admin_required
def reactivate_org(org_id):
    org = _org_or_404(org_id)
    _run(lambda: services.reactivate_org(_actor(), org), f'"{org.name}" is active again.')
    return _back_to_org(org)


@superadmin_bp.route('/organizations/<uuid:org_id>/delete', methods=['POST'])
@super_admin_required
def delete_org(org_id):
    org = _org_or_404(org_id)
    if (request.form.get('confirm_name') or '').strip() != org.name:
        flash('Type the organisation name exactly to delete it.', 'danger')
        return _back_to_org(org)
    _run(lambda: services.soft_delete_org(_actor(), org),
         f'"{org.name}" deleted. Its data is kept and it can be restored.')
    return _back_to_org(org)


@superadmin_bp.route('/organizations/<uuid:org_id>/cancel-subscription', methods=['POST'])
@super_admin_required
def cancel_subscription(org_id):
    org = _org_or_404(org_id)
    message, ok = _run(lambda: services.cancel_subscription(_actor(), org))
    if ok:
        flash(message, 'success')
    return _back_to_org(org)


@superadmin_bp.route('/organizations/<uuid:org_id>/change-plan', methods=['POST'])
@super_admin_required
def change_plan(org_id):
    org = _org_or_404(org_id)
    plan = _plan(request.form.get('plan_id'))
    _run(lambda: services.change_plan(_actor(), org, plan, _date(request.form.get('until'))),
         f'Plan for "{org.name}" changed to {plan.name if plan else ""}.')
    return _back_to_org(org)


@superadmin_bp.route('/organizations/<uuid:org_id>/extend', methods=['POST'])
@super_admin_required
def extend_access(org_id):
    org = _org_or_404(org_id)
    days = request.form.get('days', type=int)
    plan = _plan(request.form.get('plan_id'))
    until, ok = _run(lambda: services.extend_access(_actor(), org, days, plan))
    if ok:
        flash(f'Access for "{org.name}" extended to {until:%d %b %Y}.', 'success')
    return _back_to_org(org)


@superadmin_bp.route('/organizations/<uuid:org_id>/features', methods=['POST'])
@super_admin_required
def org_features(org_id):
    org = _org_or_404(org_id)
    n, ok = _run(lambda: services.set_org_features(_actor(), org, request.form))
    if ok:
        flash(f'Feature access for "{org.name}" updated ({n} change{"s" if n != 1 else ""}).', 'success')
    return redirect(url_for('superadmin.organization_detail', org_id=org.id) + '#featuresTitle')


# ── Users ─────────────────────────────────────────────────────────────────────

@superadmin_bp.route('/users')
@super_admin_required
def users():
    filters = {k: request.args.get(k, '') for k in ('q', 'org', 'role', 'banned')}
    pagination, rows = services.list_users(filters['q'], _uuid(filters['org']), filters['role'],
                                           filters['banned'], _page())
    return render_template('superadmin/users.html', pagination=pagination, rows=rows, filters=filters,
                           orgs=services.org_choices())


@superadmin_bp.route('/users/<uuid:user_id>')
@super_admin_required
def user_detail(user_id):
    user = _user_or_404(user_id)
    return render_template('superadmin/user_detail.html', user=user,
                           memberships=services.memberships_for([user.id]).get(user.id, []),
                           audit=services.audit_for_user(user))


def _back_to_user(user):
    return redirect(url_for('superadmin.user_detail', user_id=user.id))


@superadmin_bp.route('/users/<uuid:user_id>/ban', methods=['POST'])
@super_admin_required
def ban_user(user_id):
    user = _user_or_404(user_id)
    _run(lambda: services.ban_user(_actor(), user, request.form.get('reason', '')),
         f'{user.email} is banned and was signed out.')
    return _back_to_user(user)


@superadmin_bp.route('/users/<uuid:user_id>/unban', methods=['POST'])
@super_admin_required
def unban_user(user_id):
    user = _user_or_404(user_id)
    _run(lambda: services.unban_user(_actor(), user), f'{user.email} can sign in again.')
    return _back_to_user(user)


@superadmin_bp.route('/users/<uuid:user_id>/force-password-reset', methods=['POST'])
@super_admin_required
def force_password_reset(user_id):
    user = _user_or_404(user_id)
    sent, ok = _run(lambda: services.force_password_reset(_actor(), user))
    if ok:
        flash(f'{user.email} was signed out and must set a new password. '
              + ('A reset link was emailed.' if sent else 'The reset email could not be sent; '
                 'they can use "Forgot password" on the sign-in page.'), 'success' if sent else 'warning')
    return _back_to_user(user)


@superadmin_bp.route('/users/<uuid:user_id>/impersonate', methods=['POST'])
@super_admin_required
def impersonate(user_id):
    user = _user_or_404(user_id)
    org, ok = _run(lambda: services.impersonate(_actor(), user))
    if not ok:
        return _back_to_user(user)
    flash(f'You are signed in as {user.email} ({org.name}). Use "Return to super admin" to go back.', 'warning')
    return redirect(url_for('main.index'))


@superadmin_bp.route('/impersonation/stop', methods=['POST'])
@login_required
def stop_impersonation():
    # Not super_admin_required: the session currently belongs to the impersonated user.
    if not session.get(services.IMPERSONATOR_KEY):
        abort(404)
    actor = services.stop_impersonation()
    if actor is None:
        flash('Please sign in again.', 'info')
        return redirect(url_for('auth.login'))
    flash('Welcome back to the platform console.', 'success')
    return redirect(url_for('superadmin.users'))


# ── Audit log ─────────────────────────────────────────────────────────────────

@superadmin_bp.route('/audit')
@super_admin_required
def audit_log():
    filters = {k: request.args.get(k, '') for k in ('actor', 'action', 'from', 'to')}
    pagination = services.search_audit(_uuid(filters['actor']), filters['action'] or None,
                                       _date(filters['from']), _date(filters['to']), _page())
    actors = {p.id: p for p in services.super_admins()}
    return render_template('superadmin/audit.html', pagination=pagination, filters=filters,
                           actions=services.audit_actions(), actors=actors)


# ── Own security (TOTP) ───────────────────────────────────────────────────────

_PENDING_TOTP = '_pending_totp_secret'


@superadmin_bp.route('/security', methods=['GET', 'POST'])
@super_admin_required
def security():
    actor = _actor()
    if request.method == 'POST':
        secret = session.get(_PENDING_TOTP)
        _, ok = _run(lambda: services.enable_totp(actor, secret, request.form.get('code', '')),
                     'Two-factor sign-in is on. You will be asked for a code at every sign-in.')
        if ok:
            session.pop(_PENDING_TOTP, None)
        return redirect(url_for('superadmin.security'))
    qr = uri = secret = None
    if not actor.totp_enabled:
        secret = session.get(_PENDING_TOTP) or totp.new_secret()
        session[_PENDING_TOTP] = secret
        uri = totp.provisioning_uri(secret, actor.email)
        qr = totp.qr_data_uri(uri)
    return render_template('superadmin/security.html', secret=secret, qr=qr, uri=uri)


@superadmin_bp.route('/security/disable', methods=['POST'])
@super_admin_required
def disable_totp():
    _run(lambda: services.disable_totp(_actor(), request.form.get('code', '')), 'Two-factor sign-in is off.')
    return redirect(url_for('superadmin.security'))


# ── Search ────────────────────────────────────────────────────────────────────

@superadmin_bp.route('/search')
@super_admin_required
def search():
    results = services.global_search(request.args.get('q', ''))
    return render_template('superadmin/search.html', results=results)


# ── Bulk actions ──────────────────────────────────────────────────────────────

def _report_bulk(done: int, problems: list[str], noun: str) -> None:
    if done:
        flash(f'Done for {done} {noun}{"" if done == 1 else "s"}.', 'success')
    for msg in problems[:5]:
        flash(msg, 'warning')
    if len(problems) > 5:
        flash(f'…and {len(problems) - 5} more skipped.', 'warning')
    if not done and not problems:
        flash(f'Select at least one {noun}.', 'info')


@superadmin_bp.route('/users/bulk', methods=['POST'])
@super_admin_required
def bulk_users():
    result, ok = _run(lambda: services.bulk_users(_actor(), request.form.get('action', ''),
                                                  request.form.getlist('ids'), request.form.get('reason', '')))
    if ok:
        _report_bulk(*result, 'user')
    return redirect(request.form.get('back') if (request.form.get('back') or '').startswith('/superadmin/')
                    else url_for('superadmin.users'))


@superadmin_bp.route('/organizations/bulk', methods=['POST'])
@super_admin_required
def bulk_orgs():
    result, ok = _run(lambda: services.bulk_orgs(_actor(), request.form.get('action', ''),
                                                 request.form.getlist('ids'), request.form.get('reason', '')))
    if ok:
        _report_bulk(*result, 'organisation')
    return redirect(request.form.get('back') if (request.form.get('back') or '').startswith('/superadmin/')
                    else url_for('superadmin.organizations'))


@superadmin_bp.route('/users/<uuid:user_id>/verify-email', methods=['POST'])
@super_admin_required
def verify_email(user_id):
    user = _user_or_404(user_id)
    _run(lambda: services.verify_email(_actor(), user), f'{user.email} is marked as verified.')
    return _back_to_user(user)


# ── Exports ───────────────────────────────────────────────────────────────────

@superadmin_bp.route('/export/<any(organizations, users, audit):kind>.csv')
@super_admin_required
def export(kind):
    body = services.export_csv(_actor(), kind, request.args)
    name = f'labcore-{kind}-{date.today():%Y%m%d}.csv'
    return Response('\ufeff' + body, mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{name}"'})


# ── Revenue & plans ───────────────────────────────────────────────────────────

@superadmin_bp.route('/revenue')
@super_admin_required
def revenue():
    tab = request.args.get('tab', 'payments')
    status = request.args.get('status', '')
    q = request.args.get('q', '')
    state = request.args.get('state', 'live')
    if tab == 'subscriptions':
        pagination = services.list_subscriptions(state if state in services.SUB_FILTERS else 'live', _page())
    else:
        tab = 'payments'
        pagination = services.list_payments(status, q, _page())
    return render_template('superadmin/revenue.html', tab=tab, pagination=pagination, status=status, q=q,
                           state=state, summary=services.revenue_summary(),
                           payment_statuses=services.PAYMENT_STATUSES, sub_filters=services.SUB_FILTERS)


@superadmin_bp.route('/plans')
@super_admin_required
def plans_page():
    return render_template('superadmin/plans.html', rows=services.plan_overview())


@superadmin_bp.route('/plans/<uuid:plan_id>/toggle', methods=['POST'])
@super_admin_required
def toggle_plan(plan_id):
    plan = _plan(plan_id)
    if plan is None:
        abort(404)
    field = request.form.get('field', '')
    new, ok = _run(lambda: services.toggle_plan(_actor(), plan, field))
    if ok:
        label = {'is_public': ('shown on the pricing page' if new else 'hidden from the pricing page'),
                 'is_active': ('on sale again' if new else 'retired; current subscribers keep it')}[field]
        flash(f'{plan.name} ({plan.billing_period}) is {label}.', 'success')
    return redirect(url_for('superadmin.plans_page'))


def _lab_plan_or_404(plan_id) -> plans:
    plan = _plan(plan_id)
    if plan is None or (plan.audience or 'lab') != 'lab':
        abort(404)
    return plan


@superadmin_bp.route('/plans/new', methods=['GET', 'POST'])
@super_admin_required
def new_plan():
    return _plan_editor(None)


@superadmin_bp.route('/plans/<uuid:plan_id>/edit', methods=['GET', 'POST'])
@super_admin_required
def edit_plan(plan_id):
    return _plan_editor(_lab_plan_or_404(plan_id))


def _plan_editor(plan):
    form = request.form if request.method == 'POST' else None
    if form is not None:
        try:
            saved, notes = services.save_plan(_actor(), plan, services.parse_plan_form(form, creating=plan is None))
        except SuperAdminError as e:
            flash(e.message, 'danger')
        else:
            verb = 'created' if plan is None else ('repriced' if saved is not plan else 'saved')
            flash(f'{saved.name} ({saved.billing_period}) {verb}.', 'success')
            for note in notes:
                flash(note, 'info')
            return redirect(url_for('superadmin.plans_page'))
    from app.billing.features import FEATURES, KIND_LABELS, LEVEL_NAMES, clean_overrides, plan_level
    return render_template('superadmin/plan_form.html', plan=plan, form=form,
                           all_features=FEATURES, kind_labels=KIND_LABELS, level_names=LEVEL_NAMES,
                           plan_switches=clean_overrides(plan.feature_overrides) if plan else {},
                           tier_level=plan_level(plan) if plan else None,
                           has_history=bool(plan) and services.plan_has_history(plan),
                           periods=services.BILLING_PERIODS)


@superadmin_bp.route('/plans/<uuid:plan_id>/link-razorpay', methods=['POST'])
@super_admin_required
def link_razorpay_plan(plan_id):
    plan = _lab_plan_or_404(plan_id)
    _, ok = _run(lambda: services.link_gateway_plan(_actor(), plan, request.form.get('razorpay_plan_id')),
                 f'{plan.name} ({plan.billing_period}) is linked to its Razorpay plan.')
    return redirect(url_for('superadmin.plans_page') if ok else url_for('superadmin.edit_plan', plan_id=plan.id))


@superadmin_bp.route('/plans/<uuid:plan_id>/sync', methods=['POST'])
@super_admin_required
def sync_plan(plan_id):
    plan = _lab_plan_or_404(plan_id)
    _run(lambda: services.sync_plan(_actor(), plan), f'{plan.name} ({plan.billing_period}) is synced with Razorpay.')
    return redirect(url_for('superadmin.plans_page'))


# ── Platform settings ─────────────────────────────────────────────────────────

@superadmin_bp.route('/settings', methods=['GET', 'POST'])
@super_admin_required
def platform_settings():
    from app.services import platform_settings as ps
    if request.method == 'POST':
        section = request.form.get('section')
        f = request.form
        if section == 'announcement':
            level = f.get('level') if f.get('level') in ps.ANNOUNCEMENT_LEVELS else 'info'
            ps.save(_actor(), 'announcement', {'enabled': f.get('enabled') == 'on',
                                               'message': (f.get('message') or '').strip()[:500], 'level': level})
            flash('Announcement saved.', 'success')
        elif section == 'maintenance':
            ps.save(_actor(), 'maintenance', {'enabled': f.get('enabled') == 'on',
                                              'message': (f.get('message') or '').strip()[:500]
                                              or ps.DEFAULTS['maintenance']['message']})
            flash('Maintenance mode is ' + ('ON: only super admins can use LABCORE.' if f.get('enabled') == 'on'
                                            else 'off.'), 'warning' if f.get('enabled') == 'on' else 'success')
        elif section == 'registrations':
            ps.save(_actor(), 'registrations', {'labs': f.get('labs') == 'on', 'vendors': f.get('vendors') == 'on'})
            flash('Registration settings saved.', 'success')
        else:
            abort(400)
        return redirect(url_for('superadmin.platform_settings'))
    return render_template('superadmin/settings.html', settings=ps.all_settings(), levels=ps.ANNOUNCEMENT_LEVELS)
