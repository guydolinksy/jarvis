const $ = selector => document.querySelector(selector);
const titles = {
  overview: 'Organization overview', search: 'Search', settings: 'Personal settings',
  sso: 'Single sign-on', login: 'Sign in'
};
let user;
let page;
let signingOut = false;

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
  user = profile;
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

function submit(handler) {
  const form = $('form');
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
  const counts = await api('analytics');
  mount('overview');
  const labels = {
    indexed: 'Indexed', pending: 'Pending', users: 'Users',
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
  $('#refresh').onclick = event => run(overview, event.currentTarget);
}

function sso(config) {
  mount('sso');
  $('code').textContent = location.origin + '/api/v1/auth/callback';
  const fields = $('form').elements;
  fields.issuer.value = config.issuer || '';
  fields.client_id.value = config.client_id || '';
  fields.admin_emails.value = config.admin_emails.join('\n');
  fields.client_secret.required = !config.client_secret_configured;
  fields.client_secret.nextElementSibling.textContent = config.client_secret_configured
    ? 'Leave blank to keep the existing secret.' : 'Required for this provider.';
  submit(async data => {
    data.admin_emails = [...new Set(data.admin_emails.split(/\r?\n/).map(x => x.trim()).filter(Boolean))];
    if (!data.client_secret) delete data.client_secret;
    if (!data.admin_emails.length) return 'Enter at least one administrator email.';
    if (!data.admin_emails.some(email => email.toLowerCase() === user.email.toLowerCase()) &&
        !confirm('You may lose administrator access. Save anyway?')) return 'Changes canceled.';
    sso(await api('sso', 'PUT', data));
    return 'Sign-in settings saved.';
  });
}

function settings(config) {
  mount('settings');
  $('#keyState').textContent = config.litellm_key_configured
    ? 'A key is configured. Saving a new key replaces it.' : 'No personal key is configured.';
  submit(async data => {
    await api('settings/litellm', 'PUT', data);
    settings({litellm_key_configured: true});
    return 'Key saved.';
  });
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
  const requested = location.hash.slice(1);
  const allowed = [...document.querySelectorAll('nav a')].filter(a => !a.hidden);
  const name = !user ? 'login' : allowed.some(a => a.hash === location.hash)
    ? requested : user.admin ? 'overview' : 'search';
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === '#' + name) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  $('#view').replaceChildren();
  $('h1').textContent = titles[name];
  $('h1').focus();
  document.title = titles[name] + ' | Jarvis';
  status();
  if (!user) mount('login');
  else if (name === 'overview') run(overview);
  else if (name === 'search') search();
  else if (name === 'settings') run(async () => settings(await api('settings')));
  else run(async () => sso(await api('sso')));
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
start();
