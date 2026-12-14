const statuses = ['Pending', 'Dispatched', 'Resolved'];
const priorities = ['Unreviewed', 'Low', 'Moderate', 'High'];
const statusColors = { Pending: '#ef4444', Dispatched: '#f59e0b', Resolved: '#22c55e' };
const priorityColors = ['#64748b', '#22c55e', '#f59e0b', '#ef4444'];
const indiaDate = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit',
});
const indiaTime = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short',
});

let station;
let reports = [];
let filteredReports = [];
let selectedId = null;
let dashboardMap;
const stackedDashboard = matchMedia('(max-width: 960px)');
let detailMap;
let reportLayer;
let activeTab = 'overview';
let charts = [];
let reportLoad = 0;
let revision = null;
let eventStream;
let statsLoad = 0;
let folders = new Map();
let currentReport;
let pollTimer;
let signedOut = false;

function parseUtc(value) {
  const text = String(value ?? '');
  return new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(text) ? text : `${text}Z`);
}

function showDate(value) {
  const date = parseUtc(value);
  return Number.isNaN(date.getTime()) ? 'Unknown date' : indiaTime.format(date);
}

function dayKey(date) {
  const parts = Object.fromEntries(indiaDate.formatToParts(date).map(({ type, value }) => [type, value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

function handleError(error, fallback) {
  if (error.status === 401) {
    signedOut = true;
    eventStream?.close();
    clearTimeout(pollTimer);
    location.replace('/login');
    return;
  }
  showToast(error.message || fallback, 'error');
}

function hasLocation(report) {
  return Number.isFinite(report.citizen_lat) && Number.isFinite(report.citizen_lng) &&
    Math.abs(report.citizen_lat) <= 90 && Math.abs(report.citizen_lng) <= 180;
}

function locationText(report) {
  return report.address_hint || (hasLocation(report)
    ? `${report.citizen_lat.toFixed(5)}, ${report.citizen_lng.toFixed(5)}` : 'Location unavailable');
}

function statusBadge(status) {
  return `<span class="badge badge-${statuses.includes(status) ? status.toLowerCase() : 'pending'}">${escapeHTML(status)}</span>`;
}

function priorityText(priority) {
  const level = priorities.includes(priority) ? priority : 'Unreviewed';
  return `<span class="priority-${level.toLowerCase()}">${level}</span>`;
}

async function loadReports() {
  const resultId = ++reportLoad;
  try {
    const result = await api('/api/reports');
    if (resultId !== reportLoad) return true;
    reports = result;
    folders = groupReports(reports);
    filterReports();
    syncSelection();
    return true;
  } catch (error) {
    if (resultId === reportLoad) handleError(error, 'Could not load reports.');
  }
}

async function loadStats() {
  const id = ++statsLoad;
  try {
    const data = await api('/api/reports/stats');
    if (id !== statsLoad) return;
    byId('stat-incidents').textContent = plural(data.incidents, 'incident');
    for (const key of ['total', 'pending', 'dispatched', 'resolved', 'unreviewed', 'low', 'moderate', 'high']) {
      byId(`stat-${key}`).textContent = data[key];
    }
    for (const key of ['unreviewed', 'low', 'moderate', 'high']) {
      byId(`bar-${key}`).style.width = `${data[key] / Math.max(1, data.total) * 100}%`;
    }
  } catch (error) {
    handleError(error, 'Could not load totals.');
  }
}

function plural(count, word) {
  return count + ' ' + word + (count === 1 ? '' : 's');
}

function groupReports(items) {
  const result = new Map();
  for (const report of items) {
    if (!result.has(report.incident_id)) result.set(report.incident_id, []);
    result.get(report.incident_id).push(report);
  }
  return result;
}

function filterReports() {
  const query = byId('search-input').value.trim().toLowerCase();
  const status = byId('filter-status').value;
  const priority = byId('filter-priority').value;
  const day = byId('filter-date').value;
  filteredReports = reports.filter(report => {
    if (status !== 'All' && status !== report.status) return false;
    if (priority !== 'All' && priority !== report.priority) return false;
    const submitted = parseUtc(report.submitted_at);
    if (day && (Number.isNaN(submitted.getTime()) || dayKey(submitted) !== day)) return false;
    return [locationText(report), report.citizen_name, report.priority, report.id].some(
      value => String(value || '').toLowerCase().includes(query));
  });
  const view = [...groupReports(filteredReports).values()].map(group => group[0]);
  byId('folder-hint').textContent = plural(view.length, 'incident') + ' · ' + plural(filteredReports.length, 'matching report');
  updateMapMarkers();
  if (activeTab === 'analytics') renderCharts();
  byId('report-list').innerHTML = view.length ? view.map(report => `
    <button type="button" class="report-item ${folders.get(report.incident_id).some(r => r.id === selectedId) ? 'active' : ''}" data-report="${escapeHTML(report.id)}">
      <span class="report-thumb">${folders.get(report.incident_id).length > 1 ? '<i data-icon="folder"></i>' : report.image_url
        ? `<img loading="lazy" src="${escapeHTML(report.image_url)}" alt=""/>`
        : '<i data-icon="pin"></i>'}</span>
      <span class="report-meta">
        <span class="report-time">${report.practice ? 'Practice · ' : ''}${showDate(report.submitted_at)}</span>
        <span class="report-addr">${escapeHTML(locationText(report))}</span>
        ${folders.get(report.incident_id).length > 1 ? '<span class="group-count">' + folders.get(report.incident_id).length + ' reports in folder</span>' : ''}
        <span class="report-chips">${statusBadge(report.status)} ${priorityText(report.priority)}</span>
      </span>
    </button>`).join('') : '<div class="empty-state">No reports to show.</div>';
  fillIcons(byId('report-list'));
}

function refreshDashboard() {
  return Promise.all([loadReports(), loadStats()]);
}

function clearFilters() {
  byId('filter-status').value = 'All';
  byId('filter-priority').value = 'All';
  byId('filter-date').value = '';
  byId('search-input').value = '';
  filterReports();
}

function selectOptions(values, chosen) {
  return values.map(value => `<option ${value === chosen ? 'selected' : ''}>${value}</option>`).join('');
}

function renderFolder(report) {
  const group = folders.get(report.incident_id);
  const box = byId('incident-folder');
  box.hidden = group.length < 2;
  if (box.hidden) return;
  box.innerHTML = `
    <h3><i data-icon="folder"></i> ${group.length} reports in this incident</h3>
    <p>Grouped by time and location. Select a report to see its evidence and contact details.</p>
    <div class="witnesses">${group.map((item, i) => `
      <button class="witness" data-id="${escapeHTML(item.id)}" aria-pressed="${item.id === report.id}">
        <strong>${group.length - i}. ${escapeHTML(item.citizen_name || 'Anonymous')}</strong>
        <span>${showDate(item.submitted_at)} · ${item.image_url ? 'Photo' : item.video_url ? 'Video' : 'Location'}</span>
        ${statusBadge(item.status)}
      </button>`).join('')}</div>
    <button class="btn btn-sm btn-secondary" id="separate-report">Move this report to a new incident</button>`;
  fillIcons(box);
  box.onclick = async event => {
    const selected = event.target.closest('.witness');
    if (selected && selected.dataset.id !== selectedId) openReport(selected.dataset.id);
    if (!event.target.closest('#separate-report')) return;
    if (!confirm('Separate this report? The original folder will keep its station assessment.')) return;
    try {
      await api('/api/reports/' + encodeURIComponent(report.id) + '/separate', { method: 'POST' });
      await refreshDashboard();
      showToast('Report separated.', 'success');
    } catch (error) { handleError(error, 'Could not separate this report.'); }
  };
}

function analysisPanel(result) {
  if (!result) return '<p class="analysis">No model review available. Check the attachment manually.</p>';
  const label = result.flagged ? 'Possible visible flames' : 'No clear flame signal';
  return `<div class="analysis">
    <h3>${label} <small>Experimental</small></h3>
    ${result.flagged ? `<p>Estimated flame area in frame · <strong>${escapeHTML(result.size)}</strong></p>` : ''}
    ${result.samples > 1 ? `<p>Apparent change across ${Number(result.samples)} sampled frames · ${escapeHTML(result.trend || 'Unclear')}${result.partial ? ' (partial clip)' : ''}</p>` : ''}
    ${result.frame_outlook ? `<p>Next frame sample · ${escapeHTML(result.frame_outlook)} if this trend continues. Camera motion can produce this effect.</p>` : ''}
    <p>Check the original media. The model can miss fire or mistake bright light for flames. Frame area cannot establish real size, future spread or staffing.</p>
  </div>`;
}

const reviewFields = ['assessed_size', 'growth', 'crew_required', 'crew_assigned'];

const resourceFields = ['water', 'flow_lpm', 'duration_min', 'tank_l', 'minimum_trucks',
  'points', 'units_per_point', 'extinguisher_type'];

function assessmentPanel(report) {
  const choices = (name, values) => `<select class="select" name="${name}">
    <option value="">Unknown</option>${selectOptions(values, report[name])}</select>`;
  const count = (name, label, min = 0, max = 9999) =>
    `<label>${label}<input name="${name}" class="input" type="number" inputmode="numeric"
      min="${min}" max="${max}" placeholder="Unknown"></label>`;
  return `<form id="assessment" class="assessment">
    <h3>Station assessment</h3>
    <p>Shared with every report in this incident. Leave unconfirmed details blank.</p>
    <div class="detail-fields">
      <label>Fire size${choices('assessed_size', ['Small','Medium','Large'])}</label>
      <label>Expected spread${choices('growth', ['Increasing','Stable','Decreasing'])}</label>
      ${count('crew_required', 'Firefighters required')}
      ${count('crew_assigned', 'Firefighters assigned')}
    </div>
    <output id="crew-gap" aria-live="polite"></output>
    <h3>Equipment &amp; water plan</h3>
    <p>Use the incident commander’s assessment. A photo cannot establish the resources needed. Saving a plan does not dispatch crews.</p>
    <div class="detail-fields">
      <label>Water use<select class="select" name="water">
        <option value="">Awaiting assessment</option>
        <option value="Confirmed">Approved by command</option>
        <option value="Excluded">Do not use water</option>
      </select></label>
      ${count('minimum_trucks', 'Minimum fire trucks')}
    </div>
    <fieldset id="water-plan" hidden disabled>
      <legend>Water supply</legend>
      <div class="detail-fields">
        ${count('flow_lpm', 'Total flow (L/min)', 1, 1000000)}
        ${count('duration_min', 'Duration (minutes)', 1, 10080)}
        ${count('tank_l', 'Usable litres per truck', 1, 1000000)}
      </div>
      <p>Assumes one load per truck, equal tank capacities and no refill. The larger of the load count and the station minimum sets the truck count.</p>
    </fieldset>
    <div class="detail-fields">
      ${count('points', 'Positions needing extinguishers')}
      ${count('units_per_point', 'Extinguishers per position', 1)}
      <label class="agent-field">Portable extinguisher type and rating
        <input name="extinguisher_type" class="input" maxlength="80" placeholder="As specified by command"></label>
    </div>
    <div class="resource-summary" aria-live="polite" aria-atomic="true" id="plan-summary"></div>
    <button class="btn btn-dark" type="submit">Save assessment</button>
  </form>`;
}

function readFields(form, names) {
  return Object.fromEntries(names.map(name => {
    const input = form.elements[name];
    const value = input.disabled || input.matches(':disabled') || input.value === '' ? null :
      input.type === 'number' ? input.valueAsNumber : input.value;
    return [name, value];
  }));
}

function showPlan(form, values, result) {
  const format = number => number == null ? 'Pending' : number.toLocaleString('en-IN');
  const approved = values.water === 'Confirmed';
  const water = values.water === 'Excluded' ? 'Excluded' :
    result.total_l == null ? 'Pending' : format(result.total_l) + ' L';
  const metric = (label, value) => `<div><span>${label}</span><strong>${value}</strong></div>`;
  const detail = approved && result.total_l != null
    ? `${format(result.base_l)} L base + ${format(result.reserve_l)} L reserve (10%, rounded up).`
    : approved ? 'Enter the approved flow and duration to calculate water.' :
      values.water === 'Excluded' ? 'Water excluded by the station.' : 'Water use awaits confirmation.';
  form.querySelector('#plan-summary').innerHTML = `
    ${metric('Extinguishers', format(result.extinguishers))}
    ${metric('Fire trucks', format(result.trucks))}
    ${metric('Water with reserve', water)}
    <p>${detail} ${approved && result.tank_loads == null ? 'Truck count needs a complete water plan.' : ''}</p>
    ${result.extinguishers && !values.extinguisher_type?.trim() ? '<p>Confirm extinguisher type and rating with command.</p>' : ''}
    ${form.dataset.edited ? '<p>Unsaved changes</p>' : ''}`;
}

function updateAssessment(form, savedTotals) {
  const fields = form.elements;
  const required = fields.crew_required.valueAsNumber;
  const assigned = fields.crew_assigned.valueAsNumber;
  form.querySelector('#crew-gap').textContent = Number.isInteger(required) && Number.isInteger(assigned) &&
    fields.crew_required.validity.valid && fields.crew_assigned.validity.valid
    ? 'Staffing gap based on your entries · ' + Math.max(0, required - assigned) : '';
  const water = form.querySelector('#water-plan');
  water.hidden = water.disabled = fields.water.value !== 'Confirmed';
  fields.units_per_point.disabled = fields.extinguisher_type.disabled = fields.points.valueAsNumber === 0;
  clearTimeout(form.planTimer);
  const revision = form.planRevision = (form.planRevision || 0) + 1;
  const values = readFields(form, resourceFields);
  const box = form.querySelector('#plan-summary');
  if (savedTotals) return showPlan(form, values, savedTotals);
  if (!form.checkValidity()) {
    box.textContent = 'Check the number ranges and use whole numbers.';
    return;
  }
  box.textContent = 'Calculating…';
  form.planTimer = setTimeout(async () => {
    if (!form.isConnected) return;
    try {
      const result = await api('/api/resources/preview', { method: 'POST', json: values });
      if (revision === form.planRevision) showPlan(form, values, result);
    } catch (error) {
      if (revision !== form.planRevision) return;
      box.textContent = 'Preview unavailable. Check your connection and retry.';
      if (error.status === 401) handleError(error);
    }
  }, 220);
}

function loadAssessment(report) {
  const form = byId('assessment');
  if (form.dataset.edited) return;
  for (const name of reviewFields) form.elements[name].value = report[name] ?? '';
  for (const name of resourceFields) form.elements[name].value = report.resource_plan[name] ?? '';
  updateAssessment(form, report.resource_totals);
}

function bindAssessment(report) {
  const form = byId('assessment');
  loadAssessment(report);
  form.oninput = () => {
    form.dataset.edited = 'yes';
    updateAssessment(form);
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (form.inert) return;
    const values = readFields(form, reviewFields);
    values.incident_id = report.incident_id;
    values.resource_plan = readFields(form, resourceFields);
    form.inert = true;
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      await api('/api/reports/' + encodeURIComponent(report.id) + '/assessment', { method: 'PATCH', json: values });
      delete form.dataset.edited;
      await refreshDashboard();
      showToast('Station assessment saved.', 'success');
    } catch (error) { handleError(error, 'Could not save this assessment.'); }
    finally { button.disabled = form.inert = false; }
  };
}
function syncSelection() {
  if (!selectedId || !currentReport) return;
  const latest = reports.find(item => item.id === selectedId);
  if (!latest) {
    selectedId = currentReport = null;
    detailMap?.remove();
    detailMap = null;
    byId('report-detail').replaceChildren();
    byId('report-detail').classList.add('hidden');
    byId('report-detail-placeholder').classList.remove('hidden');
    return;
  }
  // Preserve unsaved notes and video playback when another witness reports.
  const notes = byId('notes-area');
  if (notes.value === (currentReport.notes || '')) notes.value = latest.notes || '';
  if (currentReport.status !== latest.status) loadHistory(selectedId);
  for (const key of ['status', 'priority']) {
    const input = byId('detail-' + key);
    if (!input.disabled) input.value = latest[key];
  }
  byId('detail-status-badge-wrap').innerHTML = statusBadge(latest.status);
  if (latest.incident_id !== currentReport.incident_id) delete byId('assessment').dataset.edited;
  Object.assign(currentReport, latest);
  renderFolder(latest);
  loadAssessment(latest);
}

async function compareRoutes(report) {
  const button = byId('compare-routes');
  const output = byId('route-output');
  button.disabled = true;
  output.hidden = false;
  output.textContent = 'Comparing distances…';
  try {
    const result = await api('/api/reports/' + encodeURIComponent(report.id) + '/directions', { method: 'POST' });
    output.innerHTML = `<h3>Google Maps · ${(result.meters / 1000).toFixed(2)} km · ${Math.ceil(result.seconds / 60)} min</h3>
      <p>${result.alternatives > 1 ? 'Shortest of the returned routes.' : 'One route returned.'} Google Maps may recalculate when you open navigation. Verify vehicle access.</p>
      <ol>${result.steps.map(step => '<li>' + escapeHTML(step) + '</li>').join('')}</ol>`;
  } catch (error) {
    output.textContent = error.message;
    if (error.status === 401) handleError(error);
  } finally { button.disabled = false; }
}

function openReport(id) {
  const report = reports.find(item => item.id === id);
  if (!report) return;
  currentReport = report;
  selectedId = id;
  detailMap?.remove();
  detailMap = null;
  filterReports();
  switchDashTab('report');
  const detail = byId('report-detail');
  detail.classList.remove('hidden');
  byId('report-detail-placeholder').classList.add('hidden');
  const coords = hasLocation(report) ? `${report.citizen_lat.toFixed(5)}, ${report.citizen_lng.toFixed(5)}` : '';
  const directions = 'https://www.google.com/maps/dir/?' + new URLSearchParams({
    api: '1', origin: [station.lat, station.lng].join(','),
    destination: [report.citizen_lat, report.citizen_lng].join(','), travelmode: 'driving', dir_action: 'navigate',
  });
  const tel = String(report.citizen_phone || '').replace(/[^+0-9]/g, '');
  detail.innerHTML = `
    <div id="incident-folder" hidden></div>
    <div class="detail-header">
      <div>
        <h2 class="detail-title">${escapeHTML(locationText(report))}</h2>
        <p class="detail-subtitle">${report.practice ? 'Practice · ' : ''}${showDate(report.submitted_at)} IST</p>
      </div>
      <div id="detail-status-badge-wrap">${statusBadge(report.status)}</div>
    </div>
    ${coords ? `<div class="route-actions">
      <a id="directions" class="btn btn-dark" href="${escapeHTML(directions)}" target="_blank" rel="noopener noreferrer"><i data-icon="pin"></i>Google Maps directions</a>
      ${station.route_comparison ? '<button class="btn btn-secondary" id="compare-routes">Compare driving distances</button>' : ''}
      <span>From ${escapeHTML(station.name)}${station.route_comparison ? '' : ' · Compare routes in Google Maps'}</span>
    </div><div id="route-output" hidden aria-live="polite"></div>` : ''}
    ${report.image_url || report.video_url ? `<div class="detail-attachments">
      ${analysisPanel(report.analysis)}
      ${report.image_url ? `<img src="${escapeHTML(report.image_url)}" alt="Incident photo" class="detail-image"/>
        <div><a class="btn btn-secondary btn-sm" href="${escapeHTML(report.image_url)}" download><i data-icon="download"></i>Download photo</a></div>` : ''}
      ${report.video_url ? `<video src="${escapeHTML(report.video_url)}" class="detail-image" controls preload="metadata" playsinline></video>
        <div><a class="btn btn-secondary btn-sm" href="${escapeHTML(report.video_url)}" download><i data-icon="download"></i>Download video</a></div>` : ''}
    </div>` : ''}
    ${report.citizen_name || report.citizen_phone ? `<div class="reporter-card">
      <div>
        <div class="label" style="margin-bottom:2px">Reporter</div>
        <div class="reporter-name">${escapeHTML(report.citizen_name || 'Anonymous reporter')}</div>
      </div>
      ${tel ? `<a class="reporter-link" href="tel:${tel}"><i data-icon="phone"></i> ${escapeHTML(report.citizen_phone)}</a>` : ''}
    </div>` : ''}
    <div class="detail-fields">
      <label><span class="label">Status</span><select class="select" id="detail-status">${selectOptions(statuses, report.status)}</select></label>
      <label><span class="label">Review priority</span><select class="select" id="detail-priority">${selectOptions(priorities, report.priority)}</select></label>
    </div>
    ${assessmentPanel(report)}
    <div class="form-group">
      <label class="label" for="notes-area">Incident notes</label>
      <textarea class="input textarea" id="notes-area" maxlength="5000" placeholder="Add dispatch notes, crew assigned, or resolution details...">${escapeHTML(report.notes)}</textarea>
      <div class="mt-2">
        <button class="btn btn-dark btn-sm" id="save-notes">Save notes</button>
      </div>
    </div>
    <div class="form-group">
      <h3 class="detail-section-title">Status history</h3>
      <div class="timeline" id="report-history" aria-live="polite">Loading history…</div>
    </div>
    ${coords ? `<div class="form-group">
      <h3 class="detail-section-title">Incident location</h3>
      <div class="coords-row">
        <span class="coords-pill">${coords}</span>
        <button class="btn btn-secondary btn-sm" id="copy-location">Copy coordinates</button>
      </div>
      <div class="map-panel-container" id="detail-map" style="height:240px; margin-top:12px"></div>
      <div class="mt-3">
        <button class="btn btn-secondary btn-sm" id="load-weather">Check local weather</button>
      </div>
      <div id="weather-output" aria-live="polite"></div>
    </div>` : ''}
    <div style="margin-top:24px; padding-top:16px; border-top:1px solid var(--border); display:flex; justify-content:flex-end;">
      <button class="btn btn-danger-ghost btn-sm" id="delete-report">Delete report</button>
    </div>`;
  fillIcons(detail);
  renderFolder(report);
  bindAssessment(report);
  byId('compare-routes')?.addEventListener('click', () => compareRoutes(report));
  byId('detail-status').addEventListener('change', event => updateField(report, 'status', event.target));
  byId('detail-priority').addEventListener('change', event => updateField(report, 'priority', event.target));
  byId('save-notes').addEventListener('click', event => updateField(report, 'notes', byId('notes-area'), event.target));
  byId('delete-report').addEventListener('click', () => confirmDelete(id));
  if (coords) {
    byId('copy-location').addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(coords);
        showToast('Coordinates copied.', 'success');
      } catch {
        showToast('Copy failed. You can select the coordinates above.', 'error');
      }
    });
    byId('load-weather').addEventListener('click', () => fetchWeather(report));
    if (window.L) {
      detailMap = L.map('detail-map').setView([report.citizen_lat, report.citizen_lng], 13);
      addTiles(detailMap);
      L.marker([report.citizen_lat, report.citizen_lng]).addTo(detailMap);
      setTimeout(() => detailMap?.invalidateSize(), 120);
    }
  }
  loadHistory(id);
  byId('dash-content').scrollIntoView({ block: stackedDashboard.matches ? 'start' : 'nearest' });
}

