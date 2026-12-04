/* Subscription checkout.
 *
 * The browser only ever sends a plan id. Razorpay Checkout's success callback
 * is passed to the server, which verifies it and asks Razorpay for the real
 * state; the page then polls until the server reports the plan active. A
 * closed or failed checkout never changes anything.
 */
(function () {
  'use strict';
  var root = document.querySelector('[data-billing]');
  if (!root) return;
  var urls = root.dataset;
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  var box = document.getElementById('billingMessage');

  function say(text, tone) {
    if (!box) return;
    box.className = 'alert alert-' + (tone || 'info');
    box.textContent = text;
    box.hidden = false;
    box.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify(body || {})
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.error || 'Something went wrong. Please try again.');
        return d;
      });
    });
  }

  function busy(btn, on) {
    if (!btn) return;
    if (on) { btn.dataset.label = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Please wait'; }
    else { btn.disabled = false; if (btn.dataset.label) btn.innerHTML = btn.dataset.label; }
  }

  function poll(subId, tries) {
    return fetch(urls.statusUrl + '?subscription_id=' + encodeURIComponent(subId), { headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.active) {
          say('Payment confirmed by Razorpay. Your ' + d.plan_name + ' plan is active.', 'success');
          setTimeout(function () { window.location = d.redirect_url; }, 1500);
        } else if (d.scheduled) {
          say('Your change to ' + d.plan_name + ' is authorised and starts when your current paid period ends.', 'success');
          setTimeout(function () { window.location = d.redirect_url; }, 2500);
        } else if (tries > 0) {
          setTimeout(function () { poll(subId, tries - 1); }, 2500);
        } else {
          say('Razorpay has your payment and is still confirming it. Your plan switches automatically once it does; '
              + 'you can leave this page.', 'info');
        }
      })
      .catch(function () { if (tries > 0) setTimeout(function () { poll(subId, tries - 1); }, 4000); });
  }

  function openCheckout(d, btn) {
    if (!window.Razorpay) { say('The payment window could not load. Check your connection and try again.', 'danger'); busy(btn, false); return; }
    var rzp = new window.Razorpay({
      key: d.key_id,
      subscription_id: d.subscription_id,
      name: 'LabMate',
      description: d.description,
      prefill: d.prefill || {},
      theme: { color: '#2563eb' },
      handler: function (res) {
        say('Payment submitted. Confirming with Razorpay…', 'info');
        post(urls.confirmUrl, res)
          .then(function (s) {
            if (s.active || s.scheduled) return poll(d.subscription_id, 0);
            poll(d.subscription_id, 16);
          })
          .catch(function (e) { say(e.message, 'warning'); poll(d.subscription_id, 16); });
      },
      modal: { ondismiss: function () { busy(btn, false); say('Checkout closed. You have not been charged.', 'secondary'); } }
    });
    rzp.on('payment.failed', function (r) {
      var why = (r && r.error && r.error.description) || 'The payment did not go through.';
      say(why + ' You have not been charged. Try again or use another payment method.', 'danger');
    });
    rzp.open();
  }

  function choose(btn) {
    busy(btn, true);
    post(urls.subscribeUrl, { plan_id: btn.dataset.planId })
      .then(function (d) {
        if (d.status === 'checkout') {
          if (d.starts_on) say('Your new plan will start on ' + d.starts_on + ', when your current paid period ends.', 'info');
          openCheckout(d, btn);
        } else {
          say(d.message, 'success');
          setTimeout(function () { window.location.reload(); }, 2500);
        }
      })
      .catch(function (e) { busy(btn, false); say(e.message, 'danger'); });
  }

  document.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-plan-id]');
    if (btn) {
      e.preventDefault();
      var ask = btn.dataset.ask;
      if (ask && window.confirmAction) {
        window.confirmAction({ title: btn.dataset.askTitle || 'Change plan?', message: ask, ok: btn.dataset.askOk || 'Continue', tone: 'warning' })
          .then(function (ok) { if (ok) choose(btn); });
      } else {
        choose(btn);
      }
      return;
    }
    var resume = e.target.closest('[data-resume-checkout]');
    if (resume) {
      e.preventDefault();
      openCheckout(JSON.parse(resume.dataset.resumeCheckout), resume);
      return;
    }
    var cancel = e.target.closest('[data-cancel-subscription]');
    if (cancel) {
      e.preventDefault();
      var go = function () {
        busy(cancel, true);
        post(urls.cancelUrl).then(function (d) { say(d.message, 'success'); setTimeout(function () { window.location.reload(); }, 2000); })
          .catch(function (err) { busy(cancel, false); say(err.message, 'danger'); });
      };
      if (window.confirmAction) {
        window.confirmAction({ title: 'Stop renewal?', message: cancel.dataset.cancelSubscription, ok: 'Stop renewal' })
          .then(function (ok) { if (ok) go(); });
      } else { go(); }
    }
  });

  // Period toggle on the pricing page.
  var toggles = document.querySelectorAll('input[name="period"]');
  function showPeriod(p) {
    document.querySelectorAll('[data-period]').forEach(function (el) { el.hidden = el.dataset.period !== p; });
  }
  toggles.forEach(function (t) { t.addEventListener('change', function () { showPeriod(t.value); }); });
  var checked = document.querySelector('input[name="period"]:checked');
  if (checked) showPeriod(checked.value);
})();
