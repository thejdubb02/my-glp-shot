// My GLP Shot: Next-shot countdown, shot list, site rotation and the shot dialog.
'use strict';

// ---------- Countdown / next shot ----------
// The k-th due date after a shot: calendar days in the user's timezone, at the
// shot's time of day, so a daylight saving change does not move it an hour.
// Every due date in the app (countdown, local and cloud reminders) comes from here.
function nextShotDate(lastWhen, k = 1) {
  if (!lastWhen) return null;
  const days = Math.max(1, settings.cadenceDays || 7) * k;
  try {
    const tz = getUserTz();
    const p = _tzParts(new Date(lastWhen), tz);
    const ymd = new Date(Date.UTC(+p.year, +p.month - 1, +p.day + days)).toISOString().slice(0, 10);
    const d = zonedWallToUtc(tz, ymd, +p.hour, +p.minute);
    if (Number.isFinite(d.getTime())) return d;
  } catch (_) {}
  // An unusable timezone setting falls back to device time.
  const d = new Date(lastWhen);
  d.setDate(d.getDate() + days);
  return d;
}
// Time left until the next shot: "2d 5h", "5h 10m", or "42m" in the last hour.
function countdownText(ms) {
  const days = Math.floor(ms / 86400000);
  const hours = Math.floor((ms % 86400000) / 3600000);
  const mins = Math.floor((ms % 3600000) / 60000);
  if (days > 0) return `${days}d ${hours}h`;
  return hours > 0 ? `${hours}h ${mins}m` : `${Math.max(1, mins)}m`;
}
function renderCountdown(shots) {
  const card = document.querySelector('.countdown-card');
  const val = $('#countdown-value');
  const sub = $('#countdown-sub');
  if (!shots.length) {
    val.textContent = 'No shots yet';
    sub.textContent = 'Tap + Log to add your first';
    card.classList.remove('due');
    return;
  }
  const last = shots[0];
  const next = nextShotDate(last.when);
  const diff = next - new Date();
  if (diff <= 0) {
    const overdueMs = -diff;
    const days = Math.floor(overdueMs / 86400000);
    val.textContent = days > 0 ? `${days}d overdue` : 'Due now';
    sub.textContent = `Last: ${fmtDate(last.when)} · ${last.dose}mg`;
    card.classList.add('due');
    updateAppBadge(1);
  } else {
    val.textContent = countdownText(diff);
    sub.textContent = `Due ${next.toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}`;
    card.classList.remove('due');
    updateAppBadge(0);
  }
}

// PWA Badge API — show a "1" on the installed-app icon when a shot is overdue.
// Silently no-ops on browsers that don't support it (Safari iOS as of 17.x).
function updateAppBadge(count) {
  try {
    if (count > 0 && 'setAppBadge' in navigator) {
      navigator.setAppBadge(count).catch(() => {});
    } else if ('clearAppBadge' in navigator) {
      navigator.clearAppBadge().catch(() => {});
    }
  } catch (e) { /* best-effort */ }
}

// ---------- Shot list rendering ----------
function shotItem(shot) {
  const li = document.createElement('li');
  li.dataset.id = shot.id;
  // Color intensity by dose: 1=<5, 2=5–7.4, 3=7.5–9.9, 4=10+
  let intensity = 1;
  if (shot.dose >= 10) intensity = 4;
  else if (shot.dose >= 7.5) intensity = 3;
  else if (shot.dose >= 5) intensity = 2;
  li.dataset.intensity = intensity;
  li.innerHTML = `
    <div>
      <div class="dose">${escapeHTML(shot.dose)} mg <span class="muted small">· ${escapeHTML(shot.med)}</span></div>
      <div class="meta">${escapeHTML(fmtDate(shot.when))}${shot.site ? ' · ' + escapeHTML(siteLabel(shot.site)) : ''}</div>
    </div>
    <span class="meta">›</span>
  `;
  li.addEventListener('click', () => openShotDialog(shot));
  return li;
}
// Stored site names keep their original em dash ("Thigh — Left"); show a hyphen.
function siteLabel(site) {
  return String(site).replace(/ — /g, ' - ');
}
function escapeHTML(s) {
  return String(s).replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
}
async function renderShots() {
  const shots = await getShotsSorted();
  const weights = await getWeightsSorted();
  const recent = $('#recent-shots');
  const full = $('#full-history');
  recent.innerHTML = '';
  full.innerHTML = '';
  if (!shots.length) {
    $('#empty-shots').classList.remove('hidden');
  } else {
    $('#empty-shots').classList.add('hidden');
    shots.slice(0, 5).forEach(s => recent.appendChild(shotItem(s)));
    shots.forEach(s => full.appendChild(shotItem(s)));
  }
  renderCountdown(shots);
  renderCountdownRing(shots);
  // Deliberately not awaited: this now fetches the chart library on first use,
  // and the rest of the shot list should not wait on a network round-trip.
  renderLevelChart(shots).catch(e => console.warn('level chart failed', e));
  renderBodyDiagram(shots);
  renderDoseTimeline(shots);
  await renderSideEffectsSummary(shots);
  await renderHero(shots, weights);
  await renderBadges(shots, weights);
  try { await renderSupplies(shots); } catch (e) {}
  try { await renderCost(weights); } catch (e) {}
  try { await renderPlateau(weights, shots); } catch (e) {}
  try { await renderInsights(); } catch (e) {}
  try { await evaluateGuidanceTriggers(); } catch (e) {}
  // A shot saved or deleted today can change the Home side effects card.
  try { await renderSymptomsCard(); } catch (e) {}
  return shots;
}

