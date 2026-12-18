const kinds = new Map([
  ['skill', 'Skill'], ['agent', 'Agent'], ['prompt_template', 'Prompt template']
]);

function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}

function button(text, action, secondary = true) {
  const el = node('button', text, secondary ? 'secondary' : '');
  el.type = 'button';
  el.onclick = action;
  return el;
}

function card(item) {
  const el = node('article');
  el.append(node('small', kinds.get(item.kind)), node('h2', item.name));
  if (item.description) el.append(node('p', item.description));
  return el;
}

function options(select) {
  for (const [value, label] of kinds) select.add(new Option(label, value));
}

function path(base, id) {
  if (!id || id === '.' || id === '..') throw new Error('Invalid resource ID');
  return base + '/' + encodeURIComponent(id);
}

export function library({api, mount, run}) {
  mount('library');
  const panel = document.querySelector('.libraryPanel');
  const find = selector => panel.querySelector(selector);
  const rows = find('#resourceRows');
  const state = find('#resourceState');
  const query = find('#resourceQuery');
  const type = find('#resourceKind');
  const browse = find('#browseResources');
  const mine = find('#myResources');
  options(type);
  let personal = false;
  let items = [];
  let loaded = false;

  function request(task) {
    return run(async () => {
      try {
        await task();
      } catch (error) {
        items = [];
        rows.replaceChildren();
        loaded = false;
        if (error.status === 401) {
          if (personal) throw error;
          // Catalog credentials may expire before the Jarvis session.
          state.textContent = 'Checking your session…';
          try {
            await api('me');
          } catch (sessionError) {
            if (sessionError.status === 401) throw sessionError;
            state.textContent = 'Could not check your session. Refresh to try again.';
            return;
          }
          const login = node('a', 'Sign in again to browse available resources');
          login.href = '/api/v1/auth/login';
          state.replaceChildren(login, '. You can still open My copies.');
          return;
        }
        if (error.status === 404) state.textContent = 'This resource is no longer available. Refresh the list.';
        else if (!personal && [403, 503].includes(error.status)) {
          state.textContent = 'Jarvis could not verify access to the library. Refresh to try again or open My copies.';
        } else state.textContent = 'Could not confirm the request. Refresh or check My copies before trying again.';
      }
    }, panel);
  }

  function load(showCopies) {
    personal = showCopies;
    loaded = false;
    items = [];
    rows.replaceChildren();
    browse.setAttribute('aria-pressed', String(!personal));
    mine.setAttribute('aria-pressed', String(personal));
    state.textContent = 'Loading resources…';
    return request(async () => {
      items = (await api(personal ? 'copies' : 'resources')).filter(item => kinds.has(item.kind));
      loaded = true;
      draw();
    });
  }

  function preview(item, el, open) {
    return request(async () => {
      const resource = await api(path(personal ? 'copies' : 'resources', item.id));
      const detail = node('div', undefined, 'resourceDetail');
      const close = button('Close', () => {
        detail.remove();
        open.hidden = false;
      });
      const content = node('pre', resource.body);
      detail.append(content, close);
      if (personal) {
        const copy = button('Copy text', async () => {
          try {
            await navigator.clipboard.writeText(resource.body);
            copy.textContent = 'Copied';
          } catch {
            const range = document.createRange();
            range.selectNodeContents(content);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            copy.textContent = 'Text selected · Use Copy';
          }
        });
        detail.prepend(copy);
      }
      if (!personal && !resource.copied) {
        const pull = button('Save personal copy', () => request(async () => {
          const saved = await api(path('resources', item.id) + '/pull', 'POST');
          item.copied = true;
          pull.remove();
          open.textContent = 'Preview original';
          detail.replaceChildren(node('p', 'Saved in My copies. Your personal version is shown below.'),
            node('pre', saved.body), close);
          state.textContent = 'Your copy of “' + saved.name + '” is available in My copies.';
        }), false);
        detail.prepend(pull);
      } else if (!personal) {
        detail.prepend(node('p', 'You already have a personal copy. This preview shows the current original.'));
      }
      open.hidden = true;
      el.append(detail);
    });
  }

  function draw() {
    if (!loaded) return;
    const text = query.value.trim().toLowerCase();
    const shown = items.filter(item => (!type.value || item.kind === type.value) &&
      [item.name, item.description].some(value => (value || '').toLowerCase().includes(text)));
    rows.replaceChildren();
    state.textContent = shown.length ? shown.length + (shown.length === 1 ? ' resource' : ' resources') :
      items.length ? 'No matching resources.' : personal ? 'No saved copies yet.' : 'No resources available.';
    for (const item of shown) {
      const el = card(item);
      const open = button(personal ? 'View copy' : item.copied ? 'Preview original' : 'Preview',
        () => preview(item, el, open));
      el.append(open);
      if (!personal && item.copied) el.append(node('small', 'Saved in My copies'));
      rows.append(el);
    }
  }

  query.oninput = type.onchange = draw;
  browse.onclick = () => load(false);
  mine.onclick = () => load(true);
  find('#reloadResources').onclick = () => load(personal);
  return load(false);
}

