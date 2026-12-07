/* Scout dashboard.
   No framework and no build step: the install stays one command and the page is
   readable by anyone who opens it. Hash routing, three views, one fetch helper. */

const $ = (sel, root = document) => root.querySelector(sel);
const view = $('#view');

const CORE = new Set([
  'legal_name', 'trading_name', 'website', 'registration_number',
  'headquarters_location', 'industry', 'products_services',
  'employee_count', 'revenue',
]);

const CONTACT = new Set(['contact_email', 'contact_phone']);

/* ------------------------------------------------------------------ helpers */

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail || detail; } catch { /* keep */ }
    throw new Error(detail);
  }
  return response.json();
}

/* Always dollars, never cents. Two units in one column is what makes a table of costs
   hard to read: "3.4c" beside "$1.97" asks the reader to convert before they can tell
   which is bigger. One unit, and more decimals when the number is small. */
const money = (usd) => {
  if (usd == null) return '-';
  const n = Number(usd);
  const size = Math.abs(n);
  if (size === 0) return '$0.00';
  return '$' + n.toFixed(size >= 1 ? 2 : size >= 0.1 ? 3 : 4);
};
const secs = (n) => (n == null ? '-' : Math.round(n) + 's');
const pct = (n) => (n == null ? '-' : Math.round(n * 100) + '%');

function when(iso) {
  if (!iso) return '-';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '-';
  return d.toLocaleString(undefined, {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false,
  });
}

function clip(text, limit) {
  const t = String(text ?? '').trim();
  if (t.length <= limit) return t;
  const cut = t.slice(0, limit);
  const space = cut.lastIndexOf(' ');
  return (space > limit * 0.6 ? cut.slice(0, space) : cut).replace(/[,;:.]$/, '') + '…';
}

const statusMark = (s) => `<span class="status status-${esc(s)}">${esc(s)}</span>`;

function host(url) {
  try { return new URL(url).host.replace(/^www\./, ''); } catch { return url; }
}

/* A source is shown by host and opened by URL.

   These two were conflated, and because a profile cell carries hosts rather than
   URLs -- the host is what corroboration is counted on -- every source link in the
   profile pointed at a relative path. Clicking "precisionfabricated.com" asked the
   dashboard for /precisionfabricated.com and got its 404. A bare host is still
   linkable, to the site rather than the page, so it is never left dead. */
