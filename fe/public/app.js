import {userOverview} from './overview.js';
import {library, catalog} from './library.js';
import {chatSettings} from './chats.js';
import {groups, connections, requested, serviceSettings} from './onboarding.js';

const $ = selector => document.querySelector(selector);
const titles = {
  catalog: 'Manage resources', library: 'Resource library', overview: 'Organization overview', search: 'Search', settings: 'Settings',
  groups: 'Group onboarding', connections: 'My connections',
  login: 'Sign in'
};
let user;
let page;
let signingOut = false;
let siteTitle = 'Management';

function updateTitle() {
  document.title = $('h1').textContent + ' | ' + siteTitle;
}

async function loadBranding() {
  try {
    const response = await fetch('/branding/site.json', {credentials: 'omit', redirect: 'error'});
    if (!response.ok) return;
    const site = await response.json();
    if (typeof site.name === 'string' && site.name.trim()) $('#siteName').textContent = site.name.trim();
    if (typeof site.title === 'string' && site.title.trim()) {
      siteTitle = site.title.trim();
      updateTitle();
    }
  } catch {
    // Keep the neutral defaults when site configuration is unavailable.
  }
}

function status(message = '', error = false) {
  $('#status').textContent = message;
  $('#status').classList.toggle('error', error);
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

async function api(path, method = 'GET', data) {
  const response = await fetch('/api/v1/' + path, {
    method, credentials: 'same-origin', cache: 'no-store', redirect: 'error',
    headers: data ? {'Content-Type': 'application/json'} : {},
    body: data ? JSON.stringify(data) : undefined,
    signal: page.signal
  });
  if (!response.ok) throw Object.assign(new Error(), {status: response.status});
  return response.status === 204 ? null : response.json();
}

function showSession(profile) {
  user = profile && {...profile, admin: profile.admin === true};
  $('nav').hidden = $('footer').hidden = !user;
  $('#name').textContent = user?.name || user?.id || '';
  $('#email').textContent = user?.email || '';
  $('#org').textContent = user?.org_id || '';
  for (const link of document.querySelectorAll('[data-admin]')) link.hidden = !user?.admin;
}

async function run(action, button) {
  const current = page;
  if (button) button.disabled = true;
  status('Working…');
  try {
    const message = await action();
    if (current === page) status(message);
  } catch (error) {
    if (current !== page) return;
    if (error.status === 401) {
      showSession(null);
      render();
      return;
    }
    const messages = {
      403: 'You do not have permission for this action.',
      409: 'Settings have changed. Reload before saving again.',
      422: 'Check your entries and try again.',
      400: 'Check your entries and try again.',
      429: 'Too many requests. Try again shortly.'
    };
    status(messages[error.status] || 'Request failed. Reload or try again.', true);
    if (!button) {
      const retry = element('button', 'Retry');
      retry.onclick = start;
      $('#view').replaceChildren(retry);
    }
  } finally {
    if (button) button.disabled = false;
  }
}

function mount(name) {
  $('#view').replaceChildren($('#' + name).content.cloneNode(true));
}

function submit(handler, form = $('form')) {
  form.onsubmit = event => {
    event.preventDefault();
    const button = form.querySelector('button');
    if (button.disabled) return;
    const data = Object.fromEntries(new FormData(form));
    for (const field of form.querySelectorAll('input[type=password]')) field.value = '';
    run(() => handler(data), button);
  };
}

async function overview() {
  mount('overview');
  const panel = $('#directory');
  userOverview(panel, {api, run, element, signal: page.signal, adminId: user.id});
  $('#refresh').onclick = render;
  const counts = await api('analytics').catch(error => {
    if (error.status === 401) throw error;
    return null;
  });
  if (!panel.isConnected) return;
  if (!counts) {
    $('#queue').textContent = 'Indexing metrics unavailable.';
    return;
  }
  const labels = {
    indexed: 'Indexed', pending: 'Pending',
    accepted: 'Accepted submissions', duplicates: 'Duplicates', searches: 'Searches'
  };
  for (const [key, label] of Object.entries(labels)) {
    const card = element('article', label);
    card.append(element('strong', counts[key].toLocaleString()));
    $('.metrics').append(card);
  }
  $('#queue').textContent = counts.pending === 0 ? 'No records are waiting for indexing.'
    : counts.pending.toLocaleString() + ' pending. Accepted records may take time to appear in search.';
  $('#updated').textContent = 'Updated ' + new Date().toLocaleTimeString();
}

function settings(config) {
  mount('settings');
  const ownId = $('#ownUserId');
  const result = $('#copyResult');
  ownId.value = user.id;
  ownId.onclick = () => ownId.select();
  $('#copyUserId').onclick = async () => {
    try {
      await navigator.clipboard.writeText(ownId.value);
      result.textContent = 'User ID copied.';
    } catch {
      ownId.focus();
      ownId.select();
      result.textContent = 'Your ID is selected. Use your device’s Copy command.';
    }
  };
  const promptForm = $('#promptForm');
  promptForm.elements.system_prompt.value = config.system_prompt ?? '';
  submit(async ({system_prompt}) => {
    const value = system_prompt.trim() ? system_prompt : '';
    await api('settings/prompt', 'PUT', {system_prompt: value});
    return value ? 'Personal prompt saved for new channel chats.' : 'Group default restored for new channel chats.';
  }, promptForm);
  const keyState = $('#keyState');
  const keyStatus = {
    pending: 'Waiting for Chat to confirm the key.',
    ready: 'Chat reports a saved credential.',
    key_required: 'A personal key is required.',
    revoked: 'The key has been revoked.',
    unavailable: 'Chat key status is unavailable.',
    blocked: 'Key synchronization is blocked.'
  };
  keyState.textContent = [config.litellm_key_configured ? 'A key is saved.' : 'No key saved.',
    keyStatus[config.litellm_status]].filter(Boolean).join(' ');
  submit(async data => {
    await api('settings/litellm', 'PUT', data);
    keyState.textContent = 'Key saved. Reopen Settings to check Chat synchronization.';
    return 'Key saved.';
  }, $('#keyForm'));
}

function search() {
  mount('search');
  submit(async ({query}) => {
    $('#results').replaceChildren();
    if (!query.trim()) return 'Enter a search term.';
    const {results} = await api('search', 'POST', {query: query.trim()});
    for (const record of results) {
      const card = document.createElement('article');
      const details = document.createElement('details');
      details.append(element('summary', 'Provenance'), element('pre', JSON.stringify(record.provenance, null, 2)));
      card.append(element('h2', record.source_id + ' / ' + record.record_id),
        element('pre', typeof record.content === 'string' ? record.content : JSON.stringify(record.content, null, 2)), details);
      $('#results').append(card);
    }
    return results.length ? 'Results returned · ' + results.length : 'No matching records.';
  });
}

function render() {
  page?.abort();
  page = new AbortController();
  const route = location.hash.slice(1);
  const allowed = [...document.querySelectorAll('nav a')].filter(a => !a.hidden);
  const name = !user ? 'login' : allowed.some(a => a.hash === location.hash)
    ? route : user.admin ? 'overview' : 'search';
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === '#' + name) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  $('#view').replaceChildren();
  $('h1').textContent = titles[name];
  $('h1').focus();
  updateTitle();
  status();
  if (!user) {
    mount('login');
    if (requested && location.hash === '#connections') {
      $('#view a').href += '?platform=' + requested;
    }
  }
  else if (name === 'catalog' && user.admin) catalog({api, mount, run});
  else if (name === 'library') library({api, mount, run});
  else if (name === 'groups') run(() => groups({api, mount, run}));
  else if (name === 'connections') run(() => connections({api, mount, run}));
  else if (name === 'overview') run(overview);
  else if (name === 'search') search();
  else if (name === 'settings') run(async () => {
    settings(await api('settings'));
    const chats = $('#chatSettings');
    await chatSettings(chats, {api, run});
    if (user?.admin && chats.isConnected) {
      const panel = element('div', '');
      $('#view').append(panel);
      const retry = element('button', 'Reload messaging services');
      retry.onclick = () => run(() => serviceSettings(panel, {api, run}), retry);
      panel.append(retry);
      await run(() => serviceSettings(panel, {api, run}), retry);
    }
  });
}

function start() {
  page?.abort();
  page = new AbortController();
  run(async () => {
    showSession(await api('me'));
    render();
  });
}

$('#logout').onclick = event => run(async () => {
  signingOut = true;
  page.abort();
  page = new AbortController();
  $('#view').replaceChildren();
  await run(async () => {
    await api('auth/logout', 'POST');
    showSession(null);
    render();
  });
  signingOut = false;
}, event.currentTarget);
window.onhashchange = () => { if (user && !signingOut) render(); };
window.onpageshow = event => { if (event.persisted) location.reload(); };
loadBranding();
start();
