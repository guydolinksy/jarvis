const platforms = new Map([['slack', 'Slack'], ['jabber', 'Jabber via Alfred'], ['mattermost', 'Mattermost']]);

const target = new URLSearchParams(location.search).get('platform');
export const requested = platforms.has(target) ? target : null;
if (requested) history.replaceState(null, '', '/#connections');

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function field(form, label, value = '', type = 'text') {
  const wrapper = node('label', label);
  const input = node(type === 'textarea' ? 'textarea' : 'input');
  if (type === 'textarea') input.rows = 6;
  else input.type = type;
  input.required = true;
  input.value = value;
  input.autocomplete = type === 'password' ? 'new-password' : 'off';
  wrapper.append(input);
  form.append(wrapper);
  return input;
}

function toggle(parent, label, checked) {
  const wrapper = node('label', label);
  const input = node('input');
  input.type = 'checkbox';
  input.checked = checked;
  wrapper.prepend(input);
  parent.append(wrapper);
  return input;
}

function action(label, callback) {
  const button = node('button', label, 'secondary');
  button.type = 'button';
  button.onclick = () => callback(button);
  return button;
}

export async function groups({api, mount, run}) {
  const [presets, discovery] = await Promise.all([api('groups'), api('discovery')]);
  mount('groups');
  const list = document.querySelector('#presets');
  const editor = node('div');
  function edit(preset) {
    const form = node('form');
    const id = field(form, 'Directory group ID', preset?.group_id);
    id.readOnly = Boolean(preset);
    if (!preset) {
      const options = node('datalist');
      options.id = 'discoveredGroups';
      for (const row of discovery.groups) options.append(new Option(row.name, row.id));
      id.placeholder = discovery.groups.length ? 'Choose a discovered group or enter its ID' : 'Enter a group ID';
      id.setAttribute('list', options.id);
      form.append(options);
    }
    const priority = field(form, 'Priority (lowest number first)', preset?.priority ?? 100, 'number');
    priority.min = 1;
    priority.max = 1000000;
    priority.step = 1;
    const prompt = field(form, 'System prompt', preset?.system_prompt, 'textarea');
    const enabled = toggle(form, 'Automatically onboard newly discovered members', preset?.enabled ?? true);
    const choices = node('div', undefined, 'actions');
    const selected = [...platforms].map(([key, name]) =>
      [key, toggle(choices, name, preset?.platforms.includes(key))]);
    const save = node('button', 'Save preset');
    form.append(node('h2', 'Suggested connections in the welcome message'), choices, save);
    form.onsubmit = event => {
      event.preventDefault();
      const key = id.value.trim();
      if (!key || key === '.' || key === '..' || !prompt.value.trim()) return;
      if (!preset && presets.some(row => row.group_id === key)) {
        edit(presets.find(row => row.group_id === key));
        return;
      }
      run(async () => {
        await api('groups/' + encodeURIComponent(key), 'PUT', {
          system_prompt: prompt.value, enabled: enabled.checked, priority: priority.valueAsNumber,
          platforms: selected.filter(([, box]) => box.checked).map(([name]) => name)
        });
        await groups({api, mount, run});
        return 'Onboarding preset saved.';
      }, save);
    };
    editor.replaceChildren(form);
    (preset ? prompt : id).focus();
  }
  const direct = node('form');
  direct.append(node('h2', 'Onboard one user'));
  function choose(label, placeholder, items) {
    const wrapper = node('label', label);
    const select = node('select');
    select.required = true;
    select.add(new Option(placeholder, ''));
    for (const [value, text] of items) select.add(new Option(text, value));
    wrapper.append(select);
    direct.append(wrapper);
    return select;
  }
  const person = choose('Verified user', 'Choose a user', discovery.people.map(row =>
    [row.id, row.label + ' · ' + row.subject]));
  const defaults = choose('Copy defaults from', 'Choose a preset', presets.map(row =>
    [row.group_id, row.group_id + (row.enabled ? '' : ' (manual only)')]));
  const onboard = node('button', 'Onboard user');
  person.disabled = !discovery.people.length;
  if (person.disabled) {
    person.options[0].text = 'No eligible users';
    const help = node('p', 'Only currently verified users who have not enrolled appear here. Refresh discovery after directory sync or sign-in. To onboard an existing user again, open ');
    const link = node('a', 'Overview');
    link.href = '#overview';
    help.append(link, '.');
    direct.append(help);
  }
  onboard.disabled = !presets.length || person.disabled;
  direct.append(node('p', !presets.length ? 'Save a preset first.'
    : 'Copies the prompt and welcome suggestions once. No group assignment is saved.'), onboard);
  direct.onsubmit = event => {
    event.preventDefault();
    run(async () => {
      await api('onboarding/direct', 'POST', {uid: person.value, preset_id: defaults.value});
      await groups({api, mount, run});
      return 'Onboarding queued. The user must sign in to LibreChat to receive the chat.';
    }, onboard);
  };
  list.append(action('Refresh discovery', button => run(() => groups({api, mount, run}), button)),
    action('Add group', () => edit()), editor, direct);
  for (const preset of presets) {
    const card = node('article');
    const heading = node('div', undefined, 'line');
    heading.append(node('h2', preset.group_id), action('Edit', () => edit(preset)));
    card.append(heading, node('p', [preset.enabled ? 'Enabled' : 'Paused',
      'Priority ' + preset.priority, ...preset.platforms.map(key => platforms.get(key))].join(' · ')),
      node('pre', preset.system_prompt));
    list.append(card);
  }
  if (!presets.length) edit();
}
function connectionForm(row, context) {
  const {api, run} = context;
  const {platform, configured, status, config = {}} = row;
  const label = platforms.get(platform);
  const url = 'platforms/' + platform;
  const form = node('form');
  form.autocomplete = 'off';
  const heading = node('h2', label);
  heading.tabIndex = -1;
  form.append(heading, node('p', configured ? 'Connected · Mining ' + status : 'Not connected'));
  const fields = {};
  if (platform === 'slack') {
    fields.team_id = field(form, 'Workspace ID', config?.team_id);
    fields.user_id = field(form, 'Slack user ID', config?.user_id);
  }
  fields.channel_ids = field(form, 'Channel IDs, separated by commas or spaces',
    config?.channel_ids?.join(', '));
  const secret = field(form, platform === 'slack' ? 'User OAuth token' : 'Personal access token',
    '', 'password');
  const actions = node('div', undefined, 'actions');
  const save = node('button', configured ? 'Replace credentials' : 'Connect ' + label);
  actions.append(save);
  form.append(actions);
  form.onsubmit = event => {
    event.preventDefault();
    if (save.disabled) return;
    const values = Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, input.value.trim()]));
    if (values.channel_ids !== undefined) {
      const ids = [...new Set(values.channel_ids.split(/[\s,]+/).filter(Boolean))];
      const pattern = platform === 'mattermost' ? /^[a-z0-9]{26}$/ : /^[A-Z0-9]+$/;
      if (!ids.length || !ids.every(id => pattern.test(id))) {
        fields.channel_ids.setCustomValidity('Enter valid ' + label + ' channel IDs.');
        fields.channel_ids.oninput = () => fields.channel_ids.setCustomValidity('');
        fields.channel_ids.reportValidity();
        return;
      }
      values.channel_ids = ids;
    }
    const credentials = {token: secret.value};
    secret.value = '';
    run(async () => {
      await api(url, 'PUT', {config: values, credentials});
      await connections(context);
      return label + ' connected. Start mining here or return to LibreChat.';
    }, save);
  };
  if (configured) {
    const mine = action('Start mining', button => run(async () => {
      await api(url + '/mine', 'POST', {});
      await connections(context);
      return label + ' mining queued.';
    }, button));
    mine.disabled = ['queued', 'running'].includes(status);
    actions.append(mine, action('Disconnect', button => {
      if (!confirm('Remove your stored ' + label + ' credentials?')) return;
      run(async () => {
        await api(url, 'DELETE');
        await connections(context);
        return label + ' disconnected.';
      }, button);
    }));
  }
  return form;
}