async function loadHistory(id) {
  try {
    const history = await api(`/api/reports/${encodeURIComponent(id)}/history`);
    if (selectedId !== id) return;
    byId('report-history').innerHTML = history.length ? history.map(entry => {
      const cls = statuses.includes(entry.status) ? entry.status.toLowerCase() : 'pending';
      return `
      <div class="timeline-item">
        <span class="timeline-dot ${cls}"></span>
        <div>
          <div class="timeline-label">${escapeHTML(entry.status)}</div>
          <div class="timeline-time">${showDate(entry.changed_at)} IST</div>
          ${entry.note ? `<div class="timeline-note">${escapeHTML(entry.note)}</div>` : ''}
        </div>
      </div>`;
    }).join('') : '<p style="font-size:13px;color:var(--text-muted)">No status history has been recorded.</p>';
  } catch (error) {
    if (selectedId === id) byId('report-history').textContent = 'Could not load status history.';
    if (error.status === 401) handleError(error);
  }
}

async function updateField(report, field, input, button = input) {
  const value = input.value;
  button.disabled = true;
  try {
    const result = await api(`/api/reports/${encodeURIComponent(report.id)}/${field}`, {
      method: 'PATCH', json: { [field]: value },
    });
    report[field] = result[field];
    const listed = reports.find(item => item.id === report.id);
    if (listed) listed[field] = result[field];
    if (field === 'status' && selectedId === report.id) {
      const wrap = byId('detail-status-badge-wrap');
      if (wrap) wrap.innerHTML = statusBadge(result[field]);
      loadHistory(report.id);
    }
    if (field !== 'notes') await Promise.all([loadReports(), loadStats()]);
    showToast('Changes saved.', 'success');
  } catch (error) {
    if (field !== 'notes') input.value = report[field];
    handleError(error, 'Could not save changes.');
  } finally {
    button.disabled = false;
  }
}

