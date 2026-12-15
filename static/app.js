/* Vehicle Rental Manager - frontend (plain JavaScript, no framework).
 *
 * How it works, in one minute:
 *  - S holds the app state (who is logged in, which tab, data from the API).
 *  - render() redraws the page from S.
 *  - Buttons carry data-action="..." and forms carry data-form="..."; two listeners
 *    at the bottom find them and call the matching function in `actions` / `forms`.
 */
const $app = document.getElementById('app');
const $modal = document.getElementById('modal');
const S = {
  user: null,
  tab: null,
  data: {},
  filters: { q: '', type: '', from: '', to: '' },
  rentalFilter: '',
  shown: {}, // how many rows each long table is showing (see pager)
  authMode: 'login',
  reqVehicle: null,
};
// The demo-login hint is for your own computer only. On a public site (Render) the admin password is
// your own, and showing the admin email to every visitor would only help someone guess it.
const IS_LOCAL = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
const TYPES = ['Hatchback', 'Sedan', 'SUV', 'Van', 'Pickup'];
const TABS = {
  customer: [['browse', 'Browse vehicles'], ['mine', 'My rentals']],
  admin: [['dashboard', 'Dashboard'], ['vehicles', 'Vehicles'], ['rentals', 'Rentals'], ['returns', 'Returns']],
};

/* ---------- small helpers ---------- */
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = (n) => 'PKR ' + Number(n || 0).toLocaleString('en-PK');
const todayStr = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Karachi' });
const daysBetween = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5) + 1;

async function api(path, method = 'GET', body) {
  const res = await fetch('/api' + path, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
    credentials: 'same-origin',
  });
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (!res.ok) {
    const err = new Error((data && data.error) || 'Request failed (' + res.status + ')');
    err.status = res.status;
    throw err;
  }
  return data;
}

