// Page renderers and catalogue actions: home, search, library, playlists,
// albums, artists, liked songs and browse categories.

import {
  $, $$, els, state, icon, setUse, esc, fmtTime, fmtTotal, fmtDate, plural, heroColor, setHero,
  typeLabel, subtitleFor, hrefFor, apiFetch, toast, entityCache, detailCache, rememberTrack,
  rememberItem, ensureEntity, registerContext, trackForId, findLocalPlaylist, isLiked,
  isAlbumSaved, isArtistFollowed, isDownloaded, setLibrary, setDownloads, refreshLikeUI, refreshSaveUI, artContents,
  skeletonCardsHTML, skeletonRowsHTML, detailSkeletonHTML, emptyStateHTML, noticeHTML,
  openMenu, openModal, closeModal, openConfirm, navigate, saveRecentSearch, contexts,
} from './core.js';
import { playQueue, addToQueue, startRadio, updateCurrentRows } from './player.js';

const FILTERS = [['all', 'All'], ['songs', 'Songs'], ['albums', 'Albums'], ['artists', 'Artists'], ['playlists', 'Playlists'], ['videos', 'Videos']];
const TILE_STYLES = [
  ['#3e6b8a', '#1b3447', 'mic'], ['#9a3f65', '#4b1f36', 'heart'], ['#74522c', '#332210', 'disc'],
  ['#3d7a57', '#183a2b', 'music-list'], ['#6b4aa0', '#2d1f4a', 'radio'], ['#9a4b36', '#401b16', 'note'],
  ['#2f6f78', '#12333a', 'queue'], ['#8a742a', '#3d320e', 'clock'], ['#5a5f9c', '#262a4d', 'video'], ['#7d3f8f', '#35183e', 'user'],
];