export async function connections(context) {
  const {api, mount, run} = context;
  const [accounts, onboarding] = await Promise.all([api('platforms'), api('onboarding')]);
  mount('connections');
  const list = document.querySelector('#platforms');
  list.append(action('Refresh status', button => run(() => connections(context), button)));
  const available = accounts.filter(row => platforms.has(row.platform));
  if (!available.length) list.append(node('p', 'No messaging platforms are enabled for your account.'));
  else if (requested && !available.some(row => row.platform === requested)) {
    list.append(node('p', platforms.get(requested) + ' is unavailable for this account.'));
  }
  for (const row of available) {
    const form = row.platform === 'jabber' ? alfredCard(row.configured, context) : connectionForm(row, context);
    if (row.platform === requested) list.prepend(form);
    else list.append(form);
  }
  for (const item of onboarding) {
    const card = node('article');
    card.append(node('h2', 'Welcome to Jarvis'), node('p', 'Onboarding · ' + item.status));
    if (item.conversation_url && URL.canParse(item.conversation_url)) {
      const url = new URL(item.conversation_url);
      const webLink = url.protocol === 'http:' || url.protocol === 'https:';
      const conversation = /\/c\/[A-Za-z0-9_-]+$/.test(url.pathname);
      if (webLink && conversation && !url.username && !url.password) {
        const link = node('a', 'Open onboarding chat →');
        link.href = url.href;
        link.rel = 'noreferrer noopener';
        card.append(link);
      }
    }
    list.append(card);
  }
}