// ---------- Site rotation suggestion ----------
function suggestSite(shots) {
  // Shots come newest first, so the first hit per site is its latest use.
  const used = {};
  for (const s of shots) {
    const site = SITE_LEGACY_ALIAS[s.site] || s.site;
    if (site && !(site in used)) used[site] = new Date(s.when);
  }
  let best = CANONICAL_SITES[0], bestTime = Infinity;
  for (const site of CANONICAL_SITES) {
    const t = used[site] ? used[site].getTime() : 0;
    if (t < bestTime) { bestTime = t; best = site; }
  }
  return best;
}

// ---------- Shot dialog ----------
function refreshCustomSiteOptgroup() {
  const grp = $('#shot-site-custom-group');
  if (!grp) return;
  const sel = $('#shot-site');
  // Strip prior options on re-open.
  Array.from(grp.querySelectorAll('option')).forEach(o => o.remove());
  const list = (settings.customSites || []).slice(-10);
  if (!list.length) { grp.hidden = true; return; }
  grp.hidden = false;
  for (const name of list) {
    const o = document.createElement('option');
    o.textContent = name;
    o.value = name;
    grp.appendChild(o);
  }
  sel.appendChild(grp);  // ensure it stays before __custom even if HTML order shifts
}

function setCustomRowVisible(visible) {
  const row = $('#shot-site-custom-row');
  if (!row) return;
  row.classList.toggle('hidden', !visible);
}

async function openShotDialog(shot) {
  const isEdit = !!shot;
  $('#shot-form-title').textContent = isEdit ? 'Edit Shot' : 'Log Shot';
  $('#shot-id').value = isEdit ? shot.id : '';
  $('#shot-med').value = shot ? shot.med : settings.medication;
  $('#shot-dose-amt').value = shot ? shot.dose : settings.defaultDose;
  renderDoseChips('#shot-dose-chips', '#shot-dose-amt', $('#shot-med').value);
  $('#shot-when').value = shot ? localISOForInput(new Date(shot.when)) : localISOForInput();
  refreshCustomSiteOptgroup();
  const initialSite = shot ? (shot.site || '') : (window._preferredNextSite || '');
  // If the saved site is neither a canonical option nor a remembered custom one, treat it as a freeform custom name.
  const sel = $('#shot-site');
  const knownInDropdown = !!initialSite && Array.from(sel.querySelectorAll('option')).some(o => o.value === initialSite || o.textContent === initialSite);
  if (initialSite && !knownInDropdown) {
    sel.value = '__custom';
    $('#shot-site-custom').value = initialSite;
    setCustomRowVisible(true);
  } else {
    sel.value = initialSite;
    $('#shot-site-custom').value = '';
    setCustomRowVisible(false);
  }
  $('#shot-notes').value = shot ? (shot.notes || '') : '';
  $('#shot-delete').classList.toggle('hidden', !isEdit);
  writeSideEffects(shot ? shot.sideEffects : null);
  if (!isEdit) window._preferredNextSite = null;

  const shots = await getShotsSorted();
  if (!isEdit) {
    const suggest = suggestSite(shots);
    $('#site-suggestion').textContent = `Suggested next site: ${siteLabel(suggest)}`;
    if (!sel.value) sel.value = suggest;
  } else {
    $('#site-suggestion').textContent = '';
  }

  $('#shot-dialog').showModal();
}

// Critical UI listeners that must be attached even if IndexedDB / settings / SW init fail or hang.
// Wire these synchronously at script load time so bottom-nav and modal closes always work.
// Auth form state (used by both wireCriticalUI and the auth form handler).
let _authMode = 'signup';
function setAuthMode(m) {
  _authMode = m;
  document.querySelectorAll('#view-auth .auth-toggle-btn').forEach(b => {
    b.classList.toggle('active', b.getAttribute('data-auth-mode') === m);
  });
  const submit = document.getElementById('auth-submit');
  const help = document.getElementById('auth-help');
  const pw = document.getElementById('auth-pw');
  if (m === 'signup') {
    if (submit) submit.textContent = 'Create account & start free trial';
    if (help) help.textContent = 'Use a strong password. We encrypt your data with it before it ever leaves your device. If you forget it, your cloud copy is gone (data on each device is preserved).';
    if (pw) { pw.setAttribute('autocomplete', 'new-password'); pw.setAttribute('minlength', '8'); }
  } else {
    if (submit) submit.textContent = 'Sign in';
    if (help) help.textContent = 'Welcome back. Sign in to sync this device with your data.';
    if (pw) { pw.setAttribute('autocomplete', 'current-password'); pw.removeAttribute('minlength'); }
  }
  const forgot = document.getElementById('auth-forgot');
  if (forgot) forgot.parentElement.hidden = m === 'signup';
  const err = document.getElementById('auth-err');
  if (err) err.textContent = '';
}