function greeting() {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

function firstLetter(text) {
  const clean = String(text || 'M').trim();
  return clean ? clean[0].toUpperCase() : 'M';
}

// ── Cards ───────────────────────────────────────────────────────────────────
export function cardHTML(item) {
  if (!item || !item.id) return '';
  rememberItem(item);
  const type = item.type || 'track';
  const title = esc(item.title || item.name || 'Untitled');
  const sub = esc(subtitleFor({ ...item, type }));
  const href = hrefFor({ ...item, type });
  const playable = `${type === 'artist' ? ' is-artist' : ''}`;
  const artTag = (type === 'track' || !href)
    ? `<button class="card-art art-wrap" type="button" data-action="play-card" data-type="${esc(type)}" data-id="${esc(item.id)}" aria-label="Play ${title}">${artContents(item)}</button>`
    : `<a class="card-art art-wrap" href="${href}" aria-label="${title}">${artContents(item)}</a>`;
  const titleTag = (type === 'track' || !href)
    ? `<button class="card-title" type="button" data-action="play-card" data-type="${esc(type)}" data-id="${esc(item.id)}">${title}</button>`
    : `<a class="card-title" href="${href}">${title}</a>`;
  const subTag = href ? `<a class="card-sub" href="${href}">${sub}</a>` : `<span class="card-sub">${sub}</span>`;
  return `<article class="card${playable}">
    <div class="card-art-wrap">${artTag}<button class="card-play" type="button" data-action="play-card" data-type="${esc(type)}" data-id="${esc(item.id)}" aria-label="Play ${title}" title="Play">${icon('play')}</button></div>
    ${titleTag}${subTag}
  </article>`;
}

export function shelfHTML(title, items, { grid = false } = {}) {
  const clean = (items || []).filter((item) => item && item.id);
  if (!clean.length) return '';
  return `<section class="shelf"><div class="section-head"><h2>${esc(title)}</h2></div>
    <div class="${grid ? 'cards-grid' : 'shelf-row'}">${clean.map(cardHTML).join('')}</div>
  </section>`;
}

// ── Home ────────────────────────────────────────────────────────────────────
function quickPseudo() {
  return { type: 'liked', id: 'liked', title: 'Liked Songs', author: 'You' };
}

function quickItems(data) {
  const items = [];
  const seen = new Set();
  const add = (item) => {
    if (!item || !item.id) return;
    const key = `${item.type}|${item.id}`;
    if (seen.has(key)) return;
    seen.add(key);
    items.push(item);
  };
  add(quickPseudo());
  for (const playlist of data.playlists || []) add({ ...playlist, type: 'playlist', local: true });
  for (const album of data.savedAlbums || []) add({ ...album, type: 'album' });
  for (const shelf of data.shelves || []) {
    for (const item of shelf.items || []) {
      if (items.length >= 6) break;
      if (item.type === 'playlist' || item.type === 'album') add(item);
    }
  }
  return items.slice(0, 6);
}

function quickCardHTML(item) {
  rememberItem(item);
  const title = esc(item.title || 'Untitled');
  const href = hrefFor(item) || '#/liked';
  const art = item.type === 'liked'
    ? `<span class="quick-art liked">${icon('heart-fill')}</span>`
    : `<span class="quick-art art-wrap">${artContents(item)}</span>`;
  return `<div class="quick-card">
    <a class="quick-link" href="${href}">${art}<span class="quick-name">${title}</span></a>
    <button class="quick-play" type="button" data-action="play-card" data-type="${esc(item.type)}" data-id="${esc(item.id)}" aria-label="Play ${title}" title="Play">${icon('play')}</button>
  </div>`;
}

function homeHTML(data) {
  const quick = quickItems(data);
  const moods = data.moods || [];
  const recent = data.recent || [];
  const shelves = data.shelves || [];
  let body = '';
  if (data.upstreamError) {
    body += `<div class="notice">${icon('radio')}<span>YouTube Music did not answer, so only your local music is shown. Check your connection, then retry.</span><button class="text-btn" type="button" data-action="reload-home">Retry</button></div>`;
  }
  if (quick.length) body += `<section class="quick-grid" aria-label="Shortcuts">${quick.map(quickCardHTML).join('')}</section>`;
  if (moods.length) {
    body += `<section class="mood-section"><div class="section-head"><h2>Browse by mood &amp; genre</h2><button class="text-btn" type="button" data-action="goto-search">See all</button></div>
      <div class="chips-row">${moods.slice(0, 12).map((mood) => `<button class="chip" type="button" data-action="open-browse" data-params="${esc(mood.params)}" data-title="${esc(mood.title)}">${esc(mood.title)}</button>`).join('')}</div>
    </section>`;
  }
  if (recent.length) body += shelfHTML('Jump back in', recent.map((track) => ({ ...track, type: 'track' })));
  for (const shelf of shelves) body += shelfHTML(shelf.title || 'Made for you', shelf.items || []);
  if (!shelves.length && !recent.length) {
    body += emptyStateHTML({
      iconName: 'radio',
      title: data.upstreamError ? 'YouTube Music is not answering' : 'Start listening',
      text: data.upstreamError ? 'Your library still works. Check your internet connection, then retry.' : 'Search for a song, album or artist to start.',
      actions: `<button class="pill-btn primary" type="button" data-action="goto-search">${icon('search')}<span>Search music</span></button>`,
    });
  }
  return `<div class="page home-page">
    <div class="home-head">
      <div><p class="eyebrow">YouTube Music catalogue</p><h1 class="page-title">${greeting()}</h1></div>
      <button class="pill-btn" type="button" data-action="reload-home">${icon('radio')}<span>Refresh</span></button>
    </div>
    ${body}
  </div>`;
}

export async function renderHome(token) {
  setHero('hsl(172 30% 21%)');
  state.detail = null;
  els.view.innerHTML = `<div class="page home-page"><div class="home-head"><div><p class="eyebrow">YouTube Music catalogue</p><h1 class="page-title">${greeting()}</h1></div></div>
    <div class="cards-grid">${skeletonCardsHTML(10)}</div></div>`;
  try {
    const data = await apiFetch('/api/home');
    if (token !== state.renderToken) return;
    state.home = data;
    state.moods = data.moods || state.moods || [];
    els.view.innerHTML = homeHTML(data);
    refreshLikeUI();
    refreshSaveUI();
    updateCurrentRows();
  } catch (error) {
    if (token !== state.renderToken) return;
    els.view.innerHTML = `<div class="page">${emptyStateHTML({ iconName: 'radio', title: 'Home could not load', text: error.message || 'Try again in a moment.', actions: '<button class="pill-btn primary" type="button" data-action="retry-route">Try again</button>' })}</div>`;
  }
}

// ── Track table ─────────────────────────────────────────────────────────────
function artistLinks(track) {
  const artists = track.artists || [];
  if (artists.length) {
    return artists.map((artist) => (artist && artist.id
      ? `<a href="#/artist/${encodeURIComponent(artist.id)}">${esc(artist.name || 'Artist')}</a>`
      : esc((artist && artist.name) || 'Unknown artist'))).join(', ');
  }
  return esc(track.artist || 'Unknown artist');
}

function albumLink(track) {
  const album = track.album;
  if (album && album.id) return `<a href="#/album/${encodeURIComponent(album.id)}">${esc(album.name || 'Album')}</a>`;
  return album && album.name ? esc(album.name) : '';
}

function trackRowHTML(track, ctxKey, index, { showAlbum, showDate }) {
  rememberTrack(track);
  const liked = isLiked(track.id);
  const explicit = track.isExplicit ? '<span class="explicit" title="Explicit">E</span>' : '';
  const title = esc(track.title || 'Untitled');
  return `<tr class="track-row" data-action="row-play" data-ctx="${ctxKey}" data-index="${index}" data-id="${esc(track.id)}" tabindex="0" aria-label="Play ${title}">
    <td class="col-index"><span class="row-num">${index + 1}</span><span class="row-play-icon">${icon('play')}</span><span class="equalizer" aria-hidden="true"><i></i><i></i><i></i></span></td>
    <td><div class="track-cell"><span class="track-art art-wrap">${artContents(track)}</span><div class="track-text"><span class="track-name">${title}${explicit}</span><span class="track-artist">${artistLinks(track)}</span></div></div></td>
    ${showAlbum ? `<td class="col-album">${albumLink(track)}</td>` : ''}
    ${showDate ? `<td class="col-date">${track.addedAt ? esc(fmtDate(track.addedAt)) : ''}</td>` : ''}
    <td class="col-like"><button class="icon-btn like-btn${liked ? ' is-liked' : ''}" type="button" data-action="toggle-like" data-id="${esc(track.id)}" aria-label="${liked ? 'Remove from Liked Songs' : 'Save to Liked Songs'}" aria-pressed="${liked}" title="${liked ? 'Remove from Liked Songs' : 'Save to Liked Songs'}">${icon(liked ? 'heart-fill' : 'heart')}</button></td>
    <td class="col-duration"><span class="dur">${track.duration > 0 ? fmtTime(track.duration) : ''}</span><button class="icon-btn row-more" type="button" data-action="track-menu" data-id="${esc(track.id)}" aria-label="More options for ${title}" title="More options">${icon('more')}</button></td>
  </tr>`;
}

export function trackRowsHTML(visibleTracks, source, { ctxKey = null, allTracks = null, showAlbum = true, showDate = false, header = true } = {}) {
  const visible = (visibleTracks || []).filter((track) => track && track.id);
  const full = (allTracks || visible).filter((track) => track && track.id);
  if (!visible.length) return '';
  const key = ctxKey || registerContext(full, source);
  visible.forEach(rememberTrack);
  const rows = visible.map((track) => {
    let index = full.indexOf(track);
    if (index < 0) index = 0;
    return trackRowHTML(track, key, index, { showAlbum, showDate });
  }).join('');
  const head = header
    ? `<thead><tr><th class="col-index">#</th><th>Title</th>${showAlbum ? '<th class="col-album-h">Album</th>' : ''}${showDate ? '<th class="col-date-h">Date added</th>' : ''}<th class="col-like">${icon('heart')}</th><th class="col-duration">${icon('clock')}</th></tr></thead>`
    : '';
  return `<div class="panel track-panel"><table class="track-table">
    <colgroup><col class="col-num-w"><col>${showAlbum ? '<col class="col-album-w">' : ''}${showDate ? '<col class="col-date-w">' : ''}<col class="col-like-w"><col class="col-dur-w"></colgroup>
    ${head}<tbody>${rows}</tbody>
  </table></div>`;
}

// ── Search ──────────────────────────────────────────────────────────────────
function searchShellHTML(query) {
  return `<div class="page search-page">
    <div class="search-top">
      <h1 class="page-title">Search</h1>
      <form id="search-form" class="search-form" role="search" autocomplete="off">
        ${icon('search')}
        <input id="search-input" type="text" value="${esc(query)}" placeholder="What do you want to listen to?" aria-label="Search songs, albums, artists and playlists" autocomplete="off" spellcheck="false">
        <button class="icon-btn" type="button" data-action="clear-search" aria-label="Clear search"${query ? '' : ' hidden'}>${icon('close')}</button>
      </form>
      <div id="suggest-pop" class="suggest-pop hidden" role="listbox" aria-label="Search suggestions"></div>
    </div>
    <div id="search-body"></div>
  </div>`;
}

function browseTileHTML(mood, index) {
  const [a, b, iconName] = TILE_STYLES[index % TILE_STYLES.length];
  return `<button class="browse-tile" type="button" style="--tile-a:${a};--tile-b:${b}" data-action="open-browse" data-params="${esc(mood.params)}" data-title="${esc(mood.title)}">
    <span class="browse-name">${esc(mood.title)}</span><span class="browse-icon">${icon(iconName)}</span>
  </button>`;
}

async function ensureMoods() {
  if (state.moods || state.moodsLoading) return;
  state.moodsLoading = true;
  state.moodsError = null;
  try {
    const data = await apiFetch('/api/home');
    state.moods = data.moods || [];
    if (state.home) state.home.moods = state.moods;
  } catch (error) {
    state.moodsError = error.message || 'Browse categories could not load.';
  } finally {
    state.moodsLoading = false;
    if (state.route.name === 'search' && !state.search.query.trim() && $('#search-body') && !state.moodsLoading) renderSearchIdle();
  }
}

export function renderSearchIdle() {
  const body = $('#search-body');
  if (!body) return;
  const recent = (state.library && state.library.recentSearches) || [];
  let html = '';
  if (recent.length) {
    html += `<section class="recent-searches"><div class="section-head"><h2>Recent searches</h2><button class="text-btn" type="button" data-action="clear-searches">Clear</button></div>
      <div class="chip-cloud">${recent.map((query) => `<button class="chip chip-soft" type="button" data-action="recent-search" data-q="${esc(query)}">${icon('clock')}<span>${esc(query)}</span></button>`).join('')}</div>
    </section>`;
  }
  html += '<div class="section-head"><h2>Browse all</h2></div>';
  if (state.moods && state.moods.length) {
    html += `<div class="browse-grid">${state.moods.map(browseTileHTML).join('')}</div>`;
  } else if (state.moodsError) {
    html += `<div class="notice error">${icon('close')}<span>${esc(state.moodsError)}</span><button class="text-btn" type="button" data-action="reload-search-idle">Retry</button></div>`;
  } else {
    html += `<div class="browse-grid browse-loading">${Array.from({ length: 10 }, () => '<div class="skeleton" style="aspect-ratio:1.78/1;border-radius:9px"></div>').join('')}</div>`;
  }
  body.innerHTML = html;
  if (state.moods === null && !state.moodsLoading) ensureMoods();
}

export async function renderSearch(token, route) {
  setHero('hsl(258 24% 23%)');
  state.detail = null;
  const query = String((route.query && route.query.q) || '').trim();
  const filter = FILTERS.some(([key]) => key === (route.query && route.query.filter)) ? route.query.filter : 'all';
  state.search.query = query;
  state.search.filter = filter;
  state.search.results = null;
  state.search.loading = false;
  state.search.seq += 1;
  els.view.innerHTML = searchShellHTML(query);
  if (query) runSearch(query, filter);
  else {
    renderSearchIdle();
    ensureMoods();
    if (window.matchMedia('(min-width: 901px)').matches) {
      const input = $('#search-input');
      if (input) setTimeout(() => { try { input.focus({ preventScroll: true }); } catch { /* ignore */ } }, 30);
    }
  }
}

function filterRowHTML(active) {
  return `<div class="filter-row" role="tablist" aria-label="Search result types">${FILTERS.map(([key, label]) => `<button class="filter-pill${key === active ? ' active' : ''}" type="button" data-action="set-search-filter" data-filter="${key}" role="tab" aria-selected="${key === active}">${label}</button>`).join('')}</div>`;
}

function searchLoadingHTML(filter) {
  if (filter === 'songs' || filter === 'all') return `<div class="panel track-panel">${skeletonRowsHTML(7)}</div>`;
  return `<div class="cards-grid">${skeletonCardsHTML(8)}</div>`;
}

function topCardHTML(item) {
  rememberItem(item);
  const type = item.type || 'track';
  const title = item.title || item.name || 'Untitled';
  const sub = type === 'artist'
    ? (item.subscribers ? `${item.subscribers} subscribers` : 'Artist')
    : type === 'album' ? [item.artist, item.year].filter(Boolean).join(' · ') || 'Album'
      : type === 'playlist' ? (item.author || 'Playlist') : (item.artist || 'Song');
  const href = hrefFor(item);
  const link = type === 'track'
    ? `<button class="top-link" type="button" data-action="play-card" data-type="track" data-id="${esc(item.id)}" aria-label="Play ${esc(title)}"></button>`
    : `<a class="top-link" href="${href || '#/search'}" aria-label="Open ${esc(title)}"></a>`;
  return `<div class="top-card${type === 'artist' ? ' is-artist' : ''}">
    <div class="top-art art-wrap">${artContents(item)}</div>
    <div><div class="top-name">${esc(title)}</div><div class="top-kind"><span class="pill">${esc(typeLabel(type))}</span><span>${esc(sub)}</span></div></div>
    ${link}
    <button class="top-play" type="button" data-action="play-card" data-type="${esc(type)}" data-id="${esc(item.id)}" aria-label="Play ${esc(title)}" title="Play">${icon('play')}</button>
  </div>`;
}

function searchResultsHTML(data, query) {
  const hasAny = data.top || ['songs', 'albums', 'artists', 'playlists', 'videos'].some((key) => (data[key] || []).length);
  if (!hasAny) {
    return emptyStateHTML({ iconName: 'search', title: `No results found for "${query}"`, text: 'Check the spelling, or try a different artist, song or album.' });
  }
  if (data.filter !== 'all') {
    const items = data[data.filter] || [];
    if (!items.length) return emptyStateHTML({ iconName: 'search', title: `No ${data.filter} found`, text: `Nothing in ${data.filter} matches "${query}". Try another filter.` });
    if (data.filter === 'songs') {
      const source = { type: 'search', id: '', title: `Search: ${query}` };
      const ctxKey = registerContext(items, source);
      return `<div class="library-track-block">${trackRowsHTML(items, source, { ctxKey, showDate: false })}</div>`;
    }
    return `<div class="cards-grid">${items.map(cardHTML).join('')}</div>`;
  }
  let html = '';
  const songs = data.songs || [];
  const top = data.top;
  if (top || songs.length) {
    const topHTML = top ? `<section class="top-result"><h2>Top result</h2>${topCardHTML(top)}</section>` : '';
    const source = { type: 'search', id: '', title: `Search: ${query}` };
    const ctxKey = songs.length ? registerContext(songs, source) : null;
    const songsHTML = songs.length
      ? `<section class="top-songs"><h2>Songs</h2>${trackRowsHTML(songs.slice(0, 4), source, { ctxKey, allTracks: songs, showAlbum: false, showDate: false, header: false })}</section>`
      : '';
    html += `<div class="search-top-grid${top ? '' : ' no-top'}">${topHTML}${songsHTML}</div>`;
  }
  for (const [title, key] of [['Artists', 'artists'], ['Albums', 'albums'], ['Playlists', 'playlists'], ['Videos', 'videos']]) {
    const items = data[key] || [];
    if (items.length) html += shelfHTML(title, items);
  }
  return html;
}

export async function runSearch(query, filter = 'all') {
  const clean = String(query || '').trim();
  if (!clean) return;
  const seq = ++state.search.seq;
  state.search.query = clean;
  state.search.filter = filter;
  state.search.loading = true;
  state.search.results = null;
  const body = $('#search-body');
  if (!body) return;
  body.innerHTML = filterRowHTML(filter) + searchLoadingHTML(filter);
  try {
    const data = await apiFetch(`/api/search?q=${encodeURIComponent(clean)}&filter=${encodeURIComponent(filter)}`);
    if (seq !== state.search.seq || state.route.name !== 'search') return;
    state.search.results = data;
    state.search.loading = false;
    const target = $('#search-body');
    if (target) target.innerHTML = filterRowHTML(filter) + searchResultsHTML(data, clean);
    refreshLikeUI();
    updateCurrentRows();
  } catch (error) {
    if (seq !== state.search.seq || state.route.name !== 'search') return;
    state.search.loading = false;
    const target = $('#search-body');
    if (target) target.innerHTML = filterRowHTML(filter) + `<div class="notice error">${icon('close')}<span>${esc(error.message || 'Search failed.')}</span><button class="text-btn" type="button" data-action="retry-search">Try again</button></div>`;
  }
}

export function submitSearch(query) {
  const clean = String(query || '').trim();
  if (!clean) return;
  hideSuggestions();
  saveRecentSearch(clean);
  const filter = state.route.name === 'search' ? state.search.filter : 'all';
  const target = `#/search?q=${encodeURIComponent(clean)}&filter=${encodeURIComponent(filter)}`;
  if (location.hash === target) {
    state.search.query = clean;
    state.search.filter = filter;
    runSearch(clean, filter);
  } else {
    location.hash = target;
  }
}

export function updateSearchUrl(query, filter) {
  const clean = String(query || '').trim();
  const hash = clean
    ? `#/search?q=${encodeURIComponent(clean)}&filter=${encodeURIComponent(filter)}`
    : `#/search${filter !== 'all' ? `?filter=${encodeURIComponent(filter)}` : ''}`;
  try { history.replaceState(null, '', hash); } catch { /* ignore */ }
  if (state.route.name === 'search') state.route.query = clean ? { q: clean, filter } : (filter !== 'all' ? { filter } : {});
}

// Search suggestions
function hideSuggestions() {
  const pop = $('#suggest-pop');
  if (pop) { pop.classList.add('hidden'); pop.innerHTML = ''; }
  state.search.suggestions = [];
}

export function showSuggestions(items, query) {
  const pop = $('#suggest-pop');
  const input = $('#search-input');
  if (!pop || !input || input.value.trim() !== query) return;
  if (!items.length) { hideSuggestions(); return; }
  state.search.suggestions = items;
  pop.innerHTML = items.map((item) => `<button class="suggest-item" type="button" role="option" data-action="pick-suggestion" data-q="${esc(item)}">${icon('search')}<span>${esc(item)}</span></button>`).join('');
  pop.classList.remove('hidden');
}

export async function fetchSuggestions(query) {
  const clean = String(query || '').trim();
  if (!clean) { hideSuggestions(); return; }
  const seq = ++state.search.suggestSeq;
  try {
    const data = await apiFetch(`/api/suggestions?q=${encodeURIComponent(clean)}`);
    if (seq !== state.search.suggestSeq) return;
    showSuggestions(data.suggestions || [], clean);
  } catch {
    if (seq === state.search.suggestSeq) hideSuggestions();
  }
}

export function pickSuggestion(query) {
  const input = $('#search-input');
  if (input) input.value = query;
  submitSearch(query);
}

// ── Detail pages ────────────────────────────────────────────────────────────
export async function getDetail(type, id, force = false) {
  const key = `${type}|${id}`;
  if (!force && detailCache.has(key)) return detailCache.get(key);
  const path = type === 'album' ? `/api/album/${encodeURIComponent(id)}`
    : type === 'artist' ? `/api/artist/${encodeURIComponent(id)}`
      : `/api/yt/playlist/${encodeURIComponent(id)}`;
  const promise = apiFetch(path).then((data) => {
    rememberItem(data);
    detailCache.set(key, Promise.resolve(data));
    return data;
  }).catch((error) => {
    detailCache.delete(key);
    throw error;
  });
  detailCache.set(key, promise);
  return promise;
}

function showErrorView(error, title = 'Could not load this page') {
  els.view.innerHTML = `<div class="page">${emptyStateHTML({
    iconName: 'radio', title, text: (error && error.message) || 'Try again in a moment.',
    actions: `<button class="pill-btn primary" type="button" data-action="retry-route">Try again</button><button class="pill-btn" type="button" data-action="goto-search">${icon('search')}<span>Search music</span></button>`,
  })}</div>`;
}

function likedCoverHTML(tracks) {
  const images = tracks.map((track) => track && track.thumbnail).filter(Boolean).slice(0, 4);
  let cells = '';
  for (let i = 0; i < 4; i += 1) {
    if (images[i]) cells += `<img src="${esc(images[i])}" alt="" loading="lazy" onerror="this.remove()">`;
    else cells += `<span class="mosaic-fill">${icon('heart-fill')}</span>`;
  }
  return `<div class="detail-cover"><div class="liked-mosaic">${cells}</div></div>`;
}

function detailCoverHTML(data, variant) {
  if (variant === 'liked') return likedCoverHTML(data.tracks || []);
  const thumb = data.thumbnail || data.thumbnailUrl || (data.tracks && data.tracks[0] && data.tracks[0].thumbnail) || '';
  const fallback = variant === 'album' ? 'disc' : variant === 'downloads' ? 'download' : 'music-list';
  if (variant === 'downloads' && !thumb) return `<div class="detail-cover downloads-cover">${icon('download')}</div>`;
  return `<div class="detail-cover art-wrap">${artContents({ thumbnail: thumb, thumbnailUrl: thumb }, fallback)}</div>`;
}

function detailSource(data, variant) {
  const type = variant === 'liked' ? 'liked' : variant === 'downloads' ? 'downloads' : data.type || (variant === 'album' ? 'album' : 'playlist');
  return { type, id: data.id, title: data.title || data.name || 'Collection' };
}

function emptyTracksHTML(variant) {
  if (variant === 'downloads') {
    return emptyStateHTML({ iconName: 'download', title: 'No downloads yet', text: 'Open the three-dot menu on any song and choose Download for offline. Downloaded songs play without internet in the desktop app.', actions: '<button class="pill-btn primary" type="button" data-action="goto-search">Find music</button>' });
  }
  if (variant === 'liked') {
    return emptyStateHTML({ iconName: 'heart', title: 'Songs you like will appear here', text: 'Tap the heart on any song, then play them all from this page.', actions: '<button class="pill-btn primary" type="button" data-action="goto-search">Find music</button>' });
  }
  if (variant === 'local') {
    return emptyStateHTML({ iconName: 'music-list', title: 'This playlist is empty', text: 'Find a song, open its three-dot menu and choose Add to playlist.', actions: '<button class="pill-btn primary" type="button" data-action="goto-search">Find music</button>' });
  }
  return emptyStateHTML({ iconName: 'note', title: 'No songs here', text: 'YouTube Music did not return any playable songs for this collection.' });
}

function detailPageHTML(data, variant) {
  const tracks = data.tracks || [];
  const source = detailSource(data, variant);
  const ctxKey = registerContext(tracks, source);
  state.detailCtxKey = ctxKey;
  state.detailQuery = '';
  const title = data.title || data.name || 'Untitled';
  const total = tracks.reduce((sum, track) => sum + (Number(track.duration) || 0), 0);
  const author = data.artist || data.author || 'YouTube Music';
  const showDate = variant === 'liked' || variant === 'local' || variant === 'downloads' || data.local === true;
  const typeText = variant === 'album' ? 'Album' : variant === 'local' ? 'Playlist' : variant === 'liked' ? 'Playlist' : variant === 'downloads' ? 'Offline' : 'Playlist';
  const authorRow = variant === 'album'
    ? `${artistTextLinks(data)}${data.year ? `<span class="dot"></span><span>${esc(data.year)}</span>` : ''}`
    : `<span class="avatar">${esc(firstLetter(author))}</span><strong>${esc(author)}</strong>`;
  let actions = `<button class="round-play" type="button" data-action="play-detail" aria-label="Play" title="Play">${icon('play')}</button>
    <button class="round-outline" type="button" data-action="shuffle-detail" aria-label="Shuffle" title="Shuffle">${icon('shuffle')}</button>`;
  if (variant === 'album') {
    const saved = isAlbumSaved(data.id);
    actions += `<button class="round-outline js-save-album${saved ? ' active' : ''}" type="button" data-action="toggle-save-album" data-id="${esc(data.id)}" aria-label="Save album" title="${saved ? 'Remove saved album' : 'Save album'}" aria-pressed="${saved}">${icon(saved ? 'check' : 'plus')}</button>`;
  } else if (variant === 'local') {
    actions += `<button class="icon-btn icon-action" type="button" data-action="edit-playlist" data-id="${esc(data.id)}" title="Edit playlist" aria-label="Edit playlist">${icon('edit')}</button>
      <button class="icon-btn icon-action" type="button" data-action="delete-playlist" data-id="${esc(data.id)}" title="Delete playlist" aria-label="Delete playlist">${icon('trash')}</button>`;
  } else if (variant === 'playlist') {
    actions += `<button class="icon-btn icon-action" type="button" data-action="copy-playlist-link" data-id="${esc(data.id)}" title="Copy YouTube Music link" aria-label="Copy YouTube Music link">${icon('link')}</button>`;
  }
  const findLabel = variant === 'downloads' ? 'Find in downloads' : 'Find in playlist';
  const findBox = tracks.length
    ? `<div class="detail-find">${icon('search')}<input id="find-input" type="search" placeholder="${findLabel}" autocomplete="off" aria-label="${findLabel}"><button class="icon-btn" type="button" data-action="clear-find" aria-label="Clear find">${icon('close')}</button></div>`
    : '';
  const tracksHTML = tracks.length
    ? trackRowsHTML(tracks, source, { ctxKey, showDate, header: true })
    : emptyTracksHTML(variant);
  return `<div class="page detail-page" data-variant="${variant}">
    <header class="detail-head">
      ${detailCoverHTML(data, variant)}
      <div class="detail-meta">
        <span class="detail-type">${esc(typeText)}</span>
        <h1 class="detail-title">${esc(title)}</h1>
        ${data.description ? `<p class="detail-desc">${esc(data.description)}</p>` : ''}
        <div class="detail-sub">
          ${variant === 'album' ? `<span class="avatar">${esc(firstLetter(data.artist || 'A'))}</span>${artistTextLinks(data)}${data.year ? `<span class="dot"></span><span>${esc(data.year)}</span>` : ''}` : authorRow}
          <span class="dot"></span><span>${plural(tracks.length, 'song')}</span>
          ${total > 0 ? `<span class="dot"></span><span>${fmtTotal(total)}</span>` : ''}
        </div>
      </div>
    </header>
    <div class="detail-actions">${actions}${findBox}</div>
    <div id="detail-tracks">${tracksHTML}</div>
  </div>`;
}

function artistTextLinks(data) {
  const artists = (data.artists || []).length ? data.artists : [{ name: data.artist || data.author || 'Unknown artist', id: '' }];
  return artists.map((artist) => (artist.id
    ? `<a class="sub-link" href="#/artist/${encodeURIComponent(artist.id)}">${esc(artist.name || 'Artist')}</a>`
    : `<strong>${esc(artist.name || 'Artist')}</strong>`)).join(', ');
}

function afterDetailRender() {
  refreshLikeUI();
  refreshSaveUI();
  updateCurrentRows();
}

// Find in playlist: accent-folding, word-order-independent, ranked.
function foldText(value) {
  return String(value || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/&/g, ' and ').replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
}

export function filterTrackList(tracks, query) {
  const tokens = foldText(query).split(/\s+/).filter(Boolean);
  if (!tokens.length) return tracks;
  const full = tokens.join(' ');
  const scored = [];
  tracks.forEach((track, index) => {
    const albumName = track.album && (track.album.name || track.album);
    const fields = [track.title, track.artist, albumName, ...(track.artists || []).map((a) => a && a.name)];
    let best = null;
    fields.forEach((field, fieldIndex) => {
      const hay = foldText(field);
      if (!hay || !tokens.every((token) => hay.includes(token))) return;
      let score = 0;
      if (hay === full) score += 100;
      else if (hay.startsWith(full)) score += 60;
      else if (hay.includes(full)) score += 40;
      const words = hay.split(' ');
      score += tokens.filter((token) => words.includes(token)).length * 12;
      score -= fieldIndex * 0.5;
      if (best === null || score > best) best = score;
    });
    if (best !== null) scored.push({ score: best, index, track });
  });
  scored.sort((a, b) => b.score - a.score || a.index - b.index);
  return scored.map((entry) => entry.track);
}

export function applyDetailFind(query) {
  state.detailQuery = String(query || '');
  const detail = state.detail;
  const container = $('#detail-tracks');
  if (!detail || !container) return;
  const full = detail.tracks || [];
  if (!full.length) return;
  const source = detailSource(detail, detail.type || 'playlist');
  const showDate = detail.type === 'liked' || detail.type === 'local' || detail.local === true;
  const clearButton = $('.detail-find [data-action="clear-find"]');
  if (clearButton) clearButton.hidden = !state.detailQuery;
  if (!state.detailQuery.trim()) {
    container.innerHTML = trackRowsHTML(full, source, { ctxKey: state.detailCtxKey, showDate, header: true });
    refreshLikeUI();
    updateCurrentRows();
    return;
  }
  const filtered = filterTrackList(full, state.detailQuery);
  if (!filtered.length) {
    container.innerHTML = `<p class="find-summary">No songs in this collection match "${esc(state.detailQuery)}".</p>`;
    return;
  }
  const summary = `<p class="find-summary">Showing ${filtered.length} of ${full.length} songs for "${esc(state.detailQuery)}". <button class="text-btn" type="button" data-action="clear-find">Clear</button></p>`;
  container.innerHTML = summary + trackRowsHTML(filtered, source, { ctxKey: state.detailCtxKey, allTracks: full, showDate, header: true });
  refreshLikeUI();
  updateCurrentRows();
}

export async function renderAlbum(token, id) {
  setHero(heroColor(id, 38, 25));
  els.view.innerHTML = detailSkeletonHTML();
  try {
    const data = await getDetail('album', id);
    if (token !== state.renderToken) return;
    state.detail = data;
    rememberItem(data);
    els.view.innerHTML = detailPageHTML(data, 'album');
    afterDetailRender();
  } catch (error) {
    if (token !== state.renderToken) return;
    showErrorView(error, 'Album could not load');
  }
}

export async function renderRemotePlaylist(token, id) {
  setHero(heroColor(id, 36, 24));
  els.view.innerHTML = detailSkeletonHTML();
  try {
    const data = await getDetail('playlist', id);
    if (token !== state.renderToken) return;
    state.detail = data;
    rememberItem(data);
    els.view.innerHTML = detailPageHTML(data, 'playlist');
    afterDetailRender();
  } catch (error) {
    if (token !== state.renderToken) return;
    showErrorView(error, 'Playlist could not load');
  }
}

export async function renderLocalPlaylist(token, id) {
  const playlist = findLocalPlaylist(id);
  if (!playlist) {
    showErrorView(new Error('This playlist is not in your library anymore.'), 'Playlist not found');
    return;
  }
  setHero(heroColor(id, 36, 24));
  const tracks = (playlist.tracks || []).slice();
  const data = { ...playlist, type: 'playlist', local: true, tracks, author: 'You', title: playlist.title || playlist.name || 'Playlist' };
  if (!data.thumbnail) data.thumbnail = (tracks[0] && tracks[0].thumbnail) || '';
  state.detail = data;
  els.view.innerHTML = detailPageHTML(data, 'local');
  afterDetailRender();
}

export function renderDownloads(token) {
  setHero('hsl(160 35% 22%)');
  const tracks = (state.downloads || []).map((track) => ({ ...track, addedAt: track.downloadedAt || track.addedAt || '' }));
  const owner = (state.account && state.account.name) || 'You';
  const data = {
    type: 'downloads', id: 'downloads', local: true, title: 'Downloads', author: owner,
    description: 'Songs saved on this computer for offline listening. They play even when there is no internet connection.',
    tracks, thumbnail: '', year: '',
  };
  state.detail = data;
  els.view.innerHTML = detailPageHTML(data, 'downloads');
  afterDetailRender();
}

export function renderLiked(token) {
  setHero('hsl(246 48% 30%)');
  const liked = ((state.library && state.library.liked) || []).slice();
  const data = {
    type: 'liked', id: 'liked', local: true, title: 'Liked Songs', author: 'You',
    description: 'Songs you liked. Saved on this device.', tracks: liked, thumbnail: '', year: '',
  };
  state.detail = data;
  els.view.innerHTML = detailPageHTML(data, 'liked');
  afterDetailRender();
}

// ── Artist ──────────────────────────────────────────────────────────────────
function artistHTML(data, ctxKey, source) {
  const name = data.name || data.title || 'Artist';
  const image = data.thumbnail || data.thumbnailUrl || '';
  const followed = isArtistFollowed(data.id);
  const top = data.top_tracks || [];
  const albums = data.albums || [];
  const videos = data.videos || [];
  const popular = top.length
    ? trackRowsHTML(top.slice(0, 5), source, { ctxKey, allTracks: top, showDate: false, header: true })
    : emptyStateHTML({ iconName: 'note', title: 'No top songs', text: 'YouTube Music has no popular songs listed for this artist.' });
  const listenerText = data.monthlyListeners
    ? `${esc(data.monthlyListeners)} monthly listeners`
    : `${plural(top.length, 'popular song')}`;
  return `<div class="page artist-page">
    <section class="artist-banner">
      ${image ? `<img class="artist-banner-img" src="${esc(image)}" alt="" onerror="this.remove()">` : ''}
      <div class="artist-banner-meta"><span class="eyebrow">Artist</span><h1>${esc(name)}</h1><p>${listenerText}</p></div>
    </section>
    <div class="detail-actions">
      <button class="round-play" type="button" data-action="play-artist" aria-label="Play popular songs" title="Play">${icon('play')}</button>
      <button class="round-outline" type="button" data-action="shuffle-artist" aria-label="Shuffle popular songs" title="Shuffle">${icon('shuffle')}</button>
      <button class="pill-btn js-follow-artist${followed ? ' active' : ''}" type="button" data-action="toggle-follow-artist" data-id="${esc(data.id)}" aria-pressed="${followed}">${icon(followed ? 'check' : 'plus')}<span>${followed ? 'Following' : 'Follow'}</span></button>
    </div>
    <div class="artist-layout">
      <section class="artist-popular"><div class="section-head"><h2>Popular</h2></div>${popular}</section>
      <aside class="artist-about">
        ${image ? `<img class="artist-about-img" src="${esc(image)}" alt="" loading="lazy" onerror="this.remove()">` : ''}
        <div class="artist-about-body"><h2>About</h2><p>${esc(data.description || 'No biography is available for this artist on YouTube Music.')}</p></div>
      </aside>
    </div>
    ${albums.length ? `<section class="shelf"><div class="section-head"><h2>Discography</h2></div><div class="cards-grid">${albums.map(cardHTML).join('')}</div></section>` : ''}
    ${videos.length ? shelfHTML('Videos', videos) : ''}
  </div>`;
}

export async function renderArtist(token, id) {
  setHero(heroColor(id, 36, 22));
  els.view.innerHTML = detailSkeletonHTML();
  try {
    const data = await getDetail('artist', id);
    if (token !== state.renderToken) return;
    state.detail = data;
    rememberItem(data);
    const top = data.top_tracks || [];
    const source = { type: 'artist', id: data.id, title: data.name || data.title || 'Artist' };
    const ctxKey = registerContext(top, source);
    state.detailCtxKey = ctxKey;
    els.view.innerHTML = artistHTML(data, ctxKey, source);
    afterDetailRender();
  } catch (error) {
    if (token !== state.renderToken) return;
    showErrorView(error, 'Artist could not load');
  }
}

// ── Browse category ─────────────────────────────────────────────────────────
export async function renderBrowse(token, route) {
  const params = (route.query && route.query.params) || '';
  const title = (route.query && route.query.title) || 'Browse';
  setHero(heroColor(params || title, 38, 25));
  state.detail = null;
  if (!params) { showErrorView(new Error('This category link is missing its identifier.'), 'Category not found'); return; }
  const seq = ++state.browseSeq;
  els.view.innerHTML = `<div class="page browse-page"><div class="simple-head"><p class="eyebrow">Browse</p><h1 class="page-title">${esc(title)}</h1></div><div class="cards-grid">${skeletonCardsHTML(10)}</div></div>`;
  try {
    const data = await apiFetch(`/api/browse?params=${encodeURIComponent(params)}&title=${encodeURIComponent(title)}`);
    if (token !== state.renderToken || seq !== state.browseSeq) return;
    const playlists = data.playlists || [];
    els.view.innerHTML = `<div class="page browse-page"><div class="simple-head"><p class="eyebrow">Browse</p><h1 class="page-title">${esc(data.title || title)}</h1></div>
      ${playlists.length ? `<div class="cards-grid">${playlists.map(cardHTML).join('')}</div>` : emptyStateHTML({ iconName: 'music-list', title: 'Nothing here yet', text: 'YouTube Music did not return playlists for this category.' })}</div>`;
    refreshLikeUI();
    updateCurrentRows();
  } catch (error) {
    if (token !== state.renderToken || seq !== state.browseSeq) return;
    showErrorView(error, 'Category could not load');
  }
}

// ── Library ─────────────────────────────────────────────────────────────────
function libraryShellHTML() {
  const ui = state.libraryUI;
  const filters = [['all', 'All'], ['playlists', 'Playlists'], ['albums', 'Albums'], ['artists', 'Artists'], ['liked', 'Liked Songs']];
  return `<div class="page library-page">
    <div class="library-head">
      <div class="library-head-title">${icon('library')}<h1 class="page-title">Your Library</h1></div>
      <div class="library-head-actions">
        <button class="icon-btn" type="button" data-action="goto-search" title="Find music" aria-label="Find music">${icon('search')}</button>
        <button class="icon-btn" type="button" data-action="create-playlist" title="Create playlist" aria-label="Create playlist">${icon('plus')}</button>
      </div>
    </div>
    <div class="lib-toolbar">
      <div class="filter-row" id="library-filters" role="tablist" aria-label="Library filters">${filters.map(([key, label]) => `<button class="filter-pill${key === ui.filter ? ' active' : ''}" type="button" data-action="library-filter" data-filter="${key}" role="tab" aria-selected="${key === ui.filter}">${label}</button>`).join('')}</div>
      <div class="lib-tools-right">
        <div class="inline-search">${icon('search')}<input id="library-search" type="search" value="${esc(ui.query)}" placeholder="Search library" autocomplete="off" aria-label="Search your library"></div>
        <select id="library-sort" class="sort-select" aria-label="Sort library">
          <option value="recent"${ui.sort === 'recent' ? ' selected' : ''}>Recently played</option>
          <option value="added"${ui.sort === 'added' ? ' selected' : ''}>Recently added</option>
          <option value="az"${ui.sort === 'az' ? ' selected' : ''}>Alphabetical</option>
        </select>
      </div>
    </div>
    <div id="library-results" class="library-results"></div>
  </div>`;
}

function libraryRowHTML(type, item, { pinned = false } = {}) {
  const title = type === 'artist' ? (item.name || item.title || 'Artist') : (item.title || item.name || 'Untitled');
  let href = '';
  let cover = '';
  let sub = '';
  if (type === 'liked') {
    href = '#/liked';
    cover = `<span class="list-cover liked">${icon('heart-fill')}</span>`;
    sub = plural(item.trackCount || 0, 'liked song');
  } else if (type === 'downloads') {
    href = '#/downloads';
    cover = `<span class="list-cover downloads-cover">${icon('download')}</span>`;
    sub = `Offline on this computer · ${plural(item.trackCount || 0, 'song')}`;
  } else if (type === 'playlist') {
    href = `#/local/${encodeURIComponent(item.id)}`;
    rememberItem({ ...item, type: 'playlist', local: true });
    cover = `<span class="list-cover art-wrap">${artContents(item, 'music-list')}</span>`;
    const count = item.trackCount ?? (item.tracks || []).length;
    sub = `Playlist · You${count ? ` · ${plural(count, 'song')}` : ''}`;
  } else if (type === 'album') {
    href = `#/album/${encodeURIComponent(item.id)}`;
    rememberItem({ ...item, type: 'album' });
    cover = `<span class="list-cover art-wrap">${artContents(item, 'disc')}</span>`;
    sub = `Album · ${item.artist || 'Various Artists'}${item.year ? ` · ${item.year}` : ''}`;
  } else if (type === 'artist') {
    href = `#/artist/${encodeURIComponent(item.id)}`;
    rememberItem({ ...item, type: 'artist' });
    cover = `<span class="list-cover is-artist art-wrap">${artContents(item, 'user')}</span>`;
    sub = 'Artist';
  }
  let menu = '';
  if (type === 'playlist') {
    menu = `<button class="icon-btn" type="button" data-action="playlist-menu" data-id="${esc(item.id)}" aria-label="More options for ${esc(title)}" title="More options">${icon('more')}</button>`;
  } else if (type === 'album' || type === 'artist') {
    menu = `<button class="icon-btn" type="button" data-action="saved-item-menu" data-kind="${type}" data-id="${esc(item.id)}" aria-label="More options for ${esc(title)}" title="More options">${icon('more')}</button>`;
  }
  return `<div class="list-row">
    <a class="list-link" href="${href}">${cover}<span class="list-text"><span class="list-title">${esc(title)}${pinned ? '<span class="pin">Pinned</span>' : ''}</span><span class="list-sub">${esc(sub)}</span></span></a>
    ${menu}
  </div>`;
}

function sortLibrary(items, mode, dateKey) {
  const copy = [...items];
  if (mode === 'az') copy.sort((a, b) => String(a.title || a.name || '').localeCompare(String(b.title || b.name || '')));
  else if (mode === 'added' && dateKey) copy.sort((a, b) => String(b[dateKey] || '').localeCompare(String(a[dateKey] || '')));
  else if (mode === 'recent' && dateKey) copy.sort((a, b) => String(b[dateKey] || '').localeCompare(String(a[dateKey] || '')));
  return copy;
}

function libraryResultsHTML(source, isSearch) {
  const ui = state.libraryUI;
  const filter = ui.filter;
  const likedAll = (state.library && state.library.liked) || [];
  const liked = isSearch ? (source.tracks || []) : likedAll;
  let playlists = [...(source.playlists || [])];
  let albums = [...(source.albums || [])];
  let artists = [...(source.artists || [])];
  if (!isSearch) {
    playlists = sortLibrary(playlists, ui.sort, ui.sort === 'added' ? 'createdAt' : 'updatedAt');
    albums = sortLibrary(albums, ui.sort === 'az' ? 'az' : 'recent', null);
    artists = sortLibrary(artists, ui.sort === 'az' ? 'az' : 'recent', null);
  }
  let html = '';
  const showLiked = filter === 'all' || filter === 'liked';
  const showPlaylists = filter === 'all' || filter === 'playlists';
  const showAlbums = filter === 'all' || filter === 'albums';
  const showArtists = filter === 'all' || filter === 'artists';

  if (!isSearch && (filter === 'all' || filter === 'playlists')) {
    html += libraryRowHTML('liked', { type: 'liked', id: 'liked', title: 'Liked Songs', trackCount: likedAll.length }, { pinned: true });
  }
  if (!isSearch && filter === 'all') {
    html += libraryRowHTML('downloads', { type: 'downloads', id: 'downloads', title: 'Downloads', trackCount: (state.downloads || []).length }, { pinned: true });
  }
  if (showLiked && liked.length) {
    const sourceObj = { type: 'liked', id: 'liked', title: 'Liked Songs' };
    const ctxKey = registerContext(likedAll, sourceObj);
    html += `<div class="library-track-block"><div class="section-head"><h2>${isSearch ? 'Liked songs matching your search' : 'Liked songs'}</h2><button class="text-btn" type="button" data-action="play-liked">Play all</button></div>
      ${trackRowsHTML(liked, sourceObj, { ctxKey, allTracks: likedAll, showDate: false, header: false })}</div>`;
  }
  if (showPlaylists && playlists.length) {
    if (filter === 'all') html += '<div class="lib-subhead">Playlists</div>';
    html += playlists.map((playlist) => libraryRowHTML('playlist', { ...playlist, type: 'playlist', local: true })).join('');
  }
  if (showAlbums && albums.length) {
    if (filter === 'all') html += '<div class="lib-subhead">Albums</div>';
    html += albums.map((album) => libraryRowHTML('album', { ...album, type: 'album' })).join('');
  }
  if (showArtists && artists.length) {
    if (filter === 'all') html += '<div class="lib-subhead">Artists</div>';
    html += artists.map((artist) => libraryRowHTML('artist', { ...artist, type: 'artist' })).join('');
  }
  if (html) return html;
  if (isSearch) {
    return emptyStateHTML({ iconName: 'search', title: 'No matches in your library', text: `Nothing in your library matches "${ui.query}".` });
  }
  if (filter === 'liked') return emptyStateHTML({ iconName: 'heart', title: 'No liked songs yet', text: 'Tap the heart on any song and it will appear here.', actions: '<button class="pill-btn primary" type="button" data-action="goto-search">Find music</button>' });
  if (filter === 'playlists') return emptyStateHTML({ iconName: 'music-list', title: 'No playlists yet', text: 'Create a playlist and add songs from any track menu.', actions: `<button class="pill-btn primary" type="button" data-action="create-playlist">${icon('plus')}<span>Create playlist</span></button>` });
  if (filter === 'albums') return emptyStateHTML({ iconName: 'disc', title: 'No saved albums yet', text: 'Open an album and press the plus button to save it here.', actions: '<button class="pill-btn primary" type="button" data-action="goto-search">Find music</button>' });
  if (filter === 'artists') return emptyStateHTML({ iconName: 'user', title: 'No followed artists yet', text: 'Open an artist page and press Follow to keep them here.', actions: '<button class="pill-btn primary" type="button" data-action="goto-search">Find music</button>' });
  return emptyStateHTML({ iconName: 'library', title: 'Your library is waiting', text: 'Search for music, like songs and create playlists. Everything you save appears here.', actions: `<button class="pill-btn primary" type="button" data-action="goto-search">${icon('search')}<span>Find music</span></button><button class="pill-btn" type="button" data-action="create-playlist">${icon('plus')}<span>Create playlist</span></button>` });
}

export async function renderLibraryResults() {
  const container = $('#library-results');
  if (!container || !state.library) return;
  const ui = state.libraryUI;
  $$('#library-filters .filter-pill').forEach((button) => {
    button.classList.toggle('active', button.dataset.filter === ui.filter);
    button.setAttribute('aria-selected', String(button.dataset.filter === ui.filter));
  });
  const query = ui.query.trim();
  const seq = ++ui.seq;
  if (!query) {
    ui.loading = false;
    ui.results = null;
    container.innerHTML = libraryResultsHTML(state.library, false);
    refreshLikeUI();
    updateCurrentRows();
    return;
  }
  ui.loading = true;
  container.innerHTML = skeletonRowsHTML(5);
  try {
    const results = await apiFetch(`/api/library/search?q=${encodeURIComponent(query)}`);
    if (seq !== ui.seq || state.route.name !== 'library') return;
    ui.loading = false;
    ui.results = results;
    const target = $('#library-results');
    if (target) target.innerHTML = libraryResultsHTML(results, true);
    refreshLikeUI();
    updateCurrentRows();
  } catch (error) {
    if (seq !== ui.seq || state.route.name !== 'library') return;
    const target = $('#library-results');
    if (target) target.innerHTML = noticeHTML(error.message || 'Library search failed.', 'error');
  }
}

export function renderLibrary(token, { reset = true } = {}) {
  setHero('hsl(0 0% 14%)');
  state.detail = null;
  if (reset) {
    state.libraryUI.query = '';
    state.libraryUI.filter = 'all';
    state.libraryUI.results = null;
  }
  els.view.innerHTML = libraryShellHTML();
  renderLibraryResults();
}

export function refreshLibraryIfOpen() {
  if (state.route.name === 'library') renderLibraryResults();
}

// ── Catalogue actions ───────────────────────────────────────────────────────
export async function handleRowPlay(ctxKey, index, trackId) {
  const context = ctxKey ? contexts.get(ctxKey) : null;
  if (!context) {
    const track = trackForId(trackId);
    if (track) playQueue([track], 0, { type: 'track', id: track.id, title: track.title });
    return;
  }
  let at = -1;
  if (Number.isInteger(index) && context.tracks[index] && context.tracks[index].id === trackId) at = index;
  if (at < 0) at = context.tracks.findIndex((track) => track.id === trackId);
  if (at < 0) return;
  playQueue(context.tracks, at, context.source);
}


export async function toggleLikeById(id) {
  const track = trackForId(id);
  if (!track) { toast('This song is not available right now.', 'error'); return; }
  try {
    const data = await apiFetch('/api/library/like', { method: 'POST', body: { track } });
    setLibrary(data.library);
    toast(data.liked ? 'Added to Liked Songs' : 'Removed from Liked Songs', '', data.liked ? 'heart-fill' : 'heart', 1700);
  } catch (error) {
    toast(error.message || 'Could not update Liked Songs.', 'error');
  }
}

export async function toggleLikeCurrent() {
  const player = state.player;
  const track = player.index >= 0 ? player.queue[player.index] : null;
  if (track) await toggleLikeById(track.id);
}

export async function toggleSaveAlbumById(id, override = null) {
  const album = override || ensureEntity('album', id) || (state.library.savedAlbums || []).find((item) => item.id === id) || (state.detail && state.detail.id === id ? state.detail : null);
  if (!album) { toast('Album details are not ready yet.', 'error'); return; }
  try {
    const data = await apiFetch('/api/library/albums', { method: 'POST', body: { album } });
    setLibrary(data.library);
    toast(data.saved ? 'Saved album to Your Library' : 'Removed album from Your Library', '', data.saved ? 'check' : 'plus', 1800);
  } catch (error) {
    toast(error.message || 'Could not update saved albums.', 'error');
  }
}

export async function toggleFollowArtistById(id, override = null) {
  const artist = override || ensureEntity('artist', id) || (state.library.savedArtists || []).find((item) => item.id === id) || (state.detail && state.detail.id === id ? state.detail : null);
  if (!artist) { toast('Artist details are not ready yet.', 'error'); return; }
  try {
    const data = await apiFetch('/api/library/artists', { method: 'POST', body: { artist } });
    setLibrary(data.library);
    toast(data.saved ? 'Following artist' : 'Unfollowed artist', '', data.saved ? 'check' : 'user', 1800);
  } catch (error) {
    toast(error.message || 'Could not update followed artists.', 'error');
  }
}

export async function playCard(type, id, button = null) {
  if (type === 'liked') {
    const liked = (state.library && state.library.liked) || [];
    if (!liked.length) { toast('Like a few songs first, then play them here.', '', 'heart'); return; }
    playQueue(liked, Math.floor(Math.random() * liked.length), { type: 'liked', id: 'liked', title: 'Liked Songs' }, { shuffle: true });
    return;
  }
  if (type === 'track') {
    const track = trackForId(id) || ensureEntity('track', id);
    if (!track) { toast('This song is not available right now.', 'error'); return; }
    playQueue([track], 0, { type: 'track', id: track.id, title: track.title });
    return;
  }
  const item = ensureEntity(type, id);
  const title = (item && (item.title || item.name)) || 'Collection';
  if (button) { button.disabled = true; button.classList.add('is-busy'); }
  try {
    let tracks = [];
    let source = { type, id, title };
    if (type === 'album') {
      const detail = await getDetail('album', id);
      tracks = detail.tracks || [];
      source = { type: 'album', id, title: detail.title || title };
    } else if (type === 'artist') {
      const detail = await getDetail('artist', id);
      tracks = detail.top_tracks || [];
      source = { type: 'artist', id, title: detail.name || detail.title || title };
    } else if (type === 'playlist') {
      if ((item && item.local) || String(id).startsWith('local-')) {
        const playlist = findLocalPlaylist(id);
        tracks = (playlist && playlist.tracks) || [];
        source = { type: 'playlist', id, title: (playlist && (playlist.title || playlist.name)) || title };
      } else {
        const detail = await getDetail('playlist', id);
        tracks = detail.tracks || [];
        source = { type: 'playlist', id, title: detail.title || title };
      }
    }
    if (!tracks.length) { toast('This has no playable songs yet.', '', 'note'); return; }
    playQueue(tracks, 0, source);
  } catch (error) {
    toast(error.message || 'Could not load this music.', 'error');
  } finally {
    if (button) { button.disabled = false; button.classList.remove('is-busy'); }
  }
}

export async function copyTrackLink(track) {
  const url = `https://music.youtube.com/watch?v=${encodeURIComponent(track.id)}`;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(url); toast('YouTube Music link copied', '', 'link'); return; }
  } catch { /* fall through */ }
  try {
    const area = document.createElement('textarea');
    area.value = url; area.style.position = 'fixed'; area.style.opacity = '0';
    document.body.appendChild(area); area.select(); document.execCommand('copy'); area.remove();
    toast('YouTube Music link copied', '', 'link');
  } catch { toast('Could not copy the link.', 'error'); }
}

