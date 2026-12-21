export function userOverview(panel, {api, run, element, signal, adminId}) {
  const find = selector => panel.querySelector(selector);
  const search = find('input[type=search]');
  const filters = find('fieldset');
  const body = find('tbody');
  const all = find('thead input');
  const count = find('#userCount');
  const bar = find('.chatBar');
  const [clear, again] = bar.querySelectorAll('button');
  const [previous, next] = find('#paging').children;
  const outcomes = find('#outcomes');
  const selected = new Set();
  const counters = new Map();
  let offset = 0, filter = 'total', version = 0, timer, sending = false;
  const limit = 50;

  for (const [key, title] of Object.entries({
    total: 'Total', active: 'Active (7d)', inactive: 'Inactive', invited: 'Invited', walk_in: 'Walk-in'
  })) {
    const label = element('label', title);
    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'activity';
    radio.value = key;
    radio.checked = key === filter;
    radio.onchange = () => {
      filter = key;
      load(0);
    };
    const value = element('strong', '—');
    counters.set(key, value);
    label.prepend(radio);
    label.append(value);
    filters.append(label);
  }

  function sync() {
    const boxes = body.querySelectorAll('input');
    for (const box of boxes) box.checked = selected.has(box.value);
    all.checked = boxes.length > 0 && selected.size === boxes.length;
    all.indeterminate = selected.size > 0 && !all.checked;
    all.disabled = !boxes.length || sending;
    bar.hidden = !selected.size;
    bar.querySelector('strong').textContent = selected.size + ' selected';
    for (const control of panel.querySelectorAll('tbody button, tbody input, .chatBar button')) {
      control.disabled = sending;
    }
  }

  function onboard(users) {
    if (sending || !users.length) return;
    const target = users.length === 1 ? users[0].name : users.length + ' users';
    if (!confirm('Onboard ' + target + ' again? The first matching enabled group determines the welcome message. All administrator-enabled channels with verified recipients will receive it. Personal changes will be kept.')) return;
    const refresh = document.querySelector('#refresh');
    refresh.disabled = true;
    sending = true;
    sync();
    outcomes.textContent = 'Requesting onboarding…';
    run(async () => {
      try {
        const {results} = await api('onboarding/again', 'POST', {user_ids: users.map(u => u.id)});
        const byId = new Map(results.map(result => [result.id, result]));
        const list = document.createElement('ul');
        for (const user of users) {
          const result = byId.get(user.id);
          const detail = result ? [result.status === 'no_match' ? 'No matching enabled group' : result.status,
            result.message].filter(Boolean).join(' · ') : 'No result returned';
          list.append(element('li', user.name + ' — ' + detail));
          selected.delete(user.id);
        }
        if (signal.aborted) return;
        outcomes.replaceChildren(element('h2', 'Onboarding results'), list);
        outcomes.focus();
      } catch (error) {
        if (signal.aborted) return;
        outcomes.textContent = 'Could not confirm onboarding. Check the outcome before retrying.';
        if (error.status === 401) throw error;
        outcomes.focus();
      } finally {
        refresh.disabled = false;
        sending = false;
        sync();
      }
    }, again);
  }

  function confirmDeletion(user) {
    if (sending || !user.id || user.id === adminId || signal.aborted) return;
    const dialog = find('#deleteUser');
    const form = dialog.querySelector('form');
    const input = form.querySelector('input');
    const submit = form.querySelector('[type=submit]');
    find('#deleteName').textContent = user.name;
    find('#deleteId').textContent = 'User ID · ' + user.id;
    input.value = '';
    submit.disabled = true;
    input.oninput = () => { submit.disabled = input.value !== 'DELETE'; };
    form.querySelector('[type=button]').onclick = () => dialog.close();
    form.onsubmit = event => {
      event.preventDefault();
      if (!dialog.open || sending || input.value !== 'DELETE' || signal.aborted) return;
      dialog.close();
      sending = true;
      sync();
      outcomes.textContent = 'Requesting permanent deletion…';
      outcomes.focus();
      run(async () => {
        try {
          const result = await api('overview/users/' + encodeURIComponent(user.id), 'DELETE', {confirm: user.id});
          if (signal.aborted) return;
          if (result?.status !== 'pending') throw new Error();
          outcomes.textContent = 'Deletion requested. Cleanup is pending.';
          load(0);
        } catch (error) {
          if (signal.aborted) return;
          if (error.status === 401) throw error;
          const messages = {
            403: 'You cannot delete this account.',
            404: 'This user could not be found. Refresh the list.',
            409: 'The user identity is ambiguous. Resolve the identity before deleting.',
            422: 'Confirmation failed. Refresh and verify the user ID.',
            503: 'Cleanup is unavailable. Check the account status before retrying.'
          };
          outcomes.textContent = messages[error.status] || 'Could not confirm deletion. Check the account status before retrying.';
        } finally {
          sending = false;
          sync();
        }
      }, document.querySelector('#refresh'));
    };
    dialog.onclose = () => {
      form.reset();
      form.onsubmit = null;
      find('#deleteName').textContent = '';
      find('#deleteId').textContent = '';
    };
    dialog.showModal();
  }

  function draw({users, counts, total}) {
    for (const [key, value] of counters) value.textContent = counts[key].toLocaleString();
    count.textContent = users.length ? (offset + 1) + '–' + (offset + users.length) + ' of ' + total :
      'No users match this search and filter.';
    previous.disabled = offset === 0;
    next.disabled = offset + users.length >= total;
    again.onclick = () => onboard(users.filter(user => selected.has(user.id)));
    all.onchange = () => {
      for (const user of users) all.checked ? selected.add(user.id) : selected.delete(user.id);
      sync();
    };
    for (const user of users) {
      const row = body.insertRow();
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.value = user.id;
      box.setAttribute('aria-label', 'Select ' + user.name);
      box.onchange = () => {
        box.checked ? selected.add(user.id) : selected.delete(user.id);
        sync();
      };
      row.insertCell().append(box);
      row.insertCell().textContent = user.name;
      row.insertCell().textContent = user.last_activity_at ? new Date(user.last_activity_at).toLocaleString() : 'Never';
      const send = element('button', '');
      send.className = 'secondary';
      send.title = 'Onboard ' + user.name + ' again';
      send.setAttribute('aria-label', send.title);
      send.innerHTML = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M3 4h18v13H9l-6 4zM7 9h10M7 13h6"/></svg>';
      send.onclick = () => onboard([user]);
      const actions = element('div', '');
      actions.className = 'userActions';
      actions.append(send);
      if (user.id !== adminId) {
        const remove = element('button', '');
        remove.className = 'deleteAction';
        remove.title = 'Delete ' + user.name + ' permanently';
        remove.setAttribute('aria-label', remove.title);
        remove.innerHTML = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"/></svg>';
        remove.onclick = () => confirmDeletion(user);
        actions.append(remove);
      }
      row.insertCell().append(actions);
    }
    sync();
  }

  function load(start, delay = 0) {
    clearTimeout(timer);
    const request = ++version;
    offset = start;
    selected.clear();
    body.replaceChildren();
    sync();
    previous.disabled = next.disabled = true;
    count.textContent = 'Loading users…';
    for (const value of counters.values()) value.textContent = '—';
    timer = setTimeout(() => run(async () => {
      const params = new URLSearchParams({q: search.value.trim(), filter, offset, limit});
      try {
        const data = await api('overview/users?' + params);
        if (request === version && !signal.aborted) draw(data);
      } catch (error) {
        if (request !== version || signal.aborted) return;
        if (error.status === 401) throw error;
        count.textContent = 'Could not load users. ';
        const retry = element('button', 'Retry');
        retry.onclick = () => load(start);
        count.append(retry);
      }
    }), delay);
  }
  signal.addEventListener('abort', () => clearTimeout(timer), {once: true});
  clear.onclick = () => { selected.clear(); sync(); };
  previous.onclick = () => load(offset - limit);
  next.onclick = () => load(offset + limit);
  search.oninput = () => load(0, 250);
  load(0);
}