export function catalog({api, mount, run}) {
  mount('catalog');
  const panel = document.querySelector('.libraryPanel');
  const rows = panel.querySelector('#catalogRows');
  const editor = panel.querySelector('#resourceEditor');
  const state = panel.querySelector('#catalogState');
  const base = 'admin/resources';

  function edit(item) {
    const form = node('form');
    form.append(node('h2', item ? 'Edit resource' : 'New resource'));
    function field(label, tag, value, maxLength) {
      const wrapper = node('label', label);
      const input = node(tag);
      if (tag === 'select') options(input);
      if (value !== undefined) input.value = value;
      if (maxLength) input.maxLength = maxLength;
      input.required = true;
      input.autocomplete = 'off';
      wrapper.append(input);
      form.append(wrapper);
      return input;
    }
    const kind = field('Resource type', 'select', item?.kind);
    const name = field('Name', 'input', item?.name, 160);
    const description = field('Description (optional)', 'textarea', item?.description, 2000);
    description.required = false;
    const body = field('Content', 'textarea', item?.body, 200000);
    body.rows = 10;
    const groups = field('Audience · One exact group ID per line, up to 100', 'textarea', item?.groups.join('\n'));
    groups.rows = 4;
    const enabled = node('input');
    enabled.type = 'checkbox';
    enabled.checked = item?.enabled ?? false;
    const publish = node('label', 'Available to members of any listed group');
    publish.prepend(enabled);
    const actions = node('div', undefined, 'actions');
    actions.append(node('button', 'Save resource'), button('Cancel', () => editor.replaceChildren()));
    form.append(publish, actions);
    for (const input of [name, body, groups]) input.oninput = () => input.setCustomValidity('');
    form.onsubmit = event => {
      event.preventDefault();
      if (panel.disabled) return;
      const audience = [...new Set(groups.value.split(/\r?\n/).map(id => id.trim()).filter(Boolean))];
      if (!name.value.trim()) name.setCustomValidity('Enter a name.');
      if (!body.value.trim()) body.setCustomValidity('Enter resource content.');
      if (!audience.length || audience.length > 100) groups.setCustomValidity('Enter 1 to 100 distinct group IDs.');
      else if (audience.some(id => id.length > 512)) groups.setCustomValidity('Each group ID can contain up to 512 characters.');
      if (!form.reportValidity()) return;
      const data = {kind: kind.value, name: name.value.trim(), description: description.value.trim(),
        body: body.value, groups: audience, enabled: enabled.checked};
      run(async () => {
        await api(item ? path(base, item.id) : base, item ? 'PUT' : 'POST', data);
        await load();
        return 'Resource saved.';
      }, panel);
    };
    editor.replaceChildren(form);
    name.focus();
  }

  async function load() {
    rows.replaceChildren();
    editor.replaceChildren();
    state.textContent = '';
    const items = await api(base);
    if (!items.length) state.textContent = 'No published resources or drafts yet.';
    for (const item of items.filter(row => kinds.has(row.kind))) {
      const el = card(item);
      el.append(node('p', (item.enabled ? 'Published' : 'Hidden') + ' · ' + item.groups.join(', ')));
      const actions = node('div', undefined, 'actions');
      actions.append(button('Edit', () => edit(item)), button('Delete', () => {
        if (!confirm('Delete “' + item.name + '” from the library? Existing personal copies will remain.')) return;
        run(async () => {
          await api(path(base, item.id), 'DELETE');
          await load();
          return 'Resource deleted.';
        }, panel);
      }));
      el.append(actions);
      rows.append(el);
    }
  }
  panel.querySelector('#addResource').onclick = () => edit();
  panel.querySelector('#refreshCatalog').onclick = () => run(load, panel);
  return run(load, panel);
}