// ── Offline downloads ───────────────────────────────────────────────────────
export async function downloadTrack(track, button = null) {
  if (!track || !track.id) return;
  if (state.downloadingIds.has(track.id)) {
    toast('This song is already downloading.', '', 'download');
    return;
  }
  state.downloadingIds.add(track.id);
  const title = track.title || 'This song';
  if (button) { button.disabled = true; button.classList.add('is-busy'); }
  toast(`Downloading "${title}"…`, '', 'download', 1800);
  try {
    const data = await apiFetch(`/api/downloads/${encodeURIComponent(track.id)}`, { method: 'POST', body: { track } });
    setDownloads(data.downloads || []);
    toast(`"${title}" is saved for offline listening`, '', 'check', 3200);
  } catch (error) {
    toast(error.message || 'Could not download this song.', 'error', null, 4200);
  } finally {
    state.downloadingIds.delete(track.id);
    if (button) { button.disabled = false; button.classList.remove('is-busy'); }
  }
}

export async function removeDownload(track, button = null) {
  if (!track || !track.id) return;
  const title = track.title || 'This song';
  if (button) { button.disabled = true; button.classList.add('is-busy'); }
  try {
    const data = await apiFetch(`/api/downloads/${encodeURIComponent(track.id)}`, { method: 'DELETE' });
    setDownloads(data.downloads || []);
    toast(`Removed download: "${title}"`, '', 'trash');
  } catch (error) {
    toast(error.message || 'Could not remove the download.', 'error', null, 4200);
  } finally {
    if (button) { button.disabled = false; button.classList.remove('is-busy'); }
  }
}