async function confirmDelete(id) {
  if (!confirm('Permanently delete this report and its attachments?')) return;
  try {
    await api(`/api/reports/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (selectedId === id) {
      selectedId = null;
      detailMap?.remove();
      detailMap = null;
      byId('report-detail').replaceChildren();
      byId('report-detail').classList.add('hidden');
      byId('report-detail-placeholder').classList.remove('hidden');
    }
    await Promise.all([loadReports(), loadStats()]);
    showToast('Report deleted.', 'success');
  } catch (error) {
    handleError(error, 'Could not delete the report.');
  }
}

async function fetchWeather(report) {
  const output = byId('weather-output');
  output.innerHTML = '<div class="weather-card" style="color:var(--text-muted);font-size:13px;">Loading local weather…</div>';
  try {
    const params = new URLSearchParams({
      latitude: report.citizen_lat.toFixed(2), longitude: report.citizen_lng.toFixed(2),
      current: 'temperature_2m,relative_humidity_2m,wind_speed_10m',
    });
    const response = await fetch(`https://api.open-meteo.com/v1/forecast?${params}`, { signal: AbortSignal.timeout(8000) });
    if (!response.ok) throw new Error('Weather service unavailable');
    const { current } = await response.json();
    const temp = Number(current.temperature_2m);
    const humidity = Number(current.relative_humidity_2m);
    const wind = Number(current.wind_speed_10m);
    if (![temp, humidity, wind].every(Number.isFinite)) throw new Error('Invalid weather data');
    output.innerHTML = `
      <div class="weather-card">
        <div class="weather-title">Local conditions from Open-Meteo</div>
        <div class="weather-grid">
          <div class="weather-item"><div class="weather-key">Temperature</div><div class="weather-val">${escapeHTML(temp)} °C</div></div>
          <div class="weather-item"><div class="weather-key">Humidity</div><div class="weather-val">${escapeHTML(humidity)}%</div></div>
          <div class="weather-item"><div class="weather-key">Wind Speed</div><div class="weather-val">${escapeHTML(wind)} km/h</div></div>
        </div>
      </div>`;
  } catch {
    output.innerHTML = '<div class="weather-card" style="color:var(--text-muted);font-size:13px;">Local weather is currently unavailable.</div>';
  }
}

function initMap() {
  if (!station || !window.L || dashboardMap) return;
  dashboardMap = L.map('dashboard-map').setView([station.lat, station.lng], 10);
  addTiles(dashboardMap);
  L.marker([station.lat, station.lng]).addTo(dashboardMap).bindTooltip('Your station');
  reportLayer = L.layerGroup().addTo(dashboardMap);
  updateMapMarkers();
}

function updateMapMarkers() {
  if (!reportLayer) return;
  reportLayer.clearLayers();
  const points = [[station.lat, station.lng]];
  for (const [_, group] of groupReports(filteredReports.filter(hasLocation))) {
    const report = group[0];
    points.push([report.citizen_lat, report.citizen_lng]);
    const content = document.createElement('div');
    const text = document.createElement('p');
    text.textContent = locationText(report);
    const button = document.createElement('button');
    button.className = 'btn btn-secondary btn-sm';
    button.textContent = group.length === 1 ? 'View report' : 'View ' + group.length + ' reports';
    button.addEventListener('click', () => openReport(report.id));
    content.append(text, button);
    L.circleMarker([report.citizen_lat, report.citizen_lng], {
      radius: 8, color: statusColors[report.status],
    }).addTo(reportLayer).bindPopup(content);
  }
  if (activeTab === 'map') dashboardMap.fitBounds(points, { padding: [25, 25], maxZoom: 13 });
}

function switchDashTab(tab) {
  activeTab = tab;
  for (const value of ['overview', 'report', 'map', 'analytics']) {
    byId(`tab-${value}`).classList.toggle('active', value === tab);
    byId(`dtab-${value}`).classList.toggle('active', value === tab);
    byId(`dtab-${value}`).setAttribute('aria-pressed', String(value === tab));
  }
  if (tab === 'map') {
    initMap();
    dashboardMap?.invalidateSize();
    updateMapMarkers();
  }
  if (tab === 'report') detailMap?.invalidateSize();
  if (tab === 'analytics') renderCharts();
}

function renderCharts() {
  if (!window.Chart) return;
  for (const chart of charts) chart.destroy();
  const days = Array.from({ length: 7 }, (_, index) => dayKey(new Date(Date.now() - (6 - index) * 86400000)));
  const timeline = days.map(day => filteredReports.filter(row => {
    const date = parseUtc(row.submitted_at);
    return !Number.isNaN(date.getTime()) && dayKey(date) === day;
  }).length);
  const colors = getComputedStyle(document.documentElement);
  const gridColor = colors.getPropertyValue('--border');
  const tickColor = colors.getPropertyValue('--text-muted');
  const cartesianScales = {
    x: { ticks: { color: tickColor }, grid: { display: false } },
    y: { beginAtZero: true, ticks: { precision: 0, color: tickColor }, grid: { color: gridColor } },
  };
  charts = [
    new Chart(byId('chart-timeline'), {
      type: 'line',
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { labels: { color: tickColor } } },
        scales: cartesianScales,
      },
      data: {
        labels: days.map(day => day.slice(5)),
        datasets: [{
          label: 'Reports', data: timeline,
          borderColor: '#FF6B35', backgroundColor: 'rgba(255, 107, 53, 0.16)',
          fill: true, tension: 0.35, pointRadius: 4, pointBackgroundColor: '#FF4500',
        }],
      },
    }),
    new Chart(byId('chart-priority'), {
      type: 'doughnut',
      options: {
        responsive: true, maintainAspectRatio: false,
        cutout: '64%',
        plugins: { legend: { position: 'bottom', labels: { color: tickColor, padding: 14 } } },
      },
      data: {
        labels: priorities,
        datasets: [{
          data: priorities.map(value => filteredReports.filter(row => row.priority === value).length),
          backgroundColor: priorityColors, borderWidth: 0,
        }],
      },
    }),
    new Chart(byId('chart-status'), {
      type: 'bar',
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: cartesianScales,
      },
      data: {
        labels: statuses,
        datasets: [{
          label: 'Reports',
          data: statuses.map(value => filteredReports.filter(row => row.status === value).length),
          backgroundColor: Object.values(statusColors),
          borderRadius: 8,
        }],
      },
    }),
  ];
}