function alfredCard(configured, {api, run}) {
  const url = 'alfred/jabber/token';
  const card = node('article');
  function draw(token) {
    card.replaceChildren(node('h2', 'Jabber via Alfred'),
      node('p', 'Alfred imports chats from your device. Jarvis never signs in to your Jabber account.'),
      node('p', configured ? 'Upload token configured.' : 'No upload token configured.'));
    if (token) {
      const reveal = node('div');
      const value = field(reveal, 'Copy this upload-only token into Alfred now. It is shown only once.', token);
      value.readOnly = true;
      value.spellcheck = false;
      value.onclick = () => value.select();
      reveal.append(action('Hide token', () => reveal.remove()));
      card.append(reveal);
    }
    const actions = node('fieldset', undefined, 'actions');
    function change(revoke) {
      if (configured && !confirm(revoke ? 'Revoke this token and stop future uploads?' :
        'Replace the current token? Alfred will need the new token to upload chats.')) return;
      run(async () => {
        const result = await api(url, revoke ? 'DELETE' : 'POST');
        configured = !revoke;
        draw(result?.token);
        return revoke ? 'Upload token revoked.' : 'Upload token created. Copy it before leaving this page.';
      }, actions);
    }
    actions.append(action(configured ? 'Replace upload token' : 'Create upload token', () => change(false)));
    if (configured) actions.append(action('Revoke token', () => change(true)));
    card.append(actions);
  }
  draw();
  return card;
}

const services = {
  jabber: {name: 'Cisco Jabber', fields: {jid: 'Service Jabber ID without resource', host: 'Approved XMPP hostname'}},
  slack: {name: 'Slack', fields: {team_id: 'Workspace ID', user_id: 'Jarvis service user ID'}},
  mattermost: {name: 'Mattermost', fields: {base_url: 'Approved Mattermost server URL', user_id: 'Jarvis service user ID'}}
};

export async function serviceSettings(panel, {api, run}) {
  panel.replaceChildren(node('h2', 'Messaging services'),
    node('p', 'Connect dedicated Jarvis accounts that use the same identity provider as Jarvis. Replies in linked onboarding channels continue the onboarding chat. Each eligible member gets separate history per channel. Inviting Jarvis enables routing only. Personal imports require a separate connection.'));
  for (const [platform, service] of Object.entries(services)) {
    const details = node('details', undefined, 'service');
    const summary = node('summary', service.name);
    const content = node('div');
    const retry = action('Load ' + service.name + ' settings', button => run(load, button));
    async function load() {
      const config = await api('settings/' + platform);
      summary.textContent = service.name + ' · ' + (!config.configured ? 'Not configured' :
        !config.enabled ? 'Disabled' : config.receive_enabled ? 'Receiving enabled' : 'Receiving off');
      content.replaceChildren(serviceForm(platform, service, config, {api, run, load}));
      if (config.configured && config.enabled) {
        content.append(onboardForm(platform, service, config, {api, run}));
      }
    }
    content.append(retry);
    details.append(summary, content);
    panel.append(details);
    await run(load, retry);
    if (!panel.isConnected) return;
    if (content.contains(retry)) {
      summary.textContent = service.name + ' · Could not load settings';
      details.open = true;
    }
  }
}

