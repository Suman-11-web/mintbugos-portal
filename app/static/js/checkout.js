/**
 * SampattuPay Checkout SDK Integration & Authoritative Backend Status Verification.
 * Frontend SDK callbacks trigger server verification; licences are unlocked only when
 * GET /api/orders/<order_code>/status confirms backend settlement.
 */
(function () {
  'use strict';

  var cfg = window.MINTBUG_CHECKOUT;
  if (!cfg) return;

  var sdkPill = document.getElementById('sdk-pill');
  var launchBtn = document.getElementById('launch-pay-btn');
  var checkBtn = document.getElementById('check-status-btn');
  var statusBanner = document.getElementById('checkout-status-banner');
  var pollTimer = null;

  function updateStepper(activeStep) {
    var items = document.querySelectorAll('#checkout-stepper .step-item');
    items.forEach(function (item) {
      var step = parseInt(item.getAttribute('data-step') || '1', 10);
      item.classList.remove('active', 'done');
      if (step < activeStep) {
        item.classList.add('done');
      } else if (step === activeStep) {
        item.classList.add('active');
        if (typeof window.gsap !== 'undefined' && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
          window.gsap.fromTo(item, { scale: 0.97 }, { scale: 1, duration: 0.35, ease: 'power2.out' });
        }
      }
    });
  }

  function setStatusBanner(kind, statusLabel, detail) {
    if (!statusBanner) return;
    statusBanner.className = 'alert alert-' + kind;
    statusBanner.textContent = '';
    var strong = document.createElement('strong');
    strong.textContent = 'Order Status: ';
    var span = document.createElement('span');
    span.id = 'status-text';
    span.className = 'mono';
    span.textContent = String(statusLabel || '').toUpperCase();
    statusBanner.appendChild(strong);
    statusBanner.appendChild(span);
    statusBanner.appendChild(document.createTextNode(' — ' + String(detail || '')));
  }

  function loadSampattuPaySdk() {
    if (!cfg.sdk || !cfg.sdk.configured) {
      if (sdkPill) {
        sdkPill.className = 'badge badge-amber';
        sdkPill.textContent = 'Unavailable';
      }
      return;
    }

    var script = document.createElement('script');
    script.src = cfg.sdk.sdkUrl;
    script.async = true;
    script.onload = function () {
      if (sdkPill) {
        sdkPill.className = 'badge badge-emerald';
        sdkPill.textContent = 'Ready for UPI Payment';
      }
      if (launchBtn) {
        launchBtn.disabled = false;
        if (launchBtn.getAttribute('data-label')) {
          launchBtn.textContent = launchBtn.getAttribute('data-label');
        }
      }
    };
    script.onerror = function () {
      if (sdkPill) {
        sdkPill.className = 'badge badge-rose';
        sdkPill.textContent = 'Gateway Offline';
      }
      if (launchBtn) {
        launchBtn.disabled = true;
        launchBtn.textContent = 'Gateway Unavailable';
      }
      setStatusBanner('error', 'offline', 'could not connect to SampattuPay UPI. Please refresh this page and try again.');
    };
    document.head.appendChild(script);
  }

  async function sendClientHint(payload) {
    updateStepper(3);
    setStatusBanner('info', 'verifying', 'confirming your UPI transaction with SampattuPay...');
    try {
      await fetch('/api/orders/' + encodeURIComponent(cfg.orderCode) + '/client-hint', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload || {})
      });
    } catch (_err) {}
    startPolling();
  }

  async function pollBackendStatus() {
    try {
      var res = await fetch('/api/orders/' + encodeURIComponent(cfg.orderCode) + '/status', {
        headers: { Accept: 'application/json' }
      });
      var data = await res.json();
      if (!data || !data.ok) return;

      if (data.verified && data.status === 'paid' && data.success_url) {
        stopPolling();
        updateStepper(4);
        setStatusBanner('success', 'paid', 'payment verified! Preparing your MintBug Pro licence key...');
        setTimeout(function () {
          window.location.href = data.success_url;
        }, 650);
        return;
      }

      if (data.status === 'verifying') {
        updateStepper(3);
        setStatusBanner('info', 'verifying', 'confirming your UPI transaction...');
      } else if (data.status === 'failed' || data.status === 'expired') {
        stopPolling();
        setStatusBanner('error', data.status, 'payment was not completed. Please try again.');
      } else {
        setStatusBanner('info', data.status || 'pending', 'awaiting UPI payment confirmation.');
      }
    } catch (_err) {}
  }

  function startPolling() {
    pollBackendStatus();
    if (!pollTimer) {
      pollTimer = window.setInterval(pollBackendStatus, 2500);
    }
  }

  function stopPolling() {
    if (pollTimer) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function launchSampattuPay() {
    var sdk = window.PaymentGateway || window.PayLoom;
    if (!sdk || typeof sdk.pay !== 'function') return;

    // Always invoke SampattuPay embed mode with apiKey + amount + orderId (never sessionToken)
    // so GET /api/embed/<apiKey> creates a LiveCheckoutIntent, appears in Live Checkout Radar,
    // and activates live AutoSync polling + automatic redirect on payment.
    var opts = {
      apiKey: cfg.sdk.apiKey,
      apiBaseUrl: cfg.sdk.apiBaseUrl,
      amount: Number(cfg.amountInr),
      orderId: cfg.orderCode,
      title: cfg.productName + ' — Lifetime Licence',
      description: 'Order ' + cfg.orderCode,
      customerName: cfg.customerName,
      onPaid: function (data) {
        sendClientHint(data);
      },
      onUtrSubmit: function (data) {
        sendClientHint(data);
      },
      onStay: function () {},
      onCancel: function () {
        stopPolling();
        setStatusBanner('warn', 'cancelled', 'payment was cancelled. Click Pay with SampattuPay whenever you are ready to retry.');
      }
    };

    sdk.pay(opts);
    startPolling();
  }

  function initReturnState() {
    var params = new URLSearchParams(window.location.search);
    if (params.get('returning') === '1') {
      updateStepper(3);
      setStatusBanner('info', 'verifying', 'confirming your UPI payment with SampattuPay...');
      startPolling();
    } else if (params.get('cancelled') === '1') {
      setStatusBanner('warn', 'cancelled', 'payment was cancelled. You can retry UPI checkout below.');
    }
  }

  if (launchBtn) launchBtn.addEventListener('click', launchSampattuPay);
  if (checkBtn) checkBtn.addEventListener('click', pollBackendStatus);

  document.addEventListener('DOMContentLoaded', function () {
    loadSampattuPaySdk();
    initReturnState();
  });
  window.addEventListener('beforeunload', stopPolling);
})();