export function toggleDownloadTrack(track) {
  if (!track || !track.id) return;
  if (isDownloaded(track.id)) return removeDownload(track);
  return downloadTrack(track);
}

export function openTrackMenu(track, anchor) {
  if (!track) return;
  const artist = (track.artists || []).find((item) => item && item.id);
  const album = track.album && track.album.id ? track.album : null;
  const liked = isLiked(track.id);
  const downloaded = isDownloaded(track.id);
  const inJam = !!(state.jam && state.jam.active);
  const jamOwner = inJam && state.jam.role === 'owner';
  const items = [];
  if (inJam) {
    if (jamOwner) {
      items.push({ label: 'Play now for everyone', icon: 'play', onClick: () => playQueue([track], 0, { type: 'track', id: track.id, title: track.title }) });
    }
    items.push({ label: 'Add to jam queue', icon: 'queue', onClick: () => addToQueue(track, false) });
    items.push({ label: 'Play next in jam', icon: 'queue', onClick: () => addToQueue(track, true) });
  } else {
    items.push({ label: 'Play now', icon: 'play', onClick: () => playQueue([track], 0, { type: 'track', id: track.id, title: track.title }) });
    items.push({ label: 'Play next', icon: 'queue', onClick: () => addToQueue(track, true) });
    items.push({ label: 'Add to queue', icon: 'queue', onClick: () => addToQueue(track, false) });
  }
  items.push(
    { label: 'Add to playlist', icon: 'plus', onClick: () => openAddToPlaylist(track) },
    { label: downloaded ? 'Remove download' : 'Download for offline', icon: downloaded ? 'check' : 'download', onClick: () => toggleDownloadTrack(track) },
    { sep: true },
  );
  if (album) items.push({ label: 'Go to album', icon: 'disc', onClick: () => navigate(`/album/${encodeURIComponent(album.id)}`) });
  if (artist) items.push({ label: 'Go to artist', icon: 'user', onClick: () => navigate(`/artist/${encodeURIComponent(artist.id)}`) });
  items.push({ label: 'Start song radio', icon: 'radio', onClick: () => startRadio(track) });
  items.push({ sep: true });
  items.push({ label: liked ? 'Remove from Liked Songs' : 'Save to Liked Songs', icon: liked ? 'heart-fill' : 'heart', onClick: () => toggleLikeById(track.id) });
  items.push({ label: 'Copy YouTube Music link', icon: 'link', onClick: () => copyTrackLink(track) });
  openMenu(anchor, items);
}

