// Server-hosted listening jams: session lifecycle, polling and the Jam page.

import {
  $$, els, state, icon, esc, fmtTime, plural, artContents, toast, navigate,
  apiFetch, jamApiFetch, openConfirm, closeModal,
} from './core.js';
import { applyJamPlayback, capturePlayerSnapshot, restorePlayer, renderNpTab, expectedJamPosition } from './player.js';

const SAVED_JAM_KEY = 'musify.jam';
const POLL_INTERVAL_MS = 500;
let lastJamPageKey = '';

function readSavedJam() {
  try {
    const raw = sessionStorage.getItem(SAVED_JAM_KEY);
    if (!raw) return null;
    const data = JSON.parse(raw);
    if (!data || typeof data.code !== 'string' || typeof data.token !== 'string') return null;
    if (!/^[A-Z0-9]{6}$/.test(data.code) || !data.token) return null;
    return data;
  } catch { return null; }
}

function saveSavedJam() {
  try {
    sessionStorage.setItem(SAVED_JAM_KEY, JSON.stringify({
      code: state.jam.code,
      token: state.jam.token,
      memberId: state.jam.memberId,
      role: state.jam.role,
    }));
  } catch { /* private browsing or storage disabled */ }
}

function clearSavedJam() {
  try { sessionStorage.removeItem(SAVED_JAM_KEY); } catch { /* ignore */ }
}

function updateJamIndicators() {
  $$('.side-link[data-nav="jam"], .mobile-nav a[data-nav="jam"]').forEach((link) => {
    link.classList.toggle('has-jam', !!state.jam.active);
  });
  if (els.app) els.app.classList.toggle('in-jam', !!state.jam.active);
}

function normalizeCode(value) {
  return String(value || '').toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 6);
}

function jamExitNotice(message) {
  if (/not found/i.test(message)) return 'The jam ended.';
  if (/not in this jam|token is required/i.test(message)) return 'You were removed from the jam.';
  return '';
}

function stopJamPolling() {
  if (state.jam.pollTimer) clearTimeout(state.jam.pollTimer);
  state.jam.pollTimer = null;
  state.jam.polling = false;
}

function schedulePoll(delay = POLL_INTERVAL_MS) {
  stopJamPolling();
  if (!state.jam.active) return;
  state.jam.pollTimer = setTimeout(async () => {
    await pollJamOnce();
    if (state.jam.active) schedulePoll(POLL_INTERVAL_MS);
  }, delay);
}