function toast(msg, kind = 'ok') {
  const el = document.createElement('div');
  el.className = 'px-4 py-3 rounded-lg shadow-lg text-sm text-white max-w-xs ' + (kind === 'error' ? 'bg-rose-600' : 'bg-slate-900');
  el.textContent = msg;
  document.getElementById('toasts').appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

function handleErr(e) {
  if (e.status === 401 && S.user) {
    S.user = null;
    closeModal();
    render();
  }
  toast(e.message, 'error');
}

/* ---------- styling shortcuts (full class names so Tailwind can find them) ---------- */
const BTN = {
  primary: 'inline-flex items-center justify-center px-4 py-2 rounded-lg text-sm font-medium bg-indigo-600 text-white hover:bg-indigo-700 transition',
  ghost: 'inline-flex items-center justify-center px-3 py-1.5 rounded-lg text-sm font-medium border border-slate-300 text-slate-700 hover:bg-slate-100 transition',
  green: 'inline-flex items-center justify-center px-3 py-1.5 rounded-lg text-sm font-medium bg-emerald-600 text-white hover:bg-emerald-700 transition',
  red: 'inline-flex items-center justify-center px-3 py-1.5 rounded-lg text-sm font-medium border border-rose-300 text-rose-700 hover:bg-rose-50 transition',
  blue: 'inline-flex items-center justify-center px-3 py-1.5 rounded-lg text-sm font-medium bg-slate-800 text-white hover:bg-slate-900 transition',
};
const INPUT = 'w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500';
const LABEL = 'block text-xs font-medium text-slate-600 mb-1';
const BADGE = {
  pending: 'bg-amber-100 text-amber-800',
  approved: 'bg-emerald-100 text-emerald-800',
  rejected: 'bg-rose-100 text-rose-800',
  cancelled: 'bg-slate-200 text-slate-700',
  returned: 'bg-indigo-100 text-indigo-800',
  available: 'bg-emerald-100 text-emerald-800',
  maintenance: 'bg-amber-100 text-amber-800',
  rented: 'bg-rose-100 text-rose-800',
  overdue: 'bg-rose-600 text-white',
};
const badge = (key, label) =>
  `<span class="inline-block px-2 py-0.5 rounded-full text-xs font-medium ${BADGE[key] || BADGE.cancelled}">${esc(label || key)}</span>`;
const typeOptions = (sel) => TYPES.map((t) => `<option ${t === sel ? 'selected' : ''}>${t}</option>`).join('');
const empty = (msg) => `<div class="text-center text-slate-500 text-sm py-12 bg-white rounded-xl border border-dashed border-slate-300">${esc(msg)}</div>`;

/* ---------- navigation / loading ---------- */
const loaders = {
  browse: async () => {
    const p = new URLSearchParams();
    const f = S.filters;
    if (f.q) p.set('q', f.q);
    if (f.type) p.set('type', f.type);
    if (f.from && f.to) { p.set('from', f.from); p.set('to', f.to); }
    S.data.vehicles = await api('/vehicles?' + p);
  },
  mine: async () => { S.data.rentals = await api('/rentals'); },
  dashboard: async () => {
    [S.data.stats, S.data.pending] = await Promise.all([api('/stats'), api('/rentals?status=pending')]);
  },
  vehicles: async () => { S.data.vehicles = await api('/vehicles'); },
  rentals: async () => { S.data.rentals = await api('/rentals' + (S.rentalFilter ? '?status=' + S.rentalFilter : '')); },
  returns: async () => { S.data.returns = await api('/returns'); },
};

async function go(tab) {
  if (tab !== S.tab) S.shown = {};
  S.tab = tab;
  try { await loaders[tab](); } catch (e) { handleErr(e); }
  render();
}
const defaultTab = () => TABS[S.user.role][0][0];

/* ---------- views ---------- */
function authView() {
  const login = S.authMode === 'login';
  return `
  <div class="min-h-screen flex items-center justify-center p-4">
    <div class="w-full max-w-sm">
      <div class="text-center mb-6">
        <div class="mx-auto mb-3 h-12 w-12 rounded-xl bg-indigo-600 text-white flex items-center justify-center text-xl font-bold">VR</div>
        <h1 class="text-2xl font-semibold">Vehicle Rental Manager</h1>
        <p class="text-sm text-slate-500 mt-1">${login ? 'Log in to continue' : 'Create a customer account'}</p>
      </div>
      <form data-form="${login ? 'login' : 'register'}" class="bg-white rounded-xl border border-slate-200 p-6 space-y-4 shadow-sm">
        ${login ? '' : `<div><label class="${LABEL}">Full name</label><input name="name" required class="${INPUT}" placeholder="Ali Khan"></div>`}
        <div><label class="${LABEL}">Email</label><input name="email" type="email" required class="${INPUT}" placeholder="name@company.com"></div>
        <div><label class="${LABEL}">Password</label><input name="password" type="password" required minlength="${login ? 1 : 6}" class="${INPUT}" placeholder="${login ? 'Your password' : 'At least 6 characters'}"></div>
        <button type="submit" class="${BTN.primary} w-full">${login ? 'Log in' : 'Create account'}</button>
      </form>
      <p class="text-center text-sm text-slate-600 mt-4">
        ${login ? 'New here?' : 'Already have an account?'}
        <button data-action="auth-mode" class="text-indigo-600 font-medium hover:underline">${login ? 'Create an account' : 'Log in'}</button>
      </p>
      ${IS_LOCAL ? '<p class="text-center text-xs text-slate-400 mt-6">Demo: admin@rental.pk / admin123 &middot; customer@rental.pk / customer123</p>' : ''}
    </div>
  </div>`;
}

function shell(content) {
  const tabs = TABS[S.user.role]
    .map(([k, label]) => `<button data-action="tab" data-tab="${k}" class="px-3 py-2 text-sm font-medium rounded-lg whitespace-nowrap ${S.tab === k ? 'bg-indigo-50 text-indigo-700' : 'text-slate-600 hover:bg-slate-100'}">${label}</button>`)
    .join('');
  return `
  <header class="bg-white border-b border-slate-200 sticky top-0 z-30">
    <div class="max-w-6xl mx-auto px-4 py-3 flex items-center gap-4 flex-wrap">
      <div class="flex items-center gap-2 mr-2">
        <div class="h-8 w-8 rounded-lg bg-indigo-600 text-white flex items-center justify-center text-sm font-bold">VR</div>
        <span class="font-semibold hidden sm:inline">Vehicle Rental Manager</span>
      </div>
      <nav class="flex gap-1 overflow-x-auto flex-1">${tabs}</nav>
      <div class="flex items-center gap-3 text-sm">
        <span class="text-slate-600 hidden sm:inline">${esc(S.user.name)} ${badge(S.user.role === 'admin' ? 'returned' : 'cancelled', S.user.role)}</span>
        <button data-action="logout" class="${BTN.ghost}">Log out</button>
      </div>
    </div>
  </header>
  <main class="max-w-6xl mx-auto px-4 py-6">${content}</main>`;
}

function vehicleStatusBadge(v) {
  if (v.status === 'maintenance') return badge('maintenance', 'Maintenance');
  if (v.rentedNow) return badge('rented', 'Rented now');
  return badge('available', 'Available');
}

function browseView() {
  const f = S.filters;
  const list = S.data.vehicles || [];
  const cards = list.map((v) => `
    <div class="bg-white rounded-xl border border-slate-200 p-4 flex flex-col shadow-sm">
      <div class="flex items-start justify-between gap-2">
        <div>
          <h3 class="font-semibold">${esc(v.make)} ${esc(v.model)}</h3>
          <p class="text-xs text-slate-500">${esc(v.year)} &middot; ${esc(v.type)} &middot; ${esc(v.plate)}</p>
        </div>
        ${vehicleStatusBadge(v)}
      </div>
      <p class="mt-4 text-2xl font-semibold">${money(v.dailyRate)}<span class="text-sm font-normal text-slate-500"> / day</span></p>
      <div class="mt-4 pt-4 border-t border-slate-100">
        ${v.status === 'maintenance'
          ? '<span class="text-sm text-slate-500">Not available right now</span>'
          : `<button data-action="open-request" data-id="${esc(v.id)}" class="${BTN.primary} w-full">Request rental</button>`}
      </div>
    </div>`).join('');
  const dateNote = f.from && f.to ? `<p class="text-sm text-slate-600 mb-3">Showing vehicles free from <b>${esc(f.from)}</b> to <b>${esc(f.to)}</b>.</p>` : '';
  return `
  <h2 class="text-xl font-semibold mb-4">Browse vehicles</h2>
  <form data-form="filters" class="bg-white rounded-xl border border-slate-200 p-4 mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5 items-end">
    <div class="lg:col-span-2"><label class="${LABEL}">Search</label><input name="q" value="${esc(f.q)}" class="${INPUT}" placeholder="Make, model or plate"></div>
    <div><label class="${LABEL}">Type</label><select name="type" class="${INPUT}"><option value="">All types</option>${typeOptions(f.type)}</select></div>
    <div><label class="${LABEL}">Free from</label><input name="from" type="date" min="${todayStr()}" value="${esc(f.from)}" class="${INPUT}"></div>
    <div><label class="${LABEL}">Free until</label><input name="to" type="date" min="${todayStr()}" value="${esc(f.to)}" class="${INPUT}"></div>
    <div class="sm:col-span-2 lg:col-span-5 flex gap-2">
      <button type="submit" class="${BTN.primary}">Search</button>
      <button type="button" data-action="clear-filters" class="${BTN.ghost}">Clear</button>
    </div>
  </form>
  ${dateNote}
  ${list.length ? `<div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">${cards}</div>` : empty('No vehicles match your search.')}`;
}

function rentalNote(r) {
  if (r.status === 'rejected' && r.rejectReason) return `<div class="text-xs text-slate-500 mt-1">Reason: ${esc(r.rejectReason)}</div>`;
  if (r.status === 'returned' && r.return) {
    const late = r.return.lateDays ? ` &middot; ${r.return.lateDays} late day(s), fee ${money(r.return.lateFee)}` : ' &middot; on time';
    return `<div class="text-xs text-slate-500 mt-1">Returned ${esc(r.return.returnedAt)}${late}</div>`;
  }
  return '';
}

/* Long tables show 50 rows at a time so thousands of records stay fast. */
const PAGE = 50;
const shownCount = (key) => S.shown[key] || PAGE;
const pager = (key, total) => {
  if (total <= PAGE) return '';
  const n = shownCount(key);
  if (total <= n) return `<p class="text-center text-xs text-slate-400 mt-3">All ${total} shown</p>`;
  return `<div class="text-center mt-4"><button data-action="more" data-key="${key}" class="${BTN.ghost}">Show ${Math.min(PAGE, total - n)} more <span class="text-slate-400">(${n} of ${total} shown)</span></button></div>`;
};

function rentalsTable(list, admin, key = 'rentals') {
  if (!list.length) return empty('Nothing here yet.');
  const t = todayStr();
  const rows = list.slice(0, shownCount(key)).map((r) => {
    const v = r.vehicle ? `${esc(r.vehicle.make)} ${esc(r.vehicle.model)} <span class="text-xs text-slate-500">${esc(r.vehicle.plate)}</span>` : '<span class="text-slate-400">Deleted vehicle</span>';
    const overdue = r.status === 'approved' && r.endDate < t ? ' ' + badge('overdue', 'Overdue') : '';
    let actions = '';
    if (admin && r.status === 'pending') {
      actions = `<button data-action="approve" data-id="${esc(r.id)}" class="${BTN.green}">Approve</button>
                 <button data-action="open-reject" data-id="${esc(r.id)}" class="${BTN.red}">Reject</button>`;
    } else if (admin && r.status === 'approved') {
      actions = `<button data-action="open-return" data-id="${esc(r.id)}" class="${BTN.blue}">Mark returned</button>`;
    } else if (!admin && r.status === 'pending') {
      actions = `<button data-action="cancel" data-id="${esc(r.id)}" class="${BTN.red}">Cancel</button>`;
    }
    return `<tr class="border-t border-slate-100 align-top">
      <td class="px-4 py-3">${v}</td>
      ${admin ? `<td class="px-4 py-3">${esc(r.customer ? r.customer.name : '')}<div class="text-xs text-slate-500">${esc(r.customer ? r.customer.email : '')}</div></td>` : ''}
      <td class="px-4 py-3 whitespace-nowrap">${esc(r.startDate)} <span class="text-slate-400">to</span> ${esc(r.endDate)}<div class="text-xs text-slate-500">${r.days} day(s)</div></td>
      <td class="px-4 py-3 whitespace-nowrap">${money(r.totalCost)}</td>
      <td class="px-4 py-3">${badge(r.status)}${overdue}${rentalNote(r)}</td>
      <td class="px-4 py-3"><div class="flex gap-2 flex-wrap">${actions}</div></td>
    </tr>`;
  }).join('');
  return `<div class="bg-white rounded-xl border border-slate-200 overflow-x-auto shadow-sm">
    <table class="w-full text-sm text-left">
      <thead class="bg-slate-50 text-xs uppercase text-slate-500"><tr>
        <th class="px-4 py-3 font-medium">Vehicle</th>${admin ? '<th class="px-4 py-3 font-medium">Customer</th>' : ''}
        <th class="px-4 py-3 font-medium">Dates</th><th class="px-4 py-3 font-medium">Total</th>
        <th class="px-4 py-3 font-medium">Status</th><th class="px-4 py-3 font-medium"></th>
      </tr></thead><tbody>${rows}</tbody></table></div>${pager(key, list.length)}`;
}

const mineView = () => `<h2 class="text-xl font-semibold mb-4">My rentals</h2>${rentalsTable(S.data.rentals || [], false, 'mine')}`;

function dashboardView() {
  const s = S.data.stats || {};
  const card = (label, value, tone = 'text-slate-900') =>
    `<div class="bg-white rounded-xl border border-slate-200 p-4 shadow-sm"><p class="text-xs text-slate-500">${label}</p><p class="text-2xl font-semibold mt-1 ${tone}">${value}</p></div>`;
  return `
  <h2 class="text-xl font-semibold mb-4">Dashboard</h2>
  <div class="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
    ${card('Total vehicles', s.totalVehicles)}
    ${card('Available now', s.availableNow, 'text-emerald-700')}
    ${card('Rented now', s.rentedNow, 'text-indigo-700')}
    ${card('In maintenance', s.maintenance)}
    ${card('Pending requests', s.pendingRequests, 'text-amber-700')}
    ${card('Overdue returns', s.overdue, s.overdue ? 'text-rose-700' : 'text-slate-900')}
    ${card('Customers', s.customers)}
    ${card('Revenue (returned)', money(s.revenue))}
  </div>
  <h3 class="font-semibold mb-3">Requests waiting for you</h3>
  ${rentalsTable(S.data.pending || [], true, 'pending')}`;
}

function vehiclesView() {
  const list = S.data.vehicles || [];
  const rows = list.map((v) => `
    <tr class="border-t border-slate-100">
      <td class="px-4 py-3 font-medium">${esc(v.make)} ${esc(v.model)}</td>
      <td class="px-4 py-3">${esc(v.plate)}</td>
      <td class="px-4 py-3">${esc(v.type)}</td>
      <td class="px-4 py-3">${esc(v.year)}</td>
      <td class="px-4 py-3 whitespace-nowrap">${money(v.dailyRate)}</td>
      <td class="px-4 py-3">${vehicleStatusBadge(v)}</td>
      <td class="px-4 py-3"><div class="flex gap-2">
        <button data-action="edit-vehicle" data-id="${esc(v.id)}" class="${BTN.ghost}">Edit</button>
        <button data-action="delete-vehicle" data-id="${esc(v.id)}" class="${BTN.red}">Delete</button>
      </div></td>
    </tr>`).join('');
  return `
  <div class="flex items-center justify-between mb-4">
    <h2 class="text-xl font-semibold">Vehicles</h2>
    <button data-action="add-vehicle" class="${BTN.primary}">Add vehicle</button>
  </div>
  ${list.length ? `<div class="bg-white rounded-xl border border-slate-200 overflow-x-auto shadow-sm"><table class="w-full text-sm text-left">
    <thead class="bg-slate-50 text-xs uppercase text-slate-500"><tr>
      <th class="px-4 py-3 font-medium">Vehicle</th><th class="px-4 py-3 font-medium">Plate</th><th class="px-4 py-3 font-medium">Type</th>
      <th class="px-4 py-3 font-medium">Year</th><th class="px-4 py-3 font-medium">Daily rate</th><th class="px-4 py-3 font-medium">Status</th><th class="px-4 py-3"></th>
    </tr></thead><tbody>${rows}</tbody></table></div>` : empty('No vehicles yet. Add your first one.')}`;
}

function rentalsAdminView() {
  const opt = (v, l) => `<option value="${v}" ${S.rentalFilter === v ? 'selected' : ''}>${l}</option>`;
  return `
  <div class="flex items-center justify-between mb-4 gap-3 flex-wrap">
    <h2 class="text-xl font-semibold">Rentals <span class="text-sm font-normal text-slate-400">${(S.data.rentals || []).length} found</span></h2>
    <select data-filter="rental" class="${INPUT} !w-auto">
      ${opt('', 'All statuses')}${opt('pending', 'Pending')}${opt('approved', 'Approved')}${opt('returned', 'Returned')}${opt('rejected', 'Rejected')}${opt('cancelled', 'Cancelled')}
    </select>
  </div>
  ${rentalsTable(S.data.rentals || [], true)}`;
}

function returnsView() {
  const list = S.data.returns || [];
  if (!list.length) return `<h2 class="text-xl font-semibold mb-4">Return records</h2>${empty('No returns recorded yet.')}`;
  const rows = list.slice(0, shownCount('returns')).map((x) => {
    const r = x.rental || {};
    return `<tr class="border-t border-slate-100 align-top">
      <td class="px-4 py-3">${r.vehicle ? esc(r.vehicle.make) + ' ' + esc(r.vehicle.model) : '-'}<div class="text-xs text-slate-500">${r.vehicle ? esc(r.vehicle.plate) : ''}</div></td>
      <td class="px-4 py-3">${r.customer ? esc(r.customer.name) : '-'}</td>
      <td class="px-4 py-3 whitespace-nowrap">${esc(r.endDate || '')}</td>
      <td class="px-4 py-3 whitespace-nowrap">${esc(x.returnedAt)}</td>
      <td class="px-4 py-3">${x.lateDays ? badge('rejected', x.lateDays + ' day(s)') : badge('approved', 'On time')}</td>
      <td class="px-4 py-3 whitespace-nowrap">${money(x.lateFee)}</td>
      <td class="px-4 py-3">${esc(x.conditionNotes) || '<span class="text-slate-400">No notes</span>'}</td>
    </tr>`;
  }).join('');
  return `<h2 class="text-xl font-semibold mb-4">Return records</h2>
  <div class="bg-white rounded-xl border border-slate-200 overflow-x-auto shadow-sm"><table class="w-full text-sm text-left">
    <thead class="bg-slate-50 text-xs uppercase text-slate-500"><tr>
      <th class="px-4 py-3 font-medium">Vehicle</th><th class="px-4 py-3 font-medium">Customer</th><th class="px-4 py-3 font-medium">Due</th>
      <th class="px-4 py-3 font-medium">Returned</th><th class="px-4 py-3 font-medium">Late by</th><th class="px-4 py-3 font-medium">Late fee</th><th class="px-4 py-3 font-medium">Condition notes</th>
    </tr></thead><tbody>${rows}</tbody></table></div>${pager('returns', list.length)}`;
}

const VIEWS = { browse: browseView, mine: mineView, dashboard: dashboardView, vehicles: vehiclesView, rentals: rentalsAdminView, returns: returnsView };

function render() {
  $app.innerHTML = S.user ? shell(VIEWS[S.tab]()) : authView();
}

/* ---------- modals ---------- */
function openModal(title, body) {
  $modal.innerHTML = `
  <div data-action="close-modal-bg" class="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
    <div class="bg-white rounded-xl shadow-xl w-full max-w-md max-h-[90vh] overflow-y-auto">
      <div class="flex items-center justify-between px-5 py-4 border-b border-slate-100">
        <h3 class="font-semibold">${esc(title)}</h3>
        <button data-action="close-modal" aria-label="Close" class="text-slate-400 hover:text-slate-700 text-xl leading-none">&times;</button>
      </div>
      <div class="p-5">${body}</div>
    </div>
  </div>`;
}
const closeModal = () => { $modal.innerHTML = ''; };

function vehicleForm(v) {
  v = v || {};
  return `<form data-form="vehicle" data-id="${esc(v.id || '')}" class="space-y-3">
    <div class="grid grid-cols-2 gap-3">
      <div><label class="${LABEL}">Make</label><input name="make" required value="${esc(v.make)}" class="${INPUT}" placeholder="Toyota"></div>
      <div><label class="${LABEL}">Model</label><input name="model" required value="${esc(v.model)}" class="${INPUT}" placeholder="Corolla"></div>
      <div><label class="${LABEL}">Year</label><input name="year" type="number" required min="1980" value="${esc(v.year || new Date().getFullYear())}" class="${INPUT}"></div>
      <div><label class="${LABEL}">Type</label><select name="type" class="${INPUT}">${typeOptions(v.type)}</select></div>
      <div><label class="${LABEL}">Number plate</label><input name="plate" required value="${esc(v.plate)}" class="${INPUT}" placeholder="LEA-1234"></div>
      <div><label class="${LABEL}">Daily rate (PKR)</label><input name="dailyRate" type="number" required min="1" value="${esc(v.dailyRate)}" class="${INPUT}" placeholder="9000"></div>
    </div>
    <div><label class="${LABEL}">Status</label>
      <select name="status" class="${INPUT}">
        <option value="available" ${v.status !== 'maintenance' ? 'selected' : ''}>Available</option>
        <option value="maintenance" ${v.status === 'maintenance' ? 'selected' : ''}>Under maintenance</option>
      </select></div>
    <button type="submit" class="${BTN.primary} w-full">${v.id ? 'Save changes' : 'Add vehicle'}</button>
  </form>`;
}

function updateEstimate() {
  const s = document.getElementById('req-start'), e = document.getElementById('req-end'), out = document.getElementById('estimate');
  if (!s || !e || !out) return;
  if (s.value) e.min = s.value;
  if (s.value && e.value && e.value >= s.value) {
    const d = daysBetween(s.value, e.value);
    out.innerHTML = `${d} day(s) &times; ${money(S.reqVehicle.dailyRate)} = <b>${money(d * S.reqVehicle.dailyRate)}</b>`;
  } else {
    out.textContent = 'Pick your dates to see the price.';
  }
}

/* ---------- actions (buttons) ---------- */
const findIn = (key, id) => (S.data[key] || []).find((x) => x.id === id);
const actions = {
  'auth-mode': () => { S.authMode = S.authMode === 'login' ? 'register' : 'login'; render(); },
  tab: (el) => go(el.dataset.tab),
  logout: async () => {
    await api('/logout', 'POST').catch(() => {});
    S.user = null; S.data = {}; S.authMode = 'login';
    render();
  },
  'clear-filters': () => { S.filters = { q: '', type: '', from: '', to: '' }; go('browse'); },
  'close-modal': closeModal,
  'close-modal-bg': (el, ev) => { if (ev.target === el) closeModal(); },

  'open-request': async (el) => {
    const v = findIn('vehicles', el.dataset.id);
    S.reqVehicle = v;
    let booked = [];
    try { booked = await api(`/vehicles/${v.id}/bookings`); } catch (e) { return handleErr(e); }
    const bookedHtml = booked.length
      ? `<div class="rounded-lg bg-amber-50 border border-amber-200 p-3 text-xs text-amber-900 mb-4"><b>Already booked:</b><ul class="mt-1">${booked.map((b) => `<li>${esc(b.startDate)} to ${esc(b.endDate)}</li>`).join('')}</ul></div>`
      : '<p class="text-xs text-slate-500 mb-4">No bookings yet. All dates are open.</p>';
    openModal(`Request ${v.make} ${v.model}`, `
      <p class="text-sm text-slate-600 mb-3">${esc(v.year)} &middot; ${esc(v.type)} &middot; ${money(v.dailyRate)} per day</p>
      ${bookedHtml}
      <form data-form="request" class="space-y-3">
        <div class="grid grid-cols-2 gap-3">
          <div><label class="${LABEL}">Start date</label><input id="req-start" name="startDate" type="date" required min="${todayStr()}" value="${esc(S.filters.from)}" class="${INPUT}"></div>
          <div><label class="${LABEL}">End date</label><input id="req-end" name="endDate" type="date" required min="${todayStr()}" value="${esc(S.filters.to)}" class="${INPUT}"></div>
        </div>
        <p id="estimate" class="text-sm text-slate-700 bg-slate-50 rounded-lg px-3 py-2"></p>
        <p class="text-xs text-slate-500">Start and end days both count. An admin approves your request before it is confirmed.</p>
        <button type="submit" class="${BTN.primary} w-full">Send request</button>
      </form>`);
    updateEstimate();
  },
  cancel: async (el) => {
    if (!confirm('Cancel this request?')) return;
    try { await api(`/rentals/${el.dataset.id}/cancel`, 'POST'); toast('Request cancelled'); go(S.tab); } catch (e) { handleErr(e); }
  },
  approve: async (el) => {
    try { await api(`/rentals/${el.dataset.id}/approve`, 'POST'); toast('Request approved'); go(S.tab); } catch (e) { handleErr(e); }
  },
  'open-reject': (el) => {
    openModal('Reject request', `<form data-form="reject" data-id="${esc(el.dataset.id)}" class="space-y-3">
      <div><label class="${LABEL}">Reason (optional)</label><input name="reason" class="${INPUT}" placeholder="Vehicle needed for service"></div>
      <button type="submit" class="${BTN.red} w-full">Reject request</button></form>`);
  },
  'open-return': (el) => {
    const r = findIn('rentals', el.dataset.id);
    openModal('Mark as returned', `<form data-form="return" data-id="${esc(r.id)}" class="space-y-3">
      <p class="text-sm text-slate-600">${esc(r.vehicle ? r.vehicle.make + ' ' + r.vehicle.model : '')}, due back on <b>${esc(r.endDate)}</b>. Each late day costs 1.5x the daily rate.</p>
      <div><label class="${LABEL}">Date returned</label><input name="returnedAt" type="date" required value="${todayStr()}" min="${esc(r.startDate)}" class="${INPUT}"></div>
      <div><label class="${LABEL}">Condition notes</label><textarea name="conditionNotes" rows="3" class="${INPUT}" placeholder="Any damage, fuel level, mileage..."></textarea></div>
      <button type="submit" class="${BTN.primary} w-full">Save return</button></form>`);
  },
  more: (el) => { S.shown[el.dataset.key] = shownCount(el.dataset.key) + PAGE; render(); },
  'add-vehicle': () => openModal('Add vehicle', vehicleForm()),
  'edit-vehicle': (el) => openModal('Edit vehicle', vehicleForm(findIn('vehicles', el.dataset.id))),
  'delete-vehicle': async (el) => {
    const v = findIn('vehicles', el.dataset.id);
    if (!confirm(`Delete ${v.make} ${v.model} (${v.plate})? This can't be undone.`)) return;
    try { await api(`/vehicles/${v.id}`, 'DELETE'); toast('Vehicle deleted'); go('vehicles'); } catch (e) { handleErr(e); }
  },
};

/* ---------- forms ---------- */
const forms = {
  login: async (d) => { S.user = await api('/login', 'POST', d); await go(defaultTab()); },
  register: async (d) => { S.user = await api('/register', 'POST', d); toast('Welcome aboard'); await go(defaultTab()); },
  filters: async (d) => {
    if (!!d.from !== !!d.to) throw new Error('Pick both a start and an end date, or neither.');
    if (d.from && d.to && d.to < d.from) throw new Error('The end date is before the start date.');
    S.filters = { q: d.q.trim(), type: d.type, from: d.from, to: d.to };
    await go('browse');
  },
  request: async (d) => {
    await api('/rentals', 'POST', { vehicleId: S.reqVehicle.id, startDate: d.startDate, endDate: d.endDate });
    closeModal(); toast('Request sent. Waiting for admin approval.');
    await go('mine');
  },
  vehicle: async (d, f) => {
    const id = f.dataset.id;
    await api(id ? `/vehicles/${id}` : '/vehicles', id ? 'PUT' : 'POST', d);
    closeModal(); toast(id ? 'Vehicle updated' : 'Vehicle added');
    await go('vehicles');
  },
  reject: async (d, f) => { await api(`/rentals/${f.dataset.id}/reject`, 'POST', d); closeModal(); toast('Request rejected'); await go(S.tab); },
  return: async (d, f) => {
    const r = await api(`/rentals/${f.dataset.id}/return`, 'POST', d);
    closeModal();
    toast(r.return.lateFee ? `Returned. Late fee: ${money(r.return.lateFee)}` : 'Returned on time');
    await go(S.tab);
  },
};

/* ---------- event wiring ---------- */
document.addEventListener('click', (ev) => {
  const el = ev.target.closest('[data-action]');
  if (el && actions[el.dataset.action]) actions[el.dataset.action](el, ev);
});
document.addEventListener('submit', async (ev) => {
  const f = ev.target.closest('[data-form]');
  if (!f) return;
  ev.preventDefault();
  const btn = f.querySelector('button[type=submit]');
  if (btn) { btn.disabled = true; btn.classList.add('opacity-60'); }
  try { await forms[f.dataset.form](Object.fromEntries(new FormData(f)), f); } catch (e) { handleErr(e); }
  if (btn && btn.isConnected) { btn.disabled = false; btn.classList.remove('opacity-60'); }
});
document.addEventListener('input', (ev) => { if (ev.target.closest('[data-form=request]')) updateEstimate(); });
document.addEventListener('change', (ev) => {
  if (ev.target.dataset.filter === 'rental') { S.rentalFilter = ev.target.value; S.shown = {}; go('rentals'); }
});
document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') closeModal(); });

/* ---------- start ---------- */
(async function init() {
  try { S.user = await api('/me'); } catch (e) { S.user = null; }
  if (S.user) await go(defaultTab()); else render();
})();