// ── Playlist dialogs ────────────────────────────────────────────────────────
export function openAddToPlaylist(track) {
  if (!track) return;
  const playlists = (state.library && state.library.playlists) || [];
  const list = playlists.length
    ? `<div class="playlist-pick-list">${playlists.map((playlist) => `<button class="playlist-pick" type="button" data-action="pick-playlist" data-id="${esc(playlist.id)}">
        <span class="list-cover art-wrap">${artContents({ thumbnail: playlist.thumbnail || (playlist.tracks && playlist.tracks[0] && playlist.tracks[0].thumbnail) || '' }, 'music-list')}</span>
        <span class="pick-text"><span class="pick-name">${esc(playlist.title || playlist.name || 'Playlist')}</span><span class="pick-sub">${plural((playlist.tracks || []).length, 'song')}</span></span>${icon('plus')}
      </button>`).join('')}</div>`
    : '<p class="modal-note">You do not have a playlist yet. Create one and this song will be added to it.</p>';
  openModal(`<div class="modal-card">
    <div class="modal-head"><div><span class="eyebrow">Add to playlist</span><h3>${esc(track.title || 'Song')}</h3></div><button class="icon-btn" type="button" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
    <div class="modal-body">${list}</div>
    <div class="modal-foot"><button class="pill-btn" type="button" data-action="create-playlist-for-track">${icon('plus')}<span>New playlist</span></button></div>
  </div>`, { onClose: () => { state.modal.track = null; } });
  state.modal.track = track;
}