function sourceList(urls, pageUrls) {
  const shown = [...new Set(urls || [])].slice(0, 4);
  if (!shown.length) return '';
  const pages = pageUrls || [];
  const linkFor = (h) => {
    if (/^https?:\/\//.test(h)) return h;
    const page = pages.find((u) => host(u) === h);
    return page || `https://${h}`;
  };
  return `<div class="sources">${shown.map((h) =>
    `<a href="${esc(linkFor(h))}" target="_blank" rel="noreferrer">${esc(host(h))}</a>`
  ).join(' · ')}</div>`;
}

/* -------------------------------------------------------------------- shell */

/* Resolved the first time the server says whether it has a key.

   The form used to read document.body.dataset.key, which the masthead sets when
   /api/health answers. Loading #/new directly renders the form before that, so the
   attribute was absent, "no key" was false, and Start was live on a server that
   could not run anything. Unknown is treated as not-yet-allowed and the gate is
   applied when the answer arrives. */
let announceHealth;
const firstHealth = new Promise((resolve) => { announceHealth = resolve; });

/* Resetting asks in the footer rather than in a browser dialog, like deleting from
   the archive does, and it says what will go before it goes. The counters are real
   row counts, so there is no counter to zero on its own: clearing them means
   deleting the runs, and the question has to say so. */
function paintReset(totals) {
  const slot = $('#colophon-reset');
  if (!slot) return;
  if (!totals.runs) { slot.innerHTML = ''; return; }

  slot.innerHTML = `<button type="button" class="link-button"
    id="reset-totals">Reset</button>`;
  $('#reset-totals').addEventListener('click', () => {
    const runs = `${totals.runs} run${totals.runs === 1 ? '' : 's'}`;
    slot.innerHTML = `
      <span class="colophon-confirm">
        <span>Delete ${runs} and the ${totals.findings} findings under
          ${totals.runs === 1 ? 'it' : 'them'}? This cannot be undone.</span>
        <button type="button" class="link-button alert" id="reset-yes">Yes,
          delete everything</button>
        <button type="button" class="link-button" id="reset-no">Keep it</button>
      </span>`;
    $('#reset-no').addEventListener('click', () => paintReset(totals));
    $('#reset-yes').addEventListener('click', async () => {
      $('#reset-yes').disabled = true;
      try {
        await api('/api/totals/reset', { method: 'POST' });
      } catch (err) {
        slot.innerHTML = `<span class="colophon-confirm"><span class="alert">${
          esc(err.message)}</span></span>`;
        return;
      }
      await paintMasthead();
      // The archive and the run list are both now empty, so whatever is open is
      // showing rows that have gone.
      route();
    });
  });
}

async function paintMasthead() {
  try {
    const [health, totals] = await Promise.all([
      api('/api/health'), api('/api/totals'),
    ]);
    $('#masthead-meta').innerHTML =
      `<button class="link-button" id="open-settings" title="Change the model or the
        API key">${esc(health.model)} · ${esc(health.engine)} ·
        ${esc(health.depth)}</button><br>` +
      `${totals.runs} runs · ${totals.findings} findings · ${money(totals.spend_usd)} spent`;
    $('#colophon-db').textContent = health.database;
    paintReset(totals);
    document.body.dataset.key = health.api_key ? 'yes' : 'no';
    $('#open-settings').addEventListener('click', openSettings);
    announceHealth(health);
  } catch {
    $('#masthead-meta').textContent = 'server unreachable';
    // Unreachable is not "has a key": leave the form shut rather than letting
    // somebody press Start against a server that is not answering.
    announceHealth({ api_key: false });
  }
}

/* ------------------------------------------------------------- settings */

/* The model and the key were environment variables, which is the right answer for
   one person on their own machine and the wrong one for anybody being shown the
   tool. Both live behind the line in the masthead that already names them, because
   that line is where someone looks when they want to know what they are about to
   spend. */
async function openSettings() {
  let state;
  try {
    state = await api('/api/settings');
  } catch (err) {
    alert(err.message);
    return;
  }
  const cheapest = state.models[0];
  const dialog = document.createElement('dialog');
  dialog.className = 'sheet';
  dialog.innerHTML = `
    <form method="dialog" class="form sheet-form" id="settings-form">
      <h2 class="sheet-title">Model and API key</h2>

      <div class="field">
        <label for="set-model">Model</label>
        <select id="set-model">
          ${state.models.map((m) => `
            <option value="${esc(m.id)}" ${m.current ? 'selected' : ''}>
              ${esc(m.id)}: $${m.input_per_mtok.toFixed(2)} in / $${
                m.output_per_mtok.toFixed(2)} out per million tokens
            </option>`).join('')}
        </select>
        <div class="hint" id="model-hint"></div>
      </div>

      <div class="field">
        <label for="set-key">Anthropic API key</label>
        <input type="password" id="set-key" autocomplete="off" spellcheck="false"
          placeholder="${state.has_key
            ? esc(state.api_key) + ' in use. Type a new one to replace it.'
            : 'sk-ant-…'}">
        <div class="hint">Saved to the <code>.env</code> file, so the command line
          uses it too. After saving, only the last four characters are shown.
          ${state.has_key ? 'Leave it empty to keep the current key.' : ''}</div>
      </div>

      <div id="settings-error"></div>
      <div class="sheet-actions">
        <button type="button" class="quiet" id="settings-cancel">Cancel</button>
        <button type="submit" id="settings-save">Save</button>
      </div>
    </form>`;
  document.body.append(dialog);

  const select = $('#set-model', dialog);
  const hint = $('#model-hint', dialog);
  const describe = () => {
    const chosen = state.models.find((m) => m.id === select.value);
    if (!chosen) { hint.textContent = ''; return; }
    if (chosen.relative_cost <= 1) {
      hint.innerHTML = `The cheapest of these, and what every cost figure in this
        tool was measured on. A company comes to a few cents.`;
      return;
    }
    // Said in multiples rather than in cents: what a company costs depends on how
    // much reading it needs, and an invented per-company figure would be worse than
    // none at all.
    hint.innerHTML = `<strong>About ${chosen.relative_cost}× the token cost of
      ${esc(cheapest.id)}.</strong> A stronger model reads awkward pages and holds a
      longer line of reasoning better, which is worth paying for on a hard company
      and wasted on an easy one. Scout's published cost figures were measured on
      ${esc(cheapest.id)}, so expect them to rise by roughly that multiple.`;
  };
  select.addEventListener('change', describe);
  describe();

  const close = () => { dialog.close(); dialog.remove(); };
  $('#settings-cancel', dialog).addEventListener('click', close);
  dialog.addEventListener('cancel', close);

  $('#settings-form', dialog).addEventListener('submit', async (e) => {
    e.preventDefault();
    const save = $('#settings-save', dialog);
    const error = $('#settings-error', dialog);
    error.innerHTML = '';
    const key = $('#set-key', dialog).value.trim();
    const body = {};
    if (select.value !== state.model) body.model = select.value;
    if (key) body.api_key = key;
    if (!Object.keys(body).length) { close(); return; }

    save.disabled = true;
    save.textContent = 'Saving…';
    try {
      await api('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } catch (err) {
      error.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
      save.disabled = false;
      save.textContent = 'Save';
      return;
    }
    close();
    await paintMasthead();
    applyKeyGate();
  });

  dialog.showModal();
}

function markNav(name) {
  document.querySelectorAll('[data-nav]').forEach((a) => {
    if (a.dataset.nav === name) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
}

/* --------------------------------------------------------------- runs index */

/* Selection lives here rather than in the DOM so that a redraw -- which happens on
   every action -- does not silently drop what you had picked. */
let selected = new Set();
/* Whether the delete question is on screen. Cleared by every other action, so an armed
   Delete cannot survive a change of selection or of page. */
let confirming = false;

function runsTable(runs, { archived }) {
  return `
    <table class="selectable">
      <thead><tr>
        <th class="col-pick"><input type="checkbox" id="pick-all"
          aria-label="Select every run"></th>
        <th>Run</th><th class="col-objectives">Objectives</th>
        <th class="num">Companies</th><th class="num">Cost</th>
        <th class="num">${archived ? 'Archived' : 'Started'}</th>
        <th class="right">Status</th>
      </tr></thead>
      <tbody>${runs.map((r) => `
        <tr data-id="${r.id}" class="${selected.has(r.id) ? 'picked' : ''}">
          <td class="col-pick"><input type="checkbox" data-pick="${r.id}"
            ${selected.has(r.id) ? 'checked' : ''}
            aria-label="Select ${esc(r.label || 'run ' + r.id)}"></td>
          <td><a href="#/runs/${r.id}">${esc(r.label || 'Run ' + r.id)}</a>
            <div class="tag">#${r.id} · ${esc(r.model || '')}</div></td>
          <td class="cell-objectives">${r.objectives
            ? `<span class="clamp">${esc(clip(r.objectives, 96))}</span>`
            : '<span class="profile-empty">none</span>'}</td>
          <td class="num">${r.companies_done}/${r.companies}${
            r.companies_failed ? ` <span class="status-failed">(${r.companies_failed} failed)</span>` : ''
          }</td>
          <td class="num cell-cost">${money(r.cost_usd)}</td>
          <td class="num">${when(archived ? r.archived_at : r.created_at)}</td>
          <td class="right">${statusMark(r.status)}</td>
        </tr>`).join('')}
      </tbody>
    </table>`;
}

/* The action bar only exists once something is picked: an always-present Delete
   button beside a list of work that cost money is an invitation to a bad afternoon. */
function actionBar({ archived }) {
  const n = selected.size;
  if (!n) return '';
  const what = `${n} run${n === 1 ? '' : 's'}`;

  /* Confirming happens here rather than in a browser dialog. A native confirm() is a
     grey box that announces itself as coming from localhost, and the question belongs
     in the place that was clicked. */
  if (archived && confirming) {
    return `
      <div class="actions actions-confirm" id="actions">
        <span class="actions-count">Delete ${what} and everything recorded under
          ${n === 1 ? 'it' : 'them'}? This cannot be undone.</span>
        <button type="button" class="danger" data-act="delete-confirm">Yes, delete
          ${what}</button>
        <button type="button" class="quiet" data-act="cancel">Keep ${
          n === 1 ? 'it' : 'them'}</button>
        <div id="actions-error"></div>
      </div>`;
  }

  return `
    <div class="actions" id="actions">
      <span class="actions-count">${what} selected</span>
      ${archived ? `
        <button type="button" class="quiet" data-act="restore">Put back in Runs</button>
        <button type="button" class="danger" data-act="delete">Delete ${what}</button>`
      : `
        <button type="button" class="quiet" data-act="archive">Archive ${what}</button>`}
      <button type="button" class="link-button" data-act="clear">Clear selection</button>
      <div id="actions-error"></div>
    </div>`;
}

async function act(path, ids) {
  const bar = $('#actions-error');
  try {
    await api(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ run_ids: [...ids] }),
    });
    selected = new Set();
    confirming = false;
    return true;
  } catch (err) {
    if (bar) bar.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
    return false;
  }
}

function wireSelection(mode, repaint) {
  const all = $('#pick-all');
  if (all) {
    // Some-but-not-all has its own state. Showing it as unchecked invites a click
    // that clears a careful selection instead of completing it.
    const boxes = document.querySelectorAll('[data-pick]');
    all.checked = selected.size > 0 && selected.size === boxes.length;
    all.indeterminate = selected.size > 0 && selected.size < boxes.length;
    all.addEventListener('change', () => {
      if (all.checked) {
        [...boxes].forEach((b) => selected.add(Number(b.dataset.pick)));
      } else {
        selected = new Set();
      }
      repaint();
    });
  }
  document.querySelectorAll('[data-pick]').forEach((box) => {
    box.addEventListener('change', () => {
      const id = Number(box.dataset.pick);
      if (box.checked) selected.add(id); else selected.delete(id);
      repaint();
    });
  });
  const actions = $('#actions');
  if (!actions) return;
  actions.addEventListener('click', async (e) => {
    const action = e.target.dataset?.act;
    if (!action) return;
    if (action === 'clear') { selected = new Set(); confirming = false; repaint(); return; }
    if (action === 'cancel') { confirming = false; repaint(); return; }
    // Asks in the bar, then acts on the second click: two clicks in one place, rather
    // than one click and a dialog from the browser.
    if (action === 'delete') { confirming = true; repaint(); return; }

    const path = action === 'delete-confirm' ? '/api/runs/delete' : `/api/runs/${action}`;
    if (await act(path, selected)) { repaint(); paintMasthead(); }
  });
}

async function runsView() { await paintList({ archived: false }); }
async function archiveView() { await paintList({ archived: true }); }

async function paintList({ archived }) {
  markNav(archived ? 'archive' : 'runs');
  closeLive();
  const runs = await api(`/api/runs${archived ? '?archived=true' : ''}`);
  const repaint = () => paintList({ archived });

  if (!runs.length) {
    view.innerHTML = archived ? `
      <div class="page-head"><h1>Archive</h1></div>
      <p class="empty">Nothing archived. Archived runs are kept in full and can be
      put back at any time. This is the only place a run can be deleted for good.</p>`
    : `
      <div class="page-head"><h1>Runs</h1></div>
      <p class="empty">Nothing researched yet. Start a run and it will appear here,
      with every claim it made and the page that claim came from.</p>
      <p><a href="#/new"><button>Start a run</button></a></p>`;
    return;
  }

  view.innerHTML = `
    <div class="page-head">
      <h1>${archived ? 'Archive' : 'Runs'}</h1>
      ${archived ? '' : '<a class="page-head-aside" href="#/archive">Archive</a>'}
    </div>
    ${archived ? `<p class="note">Archived runs are kept in full. Put one back at any
      time. Deleting cannot be undone.</p>` : ''}
    ${actionBar({ archived })}
    ${runsTable(runs, { archived })}`;
  wireSelection(archived ? 'archive' : 'runs', repaint);
}

/* --------------------------------------------------------------- run detail */

let liveSource = null;

function closeLive() {
  if (liveSource) { liveSource.close(); liveSource = null; }
  stopViewer();
}

async function runView(id) {
  markNav('runs');
  const run = await api(`/api/runs/${id}`);
  paintRun(run);
  if (run.status === 'running' || run.status === 'pending') {
    closeLive();
    liveSource = new EventSource(`/api/runs/${id}/events`);
    liveSource.onmessage = (e) => {
      try { paintRun(JSON.parse(e.data)); } catch { /* ignore a partial frame */ }
    };
    liveSource.addEventListener('end', () => { closeLive(); paintMasthead(); });
  }
}

/* Downloads, as four plain links rather than a menu that has to be opened.

   Each format exists for a different reader, so the label says who it is for: a
   dropdown would hide that and cost a click to find out. The server builds the
   file, so these are ordinary links and work with right-click, save-as and
   middle-click like any other. */
const EXPORT_FORMATS = [
  ['xlsx', 'Excel', 'profile, people, evidence and sources, on six sheets'],
  ['csv', 'CSV', 'one row per company, fixed columns, for a CRM'],
  ['json', 'JSON', 'everything, nested, with every quote'],
  ['md', 'Markdown', 'the dossier as a document to send'],
];

function exportBar(runId) {
  return `
    <div class="exports">
      <div class="minor-label">Download this run</div>
      <div class="export-links">
        ${EXPORT_FORMATS.map(([fmt, label, why]) => `
          <a class="export-link" href="/api/runs/${runId}/export.${fmt}" download>
            <span class="export-fmt">${label}</span>
            <span class="export-why">${why}</span>
          </a>`).join('')}
      </div>
    </div>`;
}

/* The run page's live line. The sentence is written by the server (api/narrate.py)
   so the trace and this panel cannot drift apart; all the page decides is how loud
   it is. "browser" is the loud one: it is the step where a window the operator did
   not open appears on their screen, and it needs to be attributable on sight. */
function activityPanel(run) {
  const a = run.activity;
  if (!a) return '';
  const where = [
    a.domain,
    a.working_on ? `researching ${esc(a.working_on)}` : null,
  ].filter(Boolean).map(esc).join(' · ');
  return `
    <div class="activity" data-kind="${esc(a.kind)}">
      <span class="activity-pulse"></span>
      <div class="activity-text">
        <div class="activity-line">${esc(a.text)}</div>
        ${where ? `<div class="activity-where">${where}</div>` : ''}
      </div>
    </div>`;
}

/* Said once, in advance, on every page that can start or show a run. The confusing
   thing about Scout is not that it is slow, it is that a Chrome window appears
   mid-run and nothing on screen claims it. */
const browserNote = (live) => `
  <p class="note browser-note">When a page needs one, Scout uses a headless browser on
  your computer.${live
    ? ' The line above shows which page it is on.'
    : ''}</p>`;

/* "Scout is using a browser — click to watch".

   The browser runs offscreen, so this is how it stays watchable: the picture is the
   screenshot the run just took, in the page already open, shown only when asked for.
   Polled rather than streamed, because a step is about a second long and a new image
   every second is indistinguishable from a video at a fraction of the work. */
let viewerTimer = null;

function stopViewer() {
  if (viewerTimer) { clearInterval(viewerTimer); viewerTimer = null; }
}

function browserViewer(run) {
  const a = run.activity;
  if (!a || !a.has_view) return '';
  const open = viewerTimer !== null;
  return `
    <div class="viewer ${open ? 'viewer-open' : ''}">
      <div class="viewer-bar">
        <span class="viewer-label">Scout is reading a page in Chrome</span>
        ${a.page_url ? `<a class="viewer-url" href="${esc(a.page_url)}"
          target="_blank" rel="noreferrer">${esc(a.page_url)}</a>` : ''}
        <button class="quiet" id="watch-toggle">${open ? 'Hide' : 'Watch it'}</button>
      </div>
      ${open ? `<img class="viewer-shot" alt="the page Scout is reading"
        src="/api/company-runs/${a.company_run_id}/screenshot?t=${Date.now()}">` : ''}
    </div>`;
}

function wireViewer(run) {
  const toggle = $('#watch-toggle');
  if (!toggle) return;
  toggle.addEventListener('click', () => {
    if (viewerTimer) {
      stopViewer();
    } else {
      // Set before the first repaint so the panel knows it is open.
      viewerTimer = setInterval(() => {
        const img = $('.viewer-shot');
        const id = run.activity?.company_run_id;
        if (img && id) img.src = `/api/company-runs/${id}/screenshot?t=${Date.now()}`;
      }, 1200);
    }
    paintRun(run);
  });
}

function paintRun(run) {
  const live = run.status === 'running' || run.status === 'pending';
  const done = run.companies.filter((c) => c.status === 'done');
  const spend = run.companies.reduce((a, c) => a + (c.cost_usd || 0), 0);
  view.innerHTML = `
    <div class="breadcrumb"><a href="#/">Runs</a> / ${esc(run.label || 'Run ' + run.id)}</div>
    <div class="page-head">
      <h1>${live ? '<span class="live"></span>' : ''}${esc(run.label || 'Run ' + run.id)}</h1>
      <div class="domain">#${run.id} · ${esc(run.model)} · ${esc(run.engine)} engine</div>
    </div>
    ${run.objectives ? `<p class="lede">${esc(run.objectives)}</p>` : ''}
    ${live ? activityPanel(run) + browserViewer(run)
      + (run.engine === 'fetch' ? '' : browserNote(true)) : ''}
    <dl class="stats stats-row">
      <div><dt>Companies</dt>
        <dd>${done.length}<small> / ${run.companies.length}</small></dd></div>
      <div><dt>Spent</dt><dd>${money(spend)}</dd></div>
      <div><dt>Per company</dt>
        <dd>${done.length ? money(spend / done.length) : '-'}</dd></div>
      <div><dt>Status</dt><dd>${statusMark(run.status)}</dd></div>
    </dl>
    ${run.icp ? `<h2 class="section">Ideal customer</h2>
      <table><tbody>${Object.entries(run.icp).map(([k, v]) =>
        `<tr><td style="width:12rem">${esc(k)}</td><td>${esc(v)}</td></tr>`).join('')}
      </tbody></table>` : ''}
    <h2 class="section">Companies</h2>
    <table>
      <thead><tr>
        <th>Company</th><th class="num">Facts</th><th class="num">People</th>
        <th class="num">Fit</th><th class="num">Time</th><th class="num">Cost</th>
        <th class="right">Status</th>
      </tr></thead>
      <tbody>${run.companies.map((c) => `
        <tr class="row-link" data-href="#/companies/${c.id}">
          <td>${esc(c.name || c.domain)}<div class="tag">${esc(c.domain)}</div>
            ${c.status === 'running' && c.activity && run.companies.length > 1 ? `
              <div class="row-activity" data-kind="${esc(c.activity.kind)}">
                ${esc(c.activity.text)}
                <span class="tag">step ${c.steps}</span>
              </div>` : ''}</td>
          <td class="num">${c.facts}</td>
          <td class="num">${c.people}</td>
          <td class="num">${c.score != null ? Math.round(c.score) : '-'}</td>
          <td class="num">${secs(c.duration_s)}</td>
          <td class="num cell-cost">${money(c.cost_usd)}</td>
          <td class="right">${statusMark(c.status)}${
            c.error ? `<div class="tag">${esc(clip(c.error, 48))}</div>` : ''}</td>
        </tr>`).join('')}
      </tbody>
    </table>
    ${run.companies.some((c) => c.status === 'done') ? exportBar(run.id) : ''}`;
  wireRows();
  wireViewer(run);
}

/* ----------------------------------------------------------- company detail */

async function companyView(id) {
  markNav('runs');
  closeLive();
  const c = await api(`/api/company-runs/${id}`);
  const tab = (location.hash.split('?t=')[1]) || 'profile';
  const named = (field) => c.profile.find((f) => f.field === field && f.filled)?.value;
  // A domain is how you reached the company, not what it is called: the entity behind
  // a consumer brand is often a holding company with an unrelated name, and showing the
  // domain as the title hides the more useful fact. The recorded value often carries a
  // caveat -- "Northgate (site header reads 'NORTH GATE')" -- which belongs in the
  // profile row rather than in the heading.
  // A recorded value often carries its caveat with it -- "Northgate (site header
  // reads 'NORTH GATE')", "Acme Ltd; website brand ACME" -- and the caveat belongs
  // in the profile row, not in the heading. Cut at the first bracket, semicolon or
  // dash so the title ends on a name rather than halfway through an aside.
  const headline = (v) => clip(
    String(v).split(/\s*[(\[;]|\s+[—–-]\s+/)[0].trim(), 48);
  const title = headline(
    named('trading_name') || named('legal_name') || c.name || c.domain,
  ) || c.domain;
  view.innerHTML = `
    <div class="breadcrumb">
      <a href="#/">Runs</a> / <a href="#/runs/${c.run_id}">Run ${c.run_id}</a> /
      ${esc(c.domain)}
    </div>
    <div class="page-head">
      <h1>${esc(title)}</h1>
      <div class="domain">
        <a href="https://${esc(c.domain)}" target="_blank" rel="noreferrer">${esc(c.domain)}</a>
      </div>
    </div>
    ${c.error ? `<div class="notice bad">${esc(c.error)}</div>` : ''}
    <div class="dossier-head">
      <div class="dossier-summary">
        ${c.summary ? `<p class="lede">${esc(c.summary)}</p>`
          : '<p class="empty">No summary was written for this company.</p>'}
      </div>
      <dl class="stats">
        <div><dt>Core coverage${hint(COVERAGE_HINT)}</dt>
          <dd>${pct(c.coverage)}</dd></div>
        <div><dt>People</dt><dd>${c.people.length}</dd></div>
        <div><dt>Time</dt><dd>${secs(c.duration_s)}</dd></div>
        <div><dt>Cost</dt><dd>${money(c.cost_usd)}</dd></div>
      </dl>
    </div>
    <div class="tabs" id="tabs" role="tablist">
      <button role="tab" data-tab="profile">Profile</button>
      <button role="tab" data-tab="people">People</button>
      <button role="tab" data-tab="evidence">Evidence</button>
      <button role="tab" data-tab="trace">Trace</button>
    </div>
    <div id="panel" role="tabpanel"></div>`;

  const tabs = $('#tabs');
  tabs.addEventListener('click', (e) => {
    const name = e.target.dataset?.tab;
    if (name) showTab(c, name);
  });
  showTab(c, tab);
}

function showTab(c, name) {
  document.querySelectorAll('#tabs button').forEach((b) =>
    b.setAttribute('aria-selected', String(b.dataset.tab === name)));
  history.replaceState(null, '', `#/companies/${c.id}?t=${name}`);
  const panel = $('#panel');
  if (name === 'profile') panel.innerHTML = profilePanel(c);
  else if (name === 'people') panel.innerHTML = peoplePanel(c);
  else if (name === 'evidence') { panel.innerHTML = evidencePanel(c); wireVerify(c); }
  else { panel.innerHTML = '<p class="empty">Loading the trace…</p>'; tracePanel(c, panel); }
}

/* Re-checking reopens every cited page, so it takes as long as the pages take.
   The button reports that it is working and then repaints with the real result,
   rather than leaving the page looking broken while a browser works offscreen. */
function wireVerify(c) {
  const button = $('#verify-now');
  if (!button) return;
  button.addEventListener('click', async () => {
    button.disabled = true;
    button.textContent = 'Reopening every page…';
    try {
      await api(`/api/runs/${c.run_id}/verify`, { method: 'POST' });
    } catch (err) {
      button.disabled = false;
      button.textContent = 'Re-check every source';
      alert(err.message);
      return;
    }
    const poll = setInterval(async () => {
      const state = await api(`/api/runs/${c.run_id}/verify`);
      if (state.running) return;
      clearInterval(poll);
      const fresh = await api(`/api/company-runs/${c.id}`);
      showTab(fresh, 'evidence');
    }, 1500);
  });
}

function profilePanel(c) {
  const rows = c.profile.map((f) => {
    const core = CORE.has(f.field) || CONTACT.has(f.field);
    if (!f.filled && !core) return '';
    const value = !f.filled
      ? '<span class="profile-empty">not established</span>'
      : (f.values && f.values.length > 1
        ? `<ul>${f.values.map((v) => `<li>${esc(v)}</li>`).join('')}</ul>`
        : esc(f.value));
    const aside = f.filled
      ? `${f.unread ? UNREAD_FLAG + '<br>' : ''}` +
        `${f.corroborated ? '<span class="mark-corroborated">corroborated</span><br>' : ''}` +
        `${esc(f.tier_label)} · ${f.sources.length} source${f.sources.length === 1 ? '' : 's'}`
      : '';
    // A multi-line list is a different shape from a single value and is laid out
    // as one: the label belongs beside the first item, not beside the middle.
    const tall = (f.values && f.values.length > 1) || (f.alternates?.length > 2);
    return `
      <div class="profile-row ${core ? 'core' : ''} ${tall ? 'tall' : ''}">
        <div class="profile-field">${esc(f.field)}</div>
        <div class="profile-value">${value}${sourceList(f.sources, f.source_urls)}</div>
        <div class="profile-aside">${aside}</div>
      </div>`;
  }).join('');

  const q = c.qualification;
  const verdict = q ? `
    <h2 class="section">Fit against the ideal customer</h2>
    <div class="verdict">
      <span class="verdict-tier tier-${esc(q.tier)}">${esc(q.tier)}</span>
      <span class="verdict-score">${Math.round(q.score)}<small>/100</small></span>
    </div>
    <p style="max-width:var(--measure);font-size:0.9rem">${esc(q.rationale || '')}</p>
    <div class="criteria">
      ${q.matched?.length ? `<div><div class="minor-label">Matched</div>
        <ul>${q.matched.map((m) => `<li>${esc(m)}</li>`).join('')}</ul></div>` : ''}
      ${q.missed?.length ? `<div><div class="minor-label">Missed</div>
        <ul>${q.missed.map((m) => `<li>${esc(m)}</li>`).join('')}</ul></div>` : ''}
    </div>` : `
    <h2 class="section">Fit against the ideal customer</h2>
    <p class="empty">No ideal customer was given for this run, so nothing was scored.</p>`;

  const conflicts = c.assessment.conflicts?.length ? `
    <h2 class="section">Sources disagree</h2>
    ${c.assessment.conflicts.map((cf) => `
      <div class="branch">
        <div class="branch-name">${esc(cf.field)}</div>
        ${cf.values.map((v) => `<div class="branch-question">${esc(v.value)}
          <span class="tag">${esc(v.sources.join(', '))}</span></div>`).join('')}
      </div>`).join('')}` : '';

  const extras = c.extras.length ? `
    <h2 class="section">Outside the schema</h2>
    <p class="note">Recorded, but matching no column. Kept so a gap in the
    vocabulary is visible rather than silent.</p>
    <table><tbody>${c.extras.map((e) => `
      <tr><td style="width:14rem"><span class="profile-field">${esc(e.field)}</span></td>
      <td>${esc(clip(e.value, 200))}</td></tr>`).join('')}</tbody></table>` : '';

  return `<div class="profile">${rows}</div>
    ${c.missing.length ? `<p class="sources" style="margin-top:0.9rem">
      Not established: ${c.missing.map(esc).join(', ')}</p>` : ''}
    ${verdict}${conflicts}${extras}
    ${branchPanel(c)}
    ${exportBar(c.run_id)}`;
}

function branchPanel(c) {
  if (!c.branches.length) return '';
  return `<h2 class="section">How it was researched</h2>
    ${c.branches.map((b) => `
      <div class="branch">
        <div class="branch-head">
          <span class="branch-name">${esc(b.name)}</span>
          <span class="tag">${money(b.cost_usd)} · ${secs(b.duration_s)} ·
            ${b.web_searches} search${b.web_searches === 1 ? '' : 'es'}</span>
          ${statusMark(b.status)}
        </div>
        ${b.question ? `<div class="branch-question">${esc(b.question)}</div>` : ''}
        ${b.summary ? `<div class="branch-summary">${esc(b.summary)}</div>` : ''}
        ${b.error ? `<div class="branch-question status-failed">${esc(b.error)}</div>` : ''}
      </div>`).join('')}`;
}

/* How confident to be in a source, in one word and one colour. Tiers 1 and 2 are a
   filing or the company itself; 3 and 4 are everyone else, and get the amber flag --
   usable, worth having, and not to be read as though a register had said it. */
const TIER_NOTE = {
  1: ['sound', 'from a statutory register'],
  2: ['sound', 'published by the company itself'],
  3: ['check', 'from a third party, not confirmed'],
  4: ['check', 'from a directory, often copied'],
};

/* The one flag that overrides everything else on the row. A citation to a page
   nobody opened is not a weaker version of a good source, it is a different kind of
   claim: the tier describes a page, and this says whether anyone read it. Shown
   first and in the alert colour, because a register citation nobody opened looks
   like the strongest row in the dossier and is the weakest. */
const UNREAD_FLAG =
  '<span class="flag flag-unread" title="Not opened during the run. The claim came ' +
  'from a search result, and the page may not load.">page not opened</span>';

/* Corroboration is still counted, still badges the rows it applies to, and is still
   what finds conflicts. It is not a headline number: it measures how many facts are
   published in two places, which for a small private company is almost none, and it
   was read as a score out of everything. A real run showed 2 of 46 while every one
   of the other 44 had a page behind it. */
const COVERAGE_HINT = "How much of the basic company profile got filled in.";

/* A written bubble rather than the browser's own tooltip. A `title` waits about a
   second, shows nothing at all when the dot is clicked, and cannot be styled, so on
   the dark dossier it read as a blank blob. This shows on hover and on keyboard
   focus, and the text is in the page where a screen reader can reach it. */
const hint = (text) => `
  <span class="hint">
    <button type="button" class="hint-dot" aria-label="What core coverage means"
      aria-expanded="false">i</button>
    <span class="hint-bubble" role="tooltip">${esc(text)}</span>
  </span>`;

function tierFlag(tier, { corroborated, unread } = {}) {
  if (unread) return UNREAD_FLAG;
  if (corroborated) {
    return '<span class="flag flag-ok" title="Two independent sources agree">corroborated</span>';
  }
  const note = TIER_NOTE[tier];
  if (!note) return '';
  const [kind, why] = note;
  return `<span class="flag flag-${kind}" title="${esc(why)}">${
    kind === 'sound' ? esc(TIER_NAMES[tier]) : 'unverified'}</span>`;
}

const TIER_NAMES = { 1: 'register', 2: 'company', 3: 'third party', 4: 'directory' };

/* A route is only a route if you can use it from here, so each kind gets the link
   that opens it: mail, dial, or the profile itself. */
function contactLines(contact) {
  const entries = Object.entries(contact || {}).filter(([, v]) => v);
  if (!entries.length) return '<span class="profile-empty">no contact found</span>';
  return entries.map(([kind, value]) => {
    const text = String(value);
    if (kind === 'profile') {
      return `<div class="contact-line"><a href="${esc(text)}" target="_blank"
        rel="noreferrer">${esc(host(text) || 'profile')}</a></div>`;
    }
    const href = kind === 'email' ? `mailto:${text}`
      : kind === 'phone' ? `tel:${text.replace(/[^+\d]/g, '')}` : null;
    return `<div class="contact-line">${href
      ? `<a href="${esc(href)}">${esc(text)}</a>` : esc(text)}</div>`;
  }).join('');
}

/* Social profiles arrive as one multi-valued cell, and a list of bare URLs is not
   readable. Shown as the sites they are, each linked. */
function routeValue(r) {
  const many = r.values && r.values.length > 1 ? r.values : null;
  const asLink = (v) => (/^https?:\/\//.test(v.trim())
    ? `<a href="${esc(v.trim())}" target="_blank" rel="noreferrer">${esc(host(v))}</a>`
    : esc(v));
  if (many) {
    return `<ul class="route-list">${many.map((v) => `<li>${asLink(v)}</li>`).join('')}</ul>`;
  }
  return asLink(r.value || '');
}

function peoplePanel(c) {
  const routes = c.contact_routes || [];
  const reachable = c.people.filter((p) => p.reachable);

  const business = routes.length ? `
    <h2 class="section">How to reach the business</h2>
    <div class="profile">${routes.map((r) => `
      <div class="profile-row core">
        <div class="profile-field">${esc(
          r.field.replace('contact_', '').replace(/_/g, ' '))}</div>
        <div class="profile-value">${routeValue(r)}${sourceList(r.sources, r.source_urls)}</div>
        <div class="profile-aside">${tierFlag(r.tier, r)}</div>
      </div>`).join('')}</div>` : '';

  if (!c.people.length) {
    return `${business}
      <h2 class="section">Named people</h2>
      <p class="empty">No named people. Scout records a person only where a register
      or a published page names them.</p>`;
  }

  return `${business}
    <h2 class="section">Named people</h2>
    <p class="note">${reachable.length} of ${c.people.length} have a published way to
    reach them, and those are listed first. Everything carries the page it came from;
    anything marked <span class="flag flag-check">unverified</span> rests on a source
    that is neither the company nor a register, so check it before you use it.</p>
    <table>
      <thead><tr><th>Name</th><th>Role</th><th>How to reach them</th>
        <th>Profile</th><th class="right">Source</th></tr></thead>
      <tbody>${c.people.map((p) => `
        <tr class="${p.reachable ? '' : 'person-unreachable'}">
          <td>${esc(p.name)}</td>
          <td>${esc(clip(p.role || '', 90))}</td>
          <td>${contactLines({ email: p.contact.email, phone: p.contact.phone })}</td>
          <td>${p.profile_url
            ? `<a href="${esc(p.profile_url)}" target="_blank" rel="noreferrer">${
                esc(host(p.profile_url))}</a>`
            : '<span class="profile-empty">none published</span>'}</td>
          <td class="right">${tierFlag(p.tier)}${sourceList(p.sources)}</td>
        </tr>`).join('')}
      </tbody></table>`;
}

/* The audit, and the button that re-runs it.

   This is the panel the whole tool rests on, so it leads with the number rather
   than the table: a dossier is only worth what its sources are, and the only honest
   way to say so is to reopen every one of them and report what came back. It uses
   no model and costs nothing, which is what makes it a button instead of a
   decision. */
function verificationCard(c) {
  const v = c.verification;
  if (!v) {
    return `
      <div class="audit audit-idle">
        <div class="audit-body">
          <div class="audit-head">Sources not re-checked yet</div>
          <p class="audit-note">Scout can reopen every cited page and check the quote
          is still there. No model or API key needed.</p>
        </div>
        <button id="verify-now" class="quiet">Re-check every source</button>
      </div>`;
  }

  const checked = v.verbatim + v.paraphrase + v.not_found + v.no_quote;
  const total = checked + v.unreachable;
  const pct0 = v.accuracy == null ? null : Math.round(v.accuracy * 100);
  const grade = pct0 == null ? 'idle' : pct0 >= 95 ? 'good' : pct0 >= 80 ? 'fair' : 'poor';

  /* The headline percentage is only ever about the pages that answered, so the
     sentence beside it has to say so. On a run where a third of the sources had gone
     behind a bot wall, "100%" on its own read as "everything checks out" — which is
     the kind of flattering number this panel exists to prevent, not to produce. */
  const basis = `of the ${checked} quote${checked === 1 ? '' : 's'} that could be
    re-checked ${checked === 1 ? 'was' : 'were'} found on the page
    ${checked === 1 ? 'it was' : 'they were'} taken from`;

  // Long lists bury the button and the number. Six is enough to see the pattern.
  const some = (rows, label) => {
    if (!rows?.length) return '';
    const shown = rows.slice(0, 6);
    const rest = rows.length - shown.length;
    return `
      <div class="minor-label">${label}</div>
      <ul class="audit-fails">${shown.map((f) => `
        <li><span class="profile-field">${esc(f.field)}</span>
          ${f.quote ? `“${esc(clip(f.quote, 90))}” ` : ''}
          <a href="${esc(f.url)}" target="_blank" rel="noreferrer">${esc(host(f.url))}</a>
        </li>`).join('')}
        ${rest > 0 ? `<li class="audit-more">and ${rest} more</li>` : ''}</ul>`;
  };

  return `
    <div class="audit audit-${grade}">
      <div class="audit-score">${pct0 == null ? '-' : pct0 + '<small>%</small>'}</div>
      <div class="audit-body">
        <div class="audit-head">${basis}</div>
        <p class="audit-note">
          ${v.verbatim} word for word · ${v.paraphrase} reworded ·
          <strong class="${v.not_found ? 'audit-bad' : ''}">${v.not_found} not found</strong>
          ${v.checked_at ? ` · <span class="audit-when">checked ${when(v.checked_at)}</span>` : ''}
        </p>
        ${v.unreachable ? `
          <p class="audit-caveat"><strong>${v.unreachable} of ${total} sources could
          not be re-read at all.</strong> They count neither way, so the figure above
          says nothing about them.</p>` : ''}
        ${some(v.failures, 'Not found on the cited page')}
        ${some(v.unreachable_rows, 'Would not load when re-checked')}
      </div>
      <button id="verify-now" class="quiet">Re-check</button>
    </div>`;
}

function evidencePanel(c) {
  const unread = c.findings.reduce(
    (n, f) => n + f.evidence.filter((e) => e.unread).length, 0);

  const rows = c.findings.map((f) => {
    const value = f.value != null
      ? esc(String(f.value).replace(/^"|"$/g, ''))
      : `<span class="profile-empty">${esc(f.reason || 'unknown')}</span>`;
    // Every citation, not just the first: the second source is what makes a claim
    // corroborated, and a table that hides it cannot show why anything is.
    const cites = f.evidence.length ? f.evidence.map((ev) => `
      <div class="cite ${ev.unread ? 'cite-unread' : ''}">
        <a href="${esc(ev.url)}" target="_blank" rel="noreferrer">${esc(host(ev.url))}</a>
        <span class="tag">${esc(ev.tier_label || '')}${
          ev.unread ? ' · not opened' : ''}</span>
      </div>`).join('') : '';
    const quotes = f.evidence.filter((e) => e.quote).map((e) => `
      <div class="sources">“${esc(clip(e.quote, 220))}”</div>`).join('');
    return `
      <tr>
        <td style="width:13rem"><span class="profile-field">${esc(f.field)}</span>
          <div class="tag">${esc(f.kind)}</div></td>
        <td>${value}${quotes}</td>
        <td class="right" style="width:12rem">${cites}</td>
      </tr>`;
  }).join('');

  return `${verificationCard(c)}
    ${unread ? `<div class="notice bad">${unread} citation${unread === 1 ? '' : 's'}
      point at a page this run never opened. The claim came from a search result, and
      ${unread === 1 ? 'it is' : 'they are'} marked <strong>not opened</strong>
      below.</div>` : ''}
    <p class="note">Every claim, with the sentence it came from and every page that
    supports it.</p>
    <table><thead><tr><th>Field</th><th>Value and quote</th>
    <th class="right">Sources</th></tr></thead><tbody>${rows}</tbody></table>`;
}

async function tracePanel(c, panel) {
  const steps = await api(`/api/company-runs/${c.id}/steps`);
  if (!steps.length) { panel.innerHTML = '<p class="empty">No steps recorded.</p>'; return; }
  const reads = steps.filter((s) => s.tool === 'open_page');
  const escalated = reads.filter((s) => s.escalated);
  panel.innerHTML = `
    <p class="note">
      ${reads.length} page${reads.length === 1 ? '' : 's'} read,
      ${escalated.length} of which needed a real browser. The rest answered over plain
      HTTP, which is faster and cheaper.
    </p>
    <div class="trace">${steps.map((s) => `
      <div class="trace-step" data-kind="${esc(s.narration?.kind || 'other')}">
        <div class="trace-seq">${s.seq}</div>
        <div class="trace-detail">
          <div class="trace-said">${esc(s.narration?.text || s.tool || '')}</div>
          ${s.url ? `<a class="trace-url" href="${esc(s.url)}" target="_blank"
            rel="noreferrer">${esc(s.url)}</a>` : ''}
          ${s.escalated && s.reason ? `<div class="escalated">${esc(s.reason)}</div>` : ''}
        </div>
        <div class="trace-ms">${s.duration_ms != null ? s.duration_ms + 'ms' : ''}</div>
      </div>`).join('')}</div>`;
}

/* ----------------------------------------------------------------- new run */

const KEY_NOTICE = `<div class="notice bad">No <code>ANTHROPIC_API_KEY</code> found.
  Add one under the model name at the top right, or put it in <code>.env</code>.</div>`;

/* Shut the form, or open it, once the server has actually said which it is. */
function applyKeyGate() {
  const start = $('#run-start');
  if (!start) return;
  const ok = document.body.dataset.key === 'yes';
  start.disabled = !ok;
  const notice = $('#key-notice');
  if (notice) notice.innerHTML = ok ? '' : KEY_NOTICE;
}

/* Sites the operator has signed in to.

   A company register names directors and nobody else, and a small company's website
   names whoever it feels like. The people in between are on LinkedIn, so a run with
   no session reports a blank for most of a lead list. Connecting is the operator's
   decision, made in a window they can see, and it is their account that carries the
   consequence -- so the panel says what it costs as plainly as what it adds. */
async function paintConnections() {
  const slot = $('#connections');
  if (!slot) return;
  let state;
  try { state = await api('/api/connections'); } catch { slot.innerHTML = ''; return; }

  slot.innerHTML = `<div class="connect-list">${state.connectors.map((c) => {
    const busy = state.connecting === c.name;
    let line;
    if (busy) line = `<span class="tag">${esc(state.message || 'signing in...')}</span>`;
    else if (c.connected) {
      line = `<span class="connect-on">connected</span>
        <span class="tag">${c.days_left} day${c.days_left === 1 ? '' : 's'} left,
        to ${esc((c.expires_at || '').slice(0, 10))}</span>`;
    } else if (c.expired) {
      line = `<span class="connect-off">session expired</span>
        <span class="tag">ended ${esc((c.expires_at || '').slice(0, 10))}</span>`;
    } else {
      line = `<span class="connect-off">not connected</span>`;
    }
    return `
      <div class="connect-row" data-name="${esc(c.name)}">
        <div class="connect-main">
          <div class="connect-head">${esc(c.label)} ${line}</div>
          <div class="hint">${esc(c.reason)}</div>
        </div>
        <div class="connect-act">
          ${c.connected
            ? `<button type="button" class="quiet" data-act="disconnect">Disconnect</button>`
            : `<button type="button" data-act="connect" ${busy ? 'disabled' : ''}>${
                busy ? 'Waiting...' : (c.expired ? 'Sign in again' : 'Connect')}</button>`}
        </div>
      </div>`;
  }).join('')}
  </div>`;

  slot.querySelectorAll('button[data-act]').forEach((button) => {
    button.addEventListener('click', async () => {
      const name = button.closest('.connect-row').dataset.name;
      const act = button.dataset.act;
      button.disabled = true;
      try {
        if (act === 'connect') {
          await api(`/api/connections/${name}/connect`, { method: 'POST' });
          watchConnect(name);
        } else {
          await api(`/api/connections/${name}`, { method: 'DELETE' });
        }
      } catch (err) {
        slot.insertAdjacentHTML('afterbegin',
          `<div class="notice bad">${esc(err.message || 'that did not work')}</div>`);
      }
      paintConnections();
    });
  });
}

/* While a sign-in window is open, the server is the only thing that knows whether
   anybody has finished typing. Polled rather than streamed: it is one small request
   every second or two, for at most a few minutes, and only while a window is open. */
function watchConnect(name) {
  const started = Date.now();
  const tick = async () => {
    let state;
    try { state = await api(`/api/connections/${name}`); } catch { return; }
    paintConnections();
    const waiting = state.connecting && Date.now() - started < 6 * 60 * 1000;
    if (waiting) setTimeout(tick, 1500);
  };
  setTimeout(tick, 1500);
}

function newRunView() {
  markNav('new');
  closeLive();
  // Not "is it known to be missing" but "is it known to be there".
  const noKey = document.body.dataset.key !== 'yes';
  view.innerHTML = `
    <div class="page-head"><h1>New run</h1></div>
    <p class="lede">Scout researches each company and links every answer to its
    source. About two minutes and four cents each.</p>
    ${browserNote(false)}
    <div id="key-notice">${document.body.dataset.key === 'no' ? KEY_NOTICE : ''}</div>
    <div id="connections"></div>
    <form class="form" id="run-form">
      <div class="field">
        <label for="domains">Domains</label>
        <textarea id="domains" rows="4" placeholder="example.com&#10;example.org"></textarea>
      </div>
      <div class="field">
        <label for="objectives">What do you want to know?</label>
        <textarea id="objectives" rows="3"
          placeholder="who runs it, how big it is, what it sells, what changed recently"></textarea>
        <div class="hint">This decides what gets researched. Without it, Scout has no
          reason to prefer one fact over another.</div>
      </div>
      <div class="field">
        <label for="icp">Who are you looking for?</label>
        <textarea id="icp" rows="4"
          placeholder='{"sector": "UK construction supply", "size": "10 or more staff", "buying_signal": "won a contract recently"}'></textarea>
        <div class="hint">
          Your ideal customer, as a list of what matters to you. Each company is
          scored out of 100 against it, and told which of these it matched and missed.
          Leave it empty to get a description of each company instead of a score.
          <button type="button" class="link-button" id="icp-example">Fill in an
          example</button>
        </div>
      </div>
      <div class="field">
        <label for="fields">What to collect</label>
        <textarea id="fields" rows="2"
          placeholder="names, emails, phone numbers, who owns it"></textarea>
        <p class="hint">Left empty you get the profile and how to reach them.
          Otherwise give field names (<code>contact_email, contact_phone,
          ownership</code>) or plain English, which is added to the objectives.</p>
      </div>
      <div class="field">
        <label for="country">Where is it registered?</label>
        <select id="country">
          <option value="">work it out from the domain</option>
        </select>
        <div class="hint" id="country-hint">Which company register to ask. Worked out
          from the domain unless you say. Worth setting for a .com company outside the
          United States.</div>
      </div>
      <div class="field">
        <label for="depth">Depth</label>
        <select id="depth">
          <option value="shallow">shallow: one pass</option>
          <option value="standard" selected>standard: four areas, researched separately</option>
          <option value="deep">deep: every area, plus follow-ups</option>
        </select>
        <div class="hint">Depth is a count of separate conversations, not a bigger budget
          for one. That is why it costs about what you would expect.</div>
      </div>
      <div class="field">
        <label for="label">Label</label>
        <input type="text" id="label" placeholder="november batch">
      </div>
      <div id="form-error"></div>
      <button type="submit" id="run-start" ${noKey ? 'disabled' : ''}>Start</button>
    </form>`;

  /* Filled from the server rather than written into the page: the registers Scout
     knows about are defined in one place, and a list copied here would be wrong the
     first time one was added. */
  api('/api/health').then((health) => {
    const select = $('#country');
    if (!select) return;
    for (const c of health.countries || []) {
      const option = document.createElement('option');
      option.value = c.code;
      // What the register is called matters more than the country: it is the thing
      // the run will actually be reading.
      option.textContent = `${c.country}: ${c.register}`;
      if (health.country === c.code) option.selected = true;
      select.append(option);
    }
    const hint = $('#country-hint');
    select.addEventListener('change', () => {
      const chosen = (health.countries || []).find((c) => c.code === select.value);
      if (!chosen) {
        hint.textContent = 'Which company register to ask. Worked out from the domain'
          + ' unless you say.';
        return;
      }
      hint.textContent = chosen.officers_public
        ? `${chosen.register} publishes its officers, so Scout can name the directors`
          + ' from the register itself.'
        : `${chosen.register} does not publish officers, so names will come from the`
          + " company's own pages rather than a filing.";
    });
  }).catch(() => { /* the form still works without the hint */ });

  paintConnections();

  $('#icp-example').addEventListener('click', () => {
    // Typing well-formed JSON from a standing start is the step that stops people, so
    // the form offers a working one to edit rather than a format to comply with.
    $('#icp').value = JSON.stringify({
      sector: 'UK construction supply',
      size: '10 or more staff',
      location: 'Midlands',
      buying_signal: 'won a contract recently',
    }, null, 2);
  });

  $('#run-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const button = $('#run-form button');
    const error = $('#form-error');
    error.innerHTML = '';
    let icp = null;
    const raw = $('#icp').value.trim();
    if (raw) {
      try { icp = JSON.parse(raw); } catch (err) {
        error.innerHTML = `<div class="notice bad">The ideal customer is not quite
          valid JSON, so nothing has been started. Check the curly brackets, the double
          quotes and the commas.
          <br><span class="tag">${esc(err.message)}</span></div>`;
        return;
      }
    }
    button.disabled = true;
    button.textContent = 'Starting…';
    try {
      const body = {
        domains: $('#domains').value.split('\n').map((s) => s.trim()).filter(Boolean),
        objectives: $('#objectives').value.trim() || null,
        icp,
        depth: $('#depth').value,
        fields: $('#fields').value.trim() || null,
        label: $('#label').value.trim() || null,
        country: $('#country').value || null,
      };
      const { run_id } = await api('/api/runs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      location.hash = `#/runs/${run_id}`;
    } catch (err) {
      error.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
      button.disabled = false;
      button.textContent = 'Start';
    }
  });
}

/* ------------------------------------------------------------------ routing */

function wireRows() {
  // A whole row is the target, so it has to behave like a link for a keyboard and
  // for a screen reader, not only for a mouse.
  document.querySelectorAll('.row-link').forEach((row) => {
    row.tabIndex = 0;
    row.setAttribute('role', 'link');
    const go = () => { location.hash = row.dataset.href; };
    row.addEventListener('click', go);
    row.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); }
    });
  });
}

async function route() {
  const path = location.hash.replace(/^#/, '').split('?')[0] || '/';
  // Leaving the page answers nothing, so an armed Delete does not travel with you --
  // and neither does a selection, which would otherwise be acted on somewhere else.
  // Only `route` clears these: a repaint after an action is not a navigation.
  selected = new Set();
  confirming = false;
  try {
    if (path === '/' || path === '') await runsView();
    else if (path === '/new') newRunView();
    else if (path === '/archive') await archiveView();
    else if (path.startsWith('/runs/')) await runView(path.split('/')[2]);
    else if (path.startsWith('/companies/')) await companyView(path.split('/')[2]);
    else {
      // Nothing is current, so nothing is marked. Leaving the last page's item lit is
      // how a stale highlight outlives the page it belonged to.
      markNav(null);
      view.innerHTML = '<p class="empty">No such page.</p>';
    }
  } catch (err) {
    view.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  }
}

window.addEventListener('hashchange', route);
paintMasthead();
route();