async function pollJamOnce() {
  if (!state.jam.active || state.jam.polling) return;
  state.jam.polling = true;
  try {
    const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}`);
    if (!state.jam.active || !data || !data.jam) return;
    const jam = data.jam;
    if (typeof state.jam.lastRevision === 'number' && state.jam.lastRevision >= 0 && jam.revision < state.jam.lastRevision) return;
    applyJamPlayback(jam);
  } catch (error) {
    const message = String((error && error.message) || '');
    const notice = jamExitNotice(message);
    if (notice && state.jam.active) finishJamExit(notice);
  } finally {
    state.jam.polling = false;
  }
}

function resetJamState() {
  stopJamPolling();
  state.jam.active = false;
  state.jam.code = '';
  state.jam.token = '';
  state.jam.memberId = '';
  state.jam.role = 'guest';
  state.jam.state = null;
  state.jam.playback = null;
  state.jam.lastRevision = -1;
  state.jam.savedPlayer = null;
  state.jam.error = '';
  state.jam.endedMessage = '';
  state.jam.starting = false;
}

function finishJamExit(message, { notify = true } = {}) {
  const savedPlayer = state.jam.savedPlayer;
  resetJamState();
  clearSavedJam();
  updateJamIndicators();
  if (state.ready) {
    restorePlayer(savedPlayer || null);
    if (state.np.open) renderNpTab();
  }
  if (notify && message) toast(message, '', 'jam', 2400);
  window.dispatchEvent(new CustomEvent('musify:jam-change'));
}

function beginJamSession(data) {
  if (!data || !data.jam || !data.code || !data.token) throw new Error('The server did not return a jam session.');
  stopJamPolling();
  state.jam.active = true;
  state.jam.code = data.code;
  state.jam.token = data.token;
  state.jam.memberId = data.memberId || (data.jam.you && data.jam.you.id) || '';
  state.jam.role = data.role || (data.jam.you && data.jam.you.role) || 'guest';
  state.jam.state = null;
  state.jam.playback = null;
  state.jam.lastRevision = -1;
  state.jam.error = '';
  saveSavedJam();
  updateJamIndicators();
  applyJamPlayback(data.jam);
  schedulePoll(POLL_INTERVAL_MS);
}

export async function hostJam() {
  if (state.jam.starting) return;
  state.jam.starting = true;
  updateJamPageForce();
  try {
    const savedPlayer = state.jam.active ? state.jam.savedPlayer : capturePlayerSnapshot();
    const data = await apiFetch('/api/jams', { method: 'POST', body: {} });
    state.jam.savedPlayer = savedPlayer;
    beginJamSession(data);
    toast(`Jam started. Share code ${data.code}.`, '', 'jam', 3200);
    if (state.route.name !== 'jam') navigate('/jam');
    else updateJamPageForce();
  } catch (error) {
    toast(error.message || 'Could not start a jam.', 'error');
  } finally {
    state.jam.starting = false;
    if (state.route.name === 'jam') updateJamPageForce();
  }
}

export async function joinJam(rawCode) {
  const code = normalizeCode(rawCode);
  if (code.length !== 6) {
    toast('Enter the 6-character jam code.', 'error');
    return;
  }
  if (state.jam.starting) return;
  state.jam.starting = true;
  try {
    const savedPlayer = state.jam.active ? state.jam.savedPlayer : capturePlayerSnapshot();
    const data = await apiFetch(`/api/jams/${encodeURIComponent(code)}/join`, { method: 'POST', body: {} });
    state.jam.savedPlayer = savedPlayer;
    beginJamSession(data);
    toast(`Joined jam ${data.code}.`, '', 'jam', 2200);
    if (state.route.name !== 'jam') navigate('/jam');
    else updateJamPageForce();
  } catch (error) {
    toast(error.message || 'Could not join the jam.', 'error');
  } finally {
    state.jam.starting = false;
    if (state.route.name === 'jam') updateJamPageForce();
  }
}

export async function leaveJam() {
  if (!state.jam.active) return;
  const code = state.jam.code;
  try {
    await jamApiFetch(`/api/jams/${encodeURIComponent(code)}/leave`, { method: 'POST', body: {} });
  } catch { /* Leave locally even if the server already dropped the jam. */ }
  finishJamExit('You left the jam.');
}

export async function endJam() {
  if (!state.jam.active) return;
  if (state.jam.role !== 'owner') {
    toast('Only the jam owner can end the jam.', '', 'user', 1800);
    return;
  }
  const code = state.jam.code;
  try {
    await jamApiFetch(`/api/jams/${encodeURIComponent(code)}`, { method: 'DELETE' });
  } catch (error) {
    toast(error.message || 'Could not end the jam.', 'error');
    return;
  }
  finishJamExit('Jam ended.');
}

export async function kickJamMember(memberId) {
  if (!state.jam.active) return;
  if (state.jam.role !== 'owner') {
    toast('Only the jam owner can remove listeners.', '', 'user', 1800);
    return;
  }
  const jam = state.jam.state;
  const id = String(memberId || '').trim();
  if (!jam || !id) return;
  const member = (Array.isArray(jam.members) ? jam.members : []).find((item) => item.id === id);
  if (!member || member.role === 'owner' || (jam.you && member.id === jam.you.id)) return;
  const name = member.name || 'this listener';
  const code = state.jam.code;
  openConfirm({
    title: `Remove ${name} from the jam?`,
    message: `${name} will be disconnected from this jam. They can join again with the jam code.`,
    confirmLabel: 'Remove listener', danger: true,
    onConfirm: async () => {
      const data = await jamApiFetch(`/api/jams/${encodeURIComponent(code)}/kick`, {
        method: 'POST', body: { memberId: id },
      });
      closeModal();
      if (data && data.jam) applyJamPlayback(data.jam);
      toast(`Removed ${name} from the jam`, '', 'trash', 2200);
    },
  });
}

export async function restoreSavedJam() {
  const saved = readSavedJam();
  if (!saved) return;
  state.jam.code = saved.code;
  state.jam.token = saved.token;
  state.jam.memberId = saved.memberId || '';
  state.jam.role = saved.role || 'guest';
  state.jam.active = true;
  const personal = capturePlayerSnapshot();
  try {
    const data = await jamApiFetch(`/api/jams/${encodeURIComponent(saved.code)}`);
    if (!data || !data.jam) throw new Error('not found');
    state.jam.savedPlayer = personal;
    state.jam.token = saved.token;
    state.jam.active = true;
    state.jam.lastRevision = -1;
    updateJamIndicators();
    applyJamPlayback(data.jam);
    schedulePoll(POLL_INTERVAL_MS);
  } catch (error) {
    const message = String((error && error.message) || '');
    const notice = jamExitNotice(message);
    if (notice) {
      resetJamState();
      clearSavedJam();
      updateJamIndicators();
      toast(notice, '', 'jam', 2200);
    } else {
      // Keep the saved session so a network blip does not lose the jam.
      resetJamState();
      updateJamIndicators();
    }
  }
}

// ── Jam page ────────────────────────────────────────────────────────────────
function jamPageKey() {
  const jam = state.jam.state;
  if (!state.jam.active) return 'inactive';
  if (!jam) return `connecting|${state.jam.code}|${state.jam.role}`;
  const members = (jam.members || []).map((m) => `${m.id}:${m.online ? 1 : 0}:${m.name}`).join(',');
  return [
    'active', jam.code, state.jam.role, jam.revision, jam.playing ? 1 : 0,
    jam.index, jam.track && jam.track.id, members, (jam.queue || []).length,
  ].join('|');
}

function updateJamLiveTime() {
  const node = els.view ? els.view.querySelector('.jam-now-time') : null;
  if (!node || !state.jam.active || !state.jam.state) return;
  const jam = state.jam.state;
  const text = `${fmtTime(expectedJamPosition())}${jam.duration ? ` / ${fmtTime(jam.duration)}` : ''}`;
  if (node.textContent !== text) node.textContent = text;
}

function updateJamPageForce() {
  lastJamPageKey = '';
  if (state.route.name === 'jam') renderJamPage(null, { force: true });
}

function jamInactiveHTML() {
  return `<div class="page jam-page">
    <div class="jam-hero">
      <span class="eyebrow">Listen together</span>
      <h1 class="page-title">Jam</h1>
      <p class="jam-lead">Start a jam and share the 6-character code. Every device plays the same song at the same time. Anyone can add and reorder songs; the owner controls play, pause and skipping.</p>
    </div>
    <div class="jam-grid">
      <section class="jam-card">
        <div class="jam-card-icon">${icon('jam')}</div>
        <h2>Start a jam</h2>
        <p>You become the owner. Your queue plays on every device that joins.</p>
        <button class="pill-btn primary" type="button" data-action="jam-host"${state.jam.starting ? ' disabled' : ''}>${icon('play')}<span>${state.jam.starting ? 'Starting…' : 'Start a jam'}</span></button>
      </section>
      <section class="jam-card">
        <div class="jam-card-icon">${icon('user')}</div>
        <h2>Join with a code</h2>
        <p>Ask the owner for the 6-character code. You can leave at any time.</p>
        <form id="jam-join-form" class="jam-join-form" autocomplete="off">
          <input id="jam-code-input" class="jam-code-input" type="text" maxlength="6" placeholder="ABC234" aria-label="6-character jam code" spellcheck="false" autocapitalize="characters" autocomplete="off">
          <button class="pill-btn primary" type="submit">${icon('user')}<span>Join jam</span></button>
        </form>
      </section>
    </div>
    <p class="jam-footnote">${icon('radio')}<span>Everyone needs this Musify server's address. On the same Wi-Fi, open it with the server's network link.</span></p>
  </div>`;
}

function jamQueueRowsHTML(jam) {
  const queue = Array.isArray(jam.queue) ? jam.queue : [];
  const index = Number.isInteger(jam.index) ? jam.index : -1;
  if (!queue.length) {
    return '<div class="jam-empty jam-empty-small">The shared queue is empty. Open a song, album or playlist and use Play or Add to queue. Everyone in the jam can add songs.</div>';
  }
  return `<div class="jam-queue-list">${queue.map((track, i) => {
    const safe = track && typeof track === 'object' ? track : {};
    const current = i === index;
    const upcoming = i > index;
    const canUp = upcoming && i > index + 1;
    const canDown = upcoming && i < queue.length - 1;
    const controls = current ? '' : `<span class="jam-row-controls">
        <button class="jam-move-btn" type="button" data-action="jam-move" data-from="${i}" data-to="${i - 1}"${canUp ? '' : ' disabled'} aria-label="Move up" title="Move up">↑</button>
        <button class="jam-move-btn" type="button" data-action="jam-move" data-from="${i}" data-to="${i + 1}"${canDown ? '' : ' disabled'} aria-label="Move down" title="Move down">↓</button>
        <button class="icon-btn" type="button" data-action="queue-remove" data-index="${i}" aria-label="Remove from jam queue" title="Remove from jam queue">${icon('close')}</button>
      </span>`;
    return `<div class="jam-queue-row${current ? ' current' : ''}" data-action="queue-play" data-index="${i}">
      <span class="q-index">${current ? icon('volume') : i + 1}</span>
      <span class="track-art art-wrap">${artContents(safe)}</span>
      <span class="q-text"><span class="q-title">${esc(safe.title || 'Untitled')}</span><span class="q-sub">${esc(safe.artist || '')}${safe.duration ? ` · ${fmtTime(safe.duration)}` : ''}</span></span>
      ${controls}
    </div>`;
  }).join('')}</div>`;
}

function jamActiveHTML() {
  const jam = state.jam.state;
  const code = state.jam.code;
  if (!jam) {
    return `<div class="page jam-page">
      <div class="jam-hero"><span class="eyebrow">Jam</span><h1 class="page-title">Jam ${esc(code)}</h1>
      <p class="jam-lead">Connecting to the jam…</p></div>
    </div>`;
  }
  const owner = state.jam.role === 'owner';
  const ownerName = (jam.owner && jam.owner.name) || 'Owner';
  const members = Array.isArray(jam.members) ? jam.members : [];
  const queue = Array.isArray(jam.queue) ? jam.queue : [];
  const current = jam.track || (jam.index >= 0 ? queue[jam.index] : null) || null;
  const status = jam.playing ? 'Playing' : (queue.length ? 'Paused' : 'Waiting for songs');
  const statusClass = jam.playing ? 'is-live' : '';
  const lead = owner
    ? 'You own this jam. You control play, pause, seeking and skipping. Everyone can add, remove and reorder songs in the queue.'
    : `${esc(ownerName)} owns this jam. Anyone can add, remove and reorder songs in the queue. Only the owner controls playback.`;
  const membersHTML = members.map((member) => {
    const isYou = jam.you && member.id === jam.you.id;
    const canKick = owner && !isYou && member.role !== 'owner';
    const initial = String(member.name || '?').trim().charAt(0).toUpperCase() || '?';
    const kickButton = canKick
      ? `<button class="icon-btn jam-kick-btn" type="button" data-action="jam-kick" data-member-id="${esc(member.id)}" aria-label="Remove ${esc(member.name || 'Listener')} from jam" title="Remove from jam">${icon('close')}</button>`
      : '';
    return `<li class="jam-member">
      <span class="avatar">${esc(initial)}</span>
      <span class="jam-member-text"><strong>${esc(member.name || 'Listener')}${isYou ? ' <span class="jam-you">(you)</span>' : ''}</strong>${member.role === 'owner' ? '<small>Owner</small>' : '<small>Listener</small>'}</span>
      <span class="jam-online${member.online ? ' is-online' : ''}" title="${member.online ? 'Online' : 'Offline'}" aria-label="${member.online ? 'Online' : 'Offline'}"></span>
      ${kickButton}
    </li>`;
  }).join('');
  const nowHTML = current ? `<div class="jam-now">
      <span class="track-art art-wrap jam-now-art">${artContents(current)}</span>
      <div class="jam-now-text">
        <span class="eyebrow">${jam.playing ? 'Now playing' : 'Paused'}</span>
        <strong class="jam-now-title">${esc(current.title || 'Untitled')}</strong>
        <span class="jam-now-sub">${esc(current.artist || '')}${current.album && current.album.name ? ` · ${esc(current.album.name)}` : ''}</span>
      </div>
      <span class="jam-now-time">${fmtTime(jam.position || 0)}${jam.duration ? ` / ${fmtTime(jam.duration)}` : ''}</span>
    </div>` : `<div class="jam-empty">No song is playing yet. Add songs from a playlist, album or search. Anyone in the jam can add them.</div>`;
  return `<div class="page jam-page">
    <div class="jam-head">
      <div>
        <span class="eyebrow">Jam · ${owner ? 'You are the owner' : 'You are a guest'}</span>
        <h1 class="page-title">Jam <span class="jam-code" id="jam-code-label">${esc(code)}</span></h1>
        <p class="jam-lead">${lead}</p>
      </div>
      <div class="jam-head-actions">
        <button class="pill-btn" type="button" data-action="jam-copy" data-code="${esc(code)}">${icon('link')}<span>Copy code</span></button>
        <button class="pill-btn" type="button" data-action="open-queue">${icon('queue')}<span>Open queue</span></button>
        <button class="pill-btn${owner ? '' : ' primary'}" type="button" data-action="${owner ? 'jam-end' : 'jam-leave'}">${icon(owner ? 'trash' : 'close')}<span>${owner ? 'End jam' : 'Leave jam'}</span></button>
      </div>
    </div>
    <div class="jam-status-row">
      <span class="jam-status-pill ${statusClass}"><span class="jam-status-dot"></span>${status}</span>
      <span class="jam-meta">Share code <strong>${esc(code)}</strong></span>
      <span class="jam-meta">${plural(members.length, 'listener')}</span>
    </div>
    ${nowHTML}
    <div class="jam-columns">
      <section class="jam-card">
        <h2>Listeners</h2>
        <ul class="jam-members">${membersHTML}</ul>
      </section>
      <section class="jam-card jam-queue-card">
        <div class="jam-card-head"><h2>Shared queue</h2><span class="muted">${plural(queue.length, 'song')}</span></div>
        ${jamQueueRowsHTML(jam)}
        <p class="jam-hint">Drag songs in the now-playing Queue tab, or use the arrows here. ${owner ? 'Pick a song to jump to it.' : 'Only the owner can change the playing song.'}</p>
      </section>
    </div>
  </div>`;
}

export function renderJamPage(token = null, { force = false } = {}) {
  if (!els.view) return;
  const key = jamPageKey();
  if (!force && key === lastJamPageKey && els.view.querySelector('.jam-page')) {
    // Keep scroll position while only playback time changes.
    updateJamLiveTime();
    return;
  }
  lastJamPageKey = key;
  updateJamIndicators();
  els.view.innerHTML = state.jam.active ? jamActiveHTML() : jamInactiveHTML();
  if (state.route.name === 'jam') {
    const nav = $$('.side-nav .side-link');
    nav.forEach((el) => el.classList.toggle('active', el.dataset.nav === 'jam'));
    $$('.mobile-nav a').forEach((el) => el.classList.toggle('active', el.dataset.nav === 'jam'));
  }
}

// The Jam page updates when a poll or a jam action changes state.
window.addEventListener('musify:jam-change', () => {
  updateJamIndicators();
  if (state.route.name === 'jam') renderJamPage(null, { force: false });
  else updateJamLiveTime();
});

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && state.jam.active) pollJamOnce();
});