function serviceForm(platform, service, config, {api, run, load}) {
  const url = 'settings/' + platform;
  const form = node('form');
  const jabber = platform === 'jabber';
  const identity = Object.entries(service.fields).map(([key, label]) =>
    [key, field(form, label, config[key] || '', key === 'base_url' ? 'url' : 'text')]);
  const secret = field(form, jabber ? 'Service account password' : 'Service account token', '', 'password');
  function requireSecret() {
    secret.required = !config.configured || identity.some(([key, input]) => input.value.trim() !== config[key]);
    secret.placeholder = secret.required ? 'Required' : 'Leave blank to keep the saved credential';
  }
  for (const [, input] of identity) input.oninput = requireSecret;
  requireSecret();
  const enabled = toggle(form, 'Enable the ' + service.name + ' service', config.enabled === true);
  const receive = toggle(form, 'Receive direct messages and invited chats', config.receive_enabled === true);
  const claim = field(form, 'Signed OIDC claim for the platform user ID (optional)', config.identity_claim || '');
  claim.required = false;
  claim.placeholder = 'Use SCIM ims';
  form.append(node('p', 'Use a stable identifier scoped to this service. Leave the claim blank to use the directory’s SCIM instant messaging identifiers.'));
  let recipients, mucDomains;
  function validateRecipients() {
    recipients.required = enabled.checked && !receive.checked;
    recipients.setCustomValidity(recipients.required && !recipients.value.split(/[,\s]+/).some(Boolean)
      ? 'Add an outbound recipient or enable receiving.' : '');
  }
  if (jabber) {
    mucDomains = field(form, 'Trusted room service domains, one per line',
      (config.muc_domains ?? []).join('\n'), 'textarea');
    mucDomains.required = false;
    mucDomains.rows = 3;
    mucDomains.spellcheck = false;
    mucDomains.setAttribute('aria-describedby', 'roomDomainHelp');
    const help = node('p', 'Enter exact domains without wildcards, URLs or room names. Removing a domain revokes access to its rooms when the connector refreshes. Clear the list to disable all room joins. Direct messages are unaffected.');
    help.id = 'roomDomainHelp';
    mucDomains.parentElement.after(help);
    recipients = field(form, 'Allowed outbound recipients, one bare Jabber ID per line',
      (config.allowed_recipients || []).join('\n'), 'textarea');
    enabled.onchange = receive.onchange = recipients.oninput = validateRecipients;
    validateRecipients();
  }
  const controls = node('fieldset', undefined, 'actions');
  controls.append(node('button', 'Save ' + service.name + ' settings'));
  form.append(controls);
  form.onsubmit = event => {
    event.preventDefault();
    if (controls.disabled) return;
    const data = {enabled: enabled.checked, receive_enabled: receive.checked,
      identity_claim: claim.value.trim()};
    for (const [key, input] of identity) data[key] = input.value.trim();
    if (jabber) {
      data.muc_domains = [...new Set(mucDomains.value.toLowerCase().split(/[,\s]+/).filter(Boolean))];
      data.allowed_recipients = [...new Set(recipients.value.split(/[,\s]+/).filter(Boolean))];
      validateRecipients();
      if (!recipients.reportValidity()) return;
    }
    if (secret.value) data[jabber ? 'password' : 'token'] = secret.value;
    secret.value = '';
    run(async () => {
      await api(url, 'PUT', data);
      await load();
      return service.name + ' settings saved.';
    }, controls);
  };
  if (config.configured) controls.append(action('Remove service account', () => {
    if (!confirm('Remove the dedicated ' + service.name + ' account and stop its integration?')) return;
    secret.value = '';
    run(async () => {
      await api(url, 'DELETE');
      await load();
      return service.name + ' service account removed.';
    }, controls);
  }));
  return form;
}

function onboardForm(platform, service, config, {api, run}) {
  const form = node('form');
  const sender = config.jid || config.user_id;
  form.append(node('h2', 'Direct onboarding message'),
    node('p', 'Send one private message using the saved ' + service.name + ' account ' + sender + '.'));
  const recipient = field(form, platform === 'jabber' ? 'Recipient bare Jabber ID' : 'Recipient platform user ID');
  recipient.maxLength = 512;
  const message = field(form, 'Onboarding message', '', 'textarea');
  message.maxLength = 4000;
  const send = node('button', 'Send onboarding message');
  const result = node('p');
  result.setAttribute('role', 'status');
  form.append(send, result);
  form.onsubmit = event => {
    event.preventDefault();
    const data = {recipient: recipient.value.trim(), text: message.value.trim()};
    if (send.disabled) return;
    if (!data.recipient || !data.text) {
      result.textContent = 'Enter a recipient and a message.';
      return;
    }
    if (!confirm('Send this direct message from ' + sender + ' to ' + data.recipient + ' on ' + service.name + '?')) return;
    recipient.readOnly = message.readOnly = true;
    result.textContent = 'Submitting…';
    run(async () => {
      try {
        await api('settings/' + platform + '/onboard', 'POST', data);
        form.reset();
        result.textContent = 'Request accepted. Delivery is unconfirmed.';
      } catch (error) {
        result.textContent = 'Could not confirm acceptance. Check the conversation before sending again.';
        if (error.status === 401) throw error;
      } finally {
        recipient.readOnly = message.readOnly = false;
      }
    }, send);
  };
  return form;
}