export async function addTrackToPlaylist(playlistId, track) {
  try {
    const data = await apiFetch(`/api/library/playlists/${encodeURIComponent(playlistId)}/tracks`, { method: 'POST', body: { track } });
    const name = (data.playlist && (data.playlist.title || data.playlist.name)) || 'playlist';
    closeModal();
    setLibrary(data.library);
    toast(`Added to ${name}`, '', 'check');
  } catch (error) {
    toast(error.message || 'Could not add the song to that playlist.', 'error');
  }
}

export function openPlaylistEditor({ mode = 'create', playlist = null, track = null } = {}) {
  const editing = mode === 'edit' && playlist;
  const heading = editing ? 'Edit playlist' : 'Create playlist';
  const submitLabel = editing ? 'Save' : 'Create';
  openModal(`<div class="modal-card">
    <form id="playlist-form" data-mode="${editing ? 'edit' : 'create'}" data-id="${esc((playlist && playlist.id) || '')}" novalidate>
      <div class="modal-head"><div><span class="eyebrow">${editing ? 'Your playlist' : 'New playlist'}</span><h3>${heading}</h3></div><button class="icon-btn" type="button" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
      <div class="modal-body">
        <div class="field"><label for="playlist-name">Name</label><input id="playlist-name" name="name" type="text" maxlength="120" required value="${esc(editing ? (playlist.title || playlist.name || '') : '')}" placeholder="My playlist" autocomplete="off"></div>
        <div class="field"><label for="playlist-desc">Description</label><textarea id="playlist-desc" name="description" rows="3" maxlength="300" placeholder="What is this playlist about?">${esc(editing ? (playlist.description || '') : '')}</textarea></div>
        ${track ? `<p class="field-hint">"${esc(track.title || 'This song')}" will be added to the new playlist.</p>` : ''}
      </div>
      <div class="modal-foot"><button class="pill-btn" type="button" data-action="close-modal">Cancel</button><button class="pill-btn primary" type="submit">${submitLabel}</button></div>
    </form>
  </div>`, { onClose: () => { state.modal.track = null; } });
  state.modal.track = track || null;
  requestAnimationFrame(() => {
    const input = $('#playlist-name');
    if (input) { input.focus(); if (editing) input.select(); }
  });
}