async function liveRefresh(version) {
  if (version === revision || signedOut) return;
  const previous = reports[0];
  revision = version;
  const [ok] = await refreshDashboard();
  if (!ok && revision === version && !signedOut) {
    revision = null;
    connectionStatus('Retrying…', true);
    if (eventStream) startFallback();
    return;
  }
  if (ok && reports[0] && (!previous || reports[0].submitted_at > previous.submitted_at)) {
    byId('notif-count').classList.remove('hidden');
    byId('new-alert-text').textContent = 'New report received. ' + locationText(reports[0]);
    byId('new-alert-banner').classList.remove('hidden');
  }
}

function connectionStatus(text, offline = false) {
  byId('poll-status').textContent = text;
  byId('poll-status').classList.toggle('offline', offline);
}

async function pollReports() {
  if (signedOut) return;
  try {
    const data = await api('/api/reports/latest');
    await liveRefresh(data.version);
    connectionStatus('Checking every 3s');
  } catch (error) {
    connectionStatus('Disconnected · retrying', true);
    if (error.status === 401) handleError(error);
  } finally {
    if (!signedOut) pollTimer = setTimeout(pollReports, 3000);
  }
}

function startFallback() {
  eventStream?.close();
  eventStream = null;
  clearTimeout(pollTimer);
  connectionStatus('Reconnecting…', true);
  if (!signedOut) pollTimer = setTimeout(pollReports, 1000);
}

