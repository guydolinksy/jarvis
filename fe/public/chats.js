// IDs are opaque and scoped by the backend to the current session.
export function chatSettings(panel, {api, run}) {
  const find = selector => panel.querySelector(selector);
  const controls = find('fieldset');
  const policy = find('select');
  const search = find('input[type=search]');
  const list = find('ul');
  const all = find('#allChats');
  const bar = find('.chatBar');
  const enable = find('#enableChats');
  const disable = find('#disableChats');
  const feedback = find('[role=status]');
  const selected = new Set();
  let chats = [];
  let visible = [];
  let savedPolicy;
  const url = 'settings/chats';

  function selection() {
    const chosen = visible.filter(chat => selected.has(chat.id));
    all.disabled = !visible.length;
    all.checked = !!visible.length && chosen.length === visible.length;
    all.indeterminate = chosen.length > 0 && !all.checked;
    bar.hidden = !chosen.length;
    const overLimit = chosen.length > 10000;
    find('#chosenCount').textContent = chosen.length + ' selected' + (overLimit ? ' · Select up to 10,000 at once' : '');
    enable.disabled = overLimit || chosen.every(chat => chat.active);
    disable.disabled = overLimit || chosen.every(chat => !chat.active);
  }

  function draw() {
    const query = search.value.trim().toLowerCase();
    visible = chats.filter(chat => [chat.name, chat.platform, chat.instance, chat.channel_id]
      .some(value => String(value ?? '').toLowerCase().includes(query)));
    find('#chatCount').textContent = !chats.length ? 'No group chats discovered yet.' :
      visible.length + ' of ' + chats.length + ' chats';
    list.replaceChildren();
    for (const chat of visible) {
      const row = document.createElement('li');
      const pick = document.createElement('input');
      pick.type = 'checkbox';
      pick.checked = selected.has(chat.id);
      const label = document.createElement('label');
      const description = document.createElement('span');
      description.textContent = chat.name || chat.channel_id;
      const detail = document.createElement('small');
      detail.textContent = [chat.platform, chat.instance, chat.channel_id].join(' · ');
      description.append(detail);
      label.append(pick, description);
      pick.onchange = () => {
        if (pick.checked) selected.add(chat.id);
        else selected.delete(chat.id);
        selection();
      };
      const toggle = document.createElement('button');
      toggle.type = 'button';
      toggle.setAttribute('role', 'switch');
      toggle.setAttribute('aria-label', 'Route ' + description.textContent);
      function reflect() {
        toggle.setAttribute('aria-checked', String(chat.active));
        toggle.textContent = chat.active ? 'Enabled' : 'Disabled';
      }
      reflect();
      toggle.onclick = () => update([chat], !chat.active, reflect);
      row.append(label, toggle);
      list.append(row);
    }
    selection();
  }

  function save(task) {
    feedback.textContent = 'Saving…';
    return run(async () => {
      try {
        feedback.textContent = await task();
      } catch (error) {
        feedback.textContent = 'Could not confirm the change. Refresh to check your saved choices.';
        throw error;
      }
    }, controls);
  }
  function update(rows, active, reflect) {
    if (!rows.length || rows.length > 10000) return;
    save(async () => {
      await api(url, 'PUT', {ids: rows.map(chat => chat.id), active});
      for (const chat of rows) chat.active = active;
      if (reflect) {
        reflect();
        selection();
      } else draw();
      return 'Chat choices saved.';
    });
  }
  function reload() {
    feedback.textContent = 'Loading chats…';
    return run(async () => {
      try {
        const data = await api(url);
        savedPolicy = policy.value = data.policy;
        chats = data.chats;
        selected.clear();
        find('#chatChoices').hidden = false;
        draw();
        feedback.textContent = '';
      } catch (error) {
        find('#chatChoices').hidden = true;
        list.replaceChildren();
        selected.clear();
        feedback.textContent = 'Unable to load chats. Select Refresh to try again.';
        throw error;
      }
    }, controls);
  }
  policy.onchange = () => save(async () => {
    const value = policy.value;
    try {
      await api(url + '/policy', 'PUT', {policy: value});
      savedPolicy = value;
      return 'Default saved. Existing chat choices are unchanged.';
    } finally {
      policy.value = savedPolicy;
    }
  });
  search.oninput = () => { selected.clear(); draw(); };
  all.onchange = () => {
    selected.clear();
    if (all.checked) for (const chat of visible) selected.add(chat.id);
    draw();
  };
  find('#clearChats').onclick = () => { selected.clear(); draw(); };
  enable.onclick = () => update(visible.filter(chat => selected.has(chat.id)), true);
  disable.onclick = () => update(visible.filter(chat => selected.has(chat.id)), false);
  find('#refreshChats').onclick = reload;
  return reload();
}
