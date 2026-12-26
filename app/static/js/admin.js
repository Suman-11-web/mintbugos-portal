/**
 * Private Admin Console Controller
 * Uses dynamic stealth baseUrl from window.MINTBUG_ADMIN.baseUrl
 */
(function () {
  'use strict';

  var adminCfg = window.MINTBUG_ADMIN || {};
  var baseUrl = (adminCfg.baseUrl || '/mb-ops-7x9k').replace(/\/+$/, '');
  var searchTimer = null;

  var searchInput = document.getElementById('admin-search');
  var orderStatusSelect = document.getElementById('order-status-filter');
  var licenceStatusSelect = document.getElementById('licence-status-filter');
  var refreshBtn = document.getElementById('refresh-dashboard-btn');
  var toastEl = document.getElementById('admin-toast');

  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function showToast(kind, message) {
    if (!toastEl) return;
    toastEl.className = 'alert alert-' + kind;
    toastEl.textContent = message;
    toastEl.classList.remove('hidden');
    window.setTimeout(function () {
      toastEl.classList.add('hidden');
    }, 4000);
  }

  function badgeClass(status) {
    var s = String(status || '').toLowerCase();
    if (s === 'paid' || s === 'active' || s === 'sent' || s === 'verified') return 'badge-emerald';
    if (s === 'pending' || s === 'verifying' || s === 'suspended' || s === 'simulated') return 'badge-amber';
    if (s === 'failed' || s === 'revoked' || s === 'expired') return 'badge-rose';
    return 'badge-neutral';
  }

  function renderMetrics(m) {
    document.getElementById('kpi-total-orders').textContent = String(m.total_orders || 0);
    document.getElementById('kpi-paid').textContent = String(m.successful_payments || 0);
    document.getElementById('kpi-pending').textContent = String(m.pending_payments || 0);
    document.getElementById('kpi-licences').textContent = String(m.generated_licences || 0);
    document.getElementById('kpi-revenue').textContent =
      '₹' + Number(m.verified_revenue_inr || 0).toLocaleString('en-IN');
  }

  function renderOrders(orders) {
    var tbody = document.getElementById('orders-tbody');
    if (!orders.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="text-muted">No matching orders found.</td></tr>';
      return;
    }
    tbody.innerHTML = orders
      .map(function (o) {
        var refParts = [];
        if (o.gateway_reference) refParts.push(esc(o.gateway_reference));
        if (o.utr) refParts.push('UTR: ' + esc(o.utr));
        var refText = refParts.length ? refParts.join('<br/>') : '<span class="text-muted">—</span>';
        var licText = o.licence_key
          ? '<span class="mono" style="color:var(--accent-emerald);">' + esc(o.licence_key) + '</span>'
          : '<span class="text-muted">Not issued</span>';
        return (
          '<tr>' +
          '<td class="mono"><strong>' + esc(o.order_code) + '</strong></td>' +
          '<td>' + esc(o.customer_name) + '<br/><span class="text-muted mono" style="font-size:0.76rem;">' + esc(o.customer_email) + '</span></td>' +
          '<td><strong>₹' + Number(o.amount_inr || 0).toLocaleString('en-IN') + '</strong></td>' +
          '<td><span class="badge ' + badgeClass(o.status) + '">' + esc(o.status) + '</span></td>' +
          '<td class="mono" style="font-size:0.78rem;">' + refText + '</td>' +
          '<td>' + licText + '</td>' +
          '<td class="mono text-muted" style="font-size:0.76rem;">' + esc(o.created_at) + '</td>' +
          '<td style="white-space:nowrap;">' +
          '<button class="btn btn-ghost btn-sm" style="color:var(--accent-rose);" data-delete-order-id="' + o.id + '" data-delete-order-code="' + esc(o.order_code) + '">Delete</button>' +
          '</td>' +
          '</tr>'
        );
      })
      .join('');
  }

  function renderLicences(licences) {
    var tbody = document.getElementById('licences-tbody');
    if (!licences.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="text-muted">No generated licences match your filter.</td></tr>';
      return;
    }
    tbody.innerHTML = licences
      .map(function (l) {
        var actSummary =
          '<strong>' + esc(l.activation_count) + '/' + esc(l.max_activations) + '</strong> seats';
        if (l.activations && l.activations.length) {
          actSummary +=
            '<br/><span class="text-muted mono" style="font-size:0.72rem;">' +
            l.activations.map(function (a) { return esc(a.device_label || a.machine_fingerprint); }).join(', ') +
            '</span>';
        }
        var buttons = '';
        if (l.status !== 'active') {
          buttons += '<button class="btn btn-ghost btn-sm" data-lic-action="active" data-lic-id="' + l.id + '">Activate</button> ';
        }
        if (l.status === 'active') {
          buttons += '<button class="btn btn-ghost btn-sm" data-lic-action="suspended" data-lic-id="' + l.id + '">Suspend</button> ';
        }
        if (l.status !== 'revoked') {
          buttons += '<button class="btn btn-ghost btn-sm" style="color:var(--accent-rose);" data-lic-action="revoked" data-lic-id="' + l.id + '">Revoke</button>';
        }
        return (
          '<tr>' +
          '<td class="mono" style="color:var(--accent-emerald);"><strong>' + esc(l.licence_key) + '</strong></td>' +
          '<td>' + esc(l.customer_name) + '<br/><span class="text-muted mono" style="font-size:0.75rem;">' + esc(l.order_code) + '</span></td>' +
          '<td><span class="badge ' + badgeClass(l.status) + '">' + esc(l.status) + '</span></td>' +
          '<td>' + actSummary + '</td>' +
          '<td class="mono text-muted" style="font-size:0.76rem;">' + esc(l.issued_at) + '</td>' +
          '<td style="white-space:nowrap;">' + buttons + '</td>' +
          '</tr>'
        );
      })
      .join('');
  }

  function renderCustomers(customers) {
    var tbody = document.getElementById('customers-tbody');
    if (!customers.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="text-muted">No customers recorded yet.</td></tr>';
      return;
    }
    tbody.innerHTML = customers
      .map(function (c) {
        return (
          '<tr>' +
          '<td><strong>' + esc(c.full_name) + '</strong></td>' +
          '<td class="mono" style="font-size:0.8rem;">' + esc(c.email) + '</td>' +
          '<td class="mono" style="font-size:0.8rem;">' + esc(c.phone || '—') + '</td>' +
          '<td>' + esc(c.organization || '—') + '</td>' +
          '<td>' + esc(c.order_count || 0) + ' (' + esc(c.paid_orders || 0) + ' paid)</td>' +
          '<td>' + esc(c.licence_count || 0) + '</td>' +
          '</tr>'
        );
      })
      .join('');
  }

  function renderEmails(emails) {
    var tbody = document.getElementById('emails-tbody');
    if (!emails.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-muted">No email delivery logs yet.</td></tr>';
      return;
    }
    tbody.innerHTML = emails
      .map(function (e) {
        var previewId = 'email-preview-' + e.id;
        var previewContent = esc(e.body_preview || 'No preview available.');
        if (e.error_message) {
          previewContent += '\n\nSMTP Error: ' + esc(e.error_message);
        }
        return (
          '<tr>' +
          '<td class="mono">' + esc(e.order_code || '—') + '</td>' +
          '<td class="mono" style="font-size:0.8rem;">' + esc(e.recipient_email) + '</td>' +
          '<td>' + esc(e.subject) + '</td>' +
          '<td><span class="badge ' + badgeClass(e.delivery_mode) + '">' + esc(e.delivery_mode) + '</span></td>' +
          '<td><span class="badge ' + badgeClass(e.status) + '">' + esc(e.status) + '</span></td>' +
          '<td class="mono text-muted" style="font-size:0.76rem;">' + esc(e.created_at) + '</td>' +
          '<td><button class="btn btn-ghost btn-sm" data-toggle-email="' + previewId + '">View</button></td>' +
          '</tr>' +
          '<tr id="' + previewId + '" class="hidden"><td colspan="7"><div class="email-sim-box" style="margin-top:0;">' + previewContent + '</div></td></tr>'
        );
      })
      .join('');
  }

  async function loadOverview() {
    var params = new URLSearchParams();
    if (searchInput && searchInput.value.trim()) params.set('q', searchInput.value.trim());
    if (orderStatusSelect) params.set('status', orderStatusSelect.value);
    if (licenceStatusSelect) params.set('licence_status', licenceStatusSelect.value);

    try {
      var res = await fetch(baseUrl + '/api/overview?' + params.toString(), {
        headers: { Accept: 'application/json' }
      });
      if (res.status === 401) {
        window.location.href = baseUrl + '/login';
        return;
      }
      var data = await res.json();
      if (!data.ok) {
        showToast('error', data.error || 'Failed to load dashboard data.');
        return;
      }
      renderMetrics(data.metrics || {});
      renderOrders(data.orders || []);
      renderLicences(data.licences || []);
      renderCustomers(data.customers || []);
      renderEmails(data.emails || []);
    } catch (_err) {
      showToast('error', 'Network error while fetching dashboard overview.');
    }
  }

  async function updateLicenceStatus(licenceId, status) {
    try {
      var res = await fetch(baseUrl + '/api/licences/' + encodeURIComponent(licenceId) + '/status', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': adminCfg.csrfToken || ''
        },
        body: JSON.stringify({
          status: status,
          reason: status === 'revoked' ? 'Revoked via Operations Console' : ''
        })
      });
      var data = await res.json();
      if (!res.ok || !data.ok) {
        showToast('error', data.error || 'Could not update licence status.');
        return;
      }
      showToast('success', 'Licence updated to ' + status.toUpperCase() + '.');
      loadOverview();
    } catch (_err) {
      showToast('error', 'Network error updating licence.');
    }
  }

  async function deleteOrder(orderId, orderCode) {
    if (!window.confirm('Delete order ' + orderCode + ' and its linked payment/licence records? This cannot be undone.')) {
      return;
    }
    try {
      var res = await fetch(baseUrl + '/api/orders/' + encodeURIComponent(orderId), {
        method: 'DELETE',
        headers: {
          'X-CSRF-Token': adminCfg.csrfToken || '',
          Accept: 'application/json'
        }
      });
      var data = await res.json();
      if (!res.ok || !data.ok) {
        showToast('error', data.error || 'Could not delete order.');
        return;
      }
      showToast('success', 'Deleted order ' + (data.deleted_order_code || orderCode) + '.');
      loadOverview();
    } catch (_err) {
      showToast('error', 'Network error deleting order.');
    }
  }

  function switchTab(tabName) {
    document.querySelectorAll('.tab-btn').forEach(function (btn) {
      btn.classList.toggle('active', btn.getAttribute('data-tab') === tabName);
    });
    ['orders', 'licences', 'customers', 'emails'].forEach(function (name) {
      var panel = document.getElementById('panel-' + name);
      if (panel) panel.classList.toggle('hidden', name !== tabName);
    });
    if (orderStatusSelect) orderStatusSelect.classList.toggle('hidden', tabName !== 'orders');
    if (licenceStatusSelect) licenceStatusSelect.classList.toggle('hidden', tabName !== 'licences');
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.tab-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        switchTab(btn.getAttribute('data-tab'));
      });
    });

    if (searchInput) {
      searchInput.addEventListener('input', function () {
        window.clearTimeout(searchTimer);
        searchTimer = window.setTimeout(loadOverview, 240);
      });
    }
    if (orderStatusSelect) orderStatusSelect.addEventListener('change', loadOverview);
    if (licenceStatusSelect) licenceStatusSelect.addEventListener('change', loadOverview);
    if (refreshBtn) refreshBtn.addEventListener('click', loadOverview);

    document.addEventListener('click', function (e) {
      var licBtn = e.target.closest('[data-lic-action]');
      if (licBtn) {
        var id = licBtn.getAttribute('data-lic-id');
        var action = licBtn.getAttribute('data-lic-action');
        if (id && action) updateLicenceStatus(id, action);
        return;
      }
      var delBtn = e.target.closest('[data-delete-order-id]');
      if (delBtn) {
        var orderId = delBtn.getAttribute('data-delete-order-id');
        var orderCode = delBtn.getAttribute('data-delete-order-code') || '';
        if (orderId) deleteOrder(orderId, orderCode);
        return;
      }
      var emailBtn = e.target.closest('[data-toggle-email]');
      if (emailBtn) {
        var row = document.getElementById(emailBtn.getAttribute('data-toggle-email'));
        if (row) {
          row.classList.toggle('hidden');
          emailBtn.textContent = row.classList.contains('hidden') ? 'View' : 'Hide';
        }
      }
    });

    loadOverview();
  });
})();