function watchReports() {
  if (!window.EventSource) return pollReports();
  eventStream = new EventSource('/api/reports/events');
  eventStream.onmessage = event => {
    connectionStatus('Live updates');
    liveRefresh(Number(event.data));
  };
  eventStream.addEventListener('expired', () => handleError({ status: 401 }));
  eventStream.onerror = startFallback;
}

function dismissBanner() {
  byId('new-alert-banner').classList.add('hidden');
  byId('notif-count').classList.add('hidden');
}

async function focusLatestReport() {
  dismissBanner();
  await clearFilters();
  if (reports.length) {
    openReport(reports[0].id);
  } else {
    showToast('No reports in the current list.', 'info');
  }
}

async function exportPDF() {
  try {
    const response = await fetch('/api/reports/export-pdf', { signal: AbortSignal.timeout(30000) });
    if (!response.ok) {
      const error = new Error('PDF export failed.');
      error.status = response.status;
      throw error;
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = `FireSense-${dayKey(new Date())}.pdf`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch (error) {
    handleError(error, 'Could not export a PDF.');
  }
}

async function logout() {
  stopWatching();
  try {
    await api('/api/auth/logout', { method: 'POST' });
    location.replace('/login');
  } catch (error) {
    if (error.status !== 401) {
      signedOut = false;
      watchReports();
    }
    handleError(error, 'Could not sign out.');
  }
}

function deleteStation() {
  byId('delete-form').reset();
  byId('delete-error').textContent = '';
  byId('delete-dialog').showModal();
}

async function confirmStationDeletion(event) {
  event.preventDefault();
  const password = byId('delete-password').value;
  try {
    await api('/api/offices/me', { method: 'DELETE', json: { password } });
    location.replace('/register');
  } catch (error) {
    if (error.status === 401) handleError(error);
    else byId('delete-error').textContent = error.message;
  }
}

window.addEventListener('themechange', () => { if (activeTab === 'analytics') renderCharts(); });
function stopWatching() {
  signedOut = true;
  eventStream?.close();
  eventStream = null;
  clearTimeout(pollTimer);
}
window.addEventListener('pagehide', stopWatching);
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
window.addEventListener('DOMContentLoaded', async () => {
  if (previewMode) {
    byId('poll-status').textContent = 'Preview';
    byId('report-list').textContent = 'Sign in through Flask to see reports.';
    return;
  }
  try {
    station = await api('/api/auth/me');
    byId('office-name-lbl').textContent = station.name;
    byId('practice-notice').hidden = !station.practice_only;
    if (activeTab === 'map') initMap();
    byId('report-list').addEventListener('click', event => {
      const button = event.target.closest('[data-report]');
      if (button) openReport(button.dataset.report);
    });
    await refreshDashboard();
    watchReports();
  } catch (error) {
    handleError(error, 'Could not load the station dashboard.');
  }
});

bindActions('click', {
  exportPDF, logout, clearFilters, refreshDashboard, dismissBanner, deleteStation, focusLatestReport,
  cancelDeletion: () => byId('delete-dialog').close(),
});
bindActions('submit', { confirmStationDeletion });
bindActions('change', { loadReports: filterReports });
bindActions('input', { filterReports });
for (const button of document.querySelectorAll('[data-tab]')) {
  button.addEventListener('click', () => {
    switchDashTab(button.dataset.tab);
    if (stackedDashboard.matches) {
      byId('dash-content').scrollIntoView({ block: 'start' });
    }
  });
}