export async function savePlaylistForm(form) {
  if (!form || state.modal.submitting) return;
  const mode = form.dataset.mode;
  const id = form.dataset.id;
  const nameInput = $('#playlist-name');
  const descInput = $('#playlist-desc');
  const name = (nameInput && nameInput.value.trim()) || '';
  if (!name) {
    toast('Give the playlist a name first.', 'error');
    if (nameInput) nameInput.focus();
    return;
  }
  const description = (descInput && descInput.value.trim()) || '';
  state.modal.submitting = true;
  try {
    let data;
    if (mode === 'edit') {
      data = await apiFetch(`/api/library/playlists/${encodeURIComponent(id)}`, { method: 'PUT', body: { name, description } });
    } else {
      data = await apiFetch('/api/library/playlists', { method: 'POST', body: { name, description, track: state.modal.track || undefined } });
    }
    closeModal();
    setLibrary(data.library);
    toast(mode === 'edit' ? 'Playlist updated' : `Created "${name}"`, '', 'check');
    if (mode === 'create' && state.route.name !== 'local') {
      // Keep the user where they are; the new playlist is in the sidebar and library.
    }
  } catch (error) {
    toast(error.message || 'Could not save the playlist.', 'error');
  } finally {
    state.modal.submitting = false;
  }
}

export function openPlaylistMenu(playlist, anchor) {
  if (!playlist) return;
  openMenu(anchor, [
    { label: 'Open playlist', icon: 'music-list', onClick: () => navigate(`/local/${encodeURIComponent(playlist.id)}`) },
    { label: 'Rename playlist', icon: 'edit', onClick: () => openPlaylistEditor({ mode: 'edit', playlist }) },
    { sep: true },
    { label: 'Delete playlist', icon: 'trash', danger: true, onClick: () => confirmDeletePlaylist(playlist) },
  ]);
}

export function confirmDeletePlaylist(playlist) {
  if (!playlist) return;
  const title = playlist.title || playlist.name || 'this playlist';
  openConfirm({
    title: 'Delete playlist?',
    message: `"${title}" and its track list will be removed from your library. This cannot be undone.`,
    confirmLabel: 'Delete playlist', danger: true,
    onConfirm: async () => {
      const data = await apiFetch(`/api/library/playlists/${encodeURIComponent(playlist.id)}`, { method: 'DELETE' });
      const wasOpen = state.route.name === 'local' && state.route.id === playlist.id;
      closeModal();
      setLibrary(data.library);
      if (wasOpen) navigate('/library');
      toast('Playlist deleted', '', 'trash');
    },
  });
}

export function openSavedItemMenu(kind, id, anchor) {
  const pool = kind === 'album' ? (state.library.savedAlbums || []) : (state.library.savedArtists || []);
  const item = ensureEntity(kind, id) || pool.find((entry) => entry.id === id);
  if (!item) return;
  openMenu(anchor, [
    { label: kind === 'album' ? 'Go to album' : 'Go to artist', icon: kind === 'album' ? 'disc' : 'user', onClick: () => navigate(`/${kind}/${encodeURIComponent(id)}`) },
    {
      label: kind === 'album' ? 'Remove from library' : 'Unfollow artist', icon: 'trash', danger: true,
      onClick: () => (kind === 'album' ? toggleSaveAlbumById(id, item) : toggleFollowArtistById(id, item)),
    },
  ]);
}
