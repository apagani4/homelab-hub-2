import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { good, labels, neutral, states } from './model';
import type { Entry, Kind } from './model';

export type Page = 'overview' | 'nodes' | 'services' | 'containers' | 'ai' | 'settings';
type OpenEntry = (id: string) => void;

export const pages: Record<Page, {title: string; subtitle?: string; kinds?: Kind[]; action?: string}> = {
  overview: {title: 'Overview', subtitle: 'Current readings and checks that need attention.', kinds: ['http', 'tcp'], action: 'Add service'},
  nodes: {title: 'Nodes', subtitle: 'Local readings and reports from remote agents.', kinds: ['node'], action: 'Add node'},
  services: {title: 'Services', subtitle: 'HTTP and TCP checks.', kinds: ['http', 'tcp'], action: 'Add service'},
  containers: {title: 'Containers', subtitle: 'Read-only Docker observations.', kinds: ['docker'], action: 'Add container check'},
  ai: {title: 'AI endpoints', subtitle: 'Models advertised by OpenAI-compatible endpoints.', kinds: ['ai'], action: 'Add endpoint'},
  settings: {title: 'Settings'},
};

const navGroups: {name?: string; items: Page[]}[] = [
  {items: ['overview']}, {name: 'Infrastructure', items: ['nodes', 'services', 'containers']},
  {name: 'AI', items: ['ai']}, {items: ['settings']},
];

export function ConsoleShell({page, navigate, health, refreshing, refresh, signOut, children}: {
  page: Page; navigate: (page: Page) => void; health: string; refreshing: boolean;
  refresh: () => void; signOut: () => void; children: ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const mobileNav = useRef<HTMLDialogElement>(null);
  const main = useRef<HTMLElement>(null);
  const [theme, setTheme] = useState(() => localStorage.getItem('hub-theme') || 'system');
  const [systemDark, setSystemDark] = useState(() => matchMedia('(prefers-color-scheme: dark)').matches);
  useEffect(() => {
    const media = matchMedia('(prefers-color-scheme: dark)');
    const update = () => setSystemDark(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  const dark = theme === 'dark' || (theme === 'system' && systemDark);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  const group = navGroups.find(group => group.items.includes(page))?.name;
  function navigation() {
    return <nav aria-label="Main navigation">
      {navGroups.map(({name, items}) => <div className="nav-group" key={items[0]}>
        {name && <p>{name}</p>}
        {items.map(item => <button key={item} aria-current={page === item ? 'page' : undefined}
          onClick={() => { mobileNav.current?.close(); navigate(item); main.current?.focus(); }}>{pages[item].title}</button>)}
      </div>)}
    </nav>;
  }
  return <div className="shell">
    {!collapsed && <aside className="sidebar" id="desktop-nav"><div className="brand">HomeLab Hub 2</div>{navigation()}</aside>}
    <dialog className="nav-drawer" id="mobile-nav" ref={mobileNav} aria-label="Navigation">
      <div className="dialog-heading"><strong>HomeLab Hub 2</strong><button onClick={() => mobileNav.current?.close()}>Close</button></div>
      {navigation()}
    </dialog>
    <div className="work-area">
      <header className="topbar">
        <div className="breadcrumbs">
          <button className="desktop-toggle" aria-label="Toggle sidebar" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>☰</button>
          <button className="mobile-toggle" aria-label="Open navigation" aria-haspopup="dialog" aria-controls="mobile-nav" onClick={() => mobileNav.current?.showModal()}>☰</button>
          <span>{group && <><span className="muted">{group}</span> / </>}{pages[page].title}</span>
        </div>
        <div className="top-actions">
          <span className="status hub-status" role="status"><span className={health === 'Scheduler running' ? 'indicator' : 'indicator outline'} aria-hidden="true"/>{health}</span>
          <button onClick={refresh} disabled={refreshing}>{refreshing ? 'Refreshing…' : 'Refresh'}</button>
          <button onClick={() => {
            const next = dark ? 'light' : 'dark';
            localStorage.setItem('hub-theme', next); setTheme(next);
          }}>{dark ? 'Light theme' : 'Dark theme'}</button>
          <button onClick={signOut}>Sign out</button>
        </div>
      </header>
      <main id="main" className="workspace" tabIndex={-1} ref={main}>{children}</main>
    </div>
  </div>;
}

const count = (amount: number, unit: string) => `${amount} ${unit}${amount === 1 ? '' : 's'}`;
const historical = (entry: Entry) => entry.last_known_at !== null &&
  (entry.state === 'stale' || (!good.has(entry.state) && entry.last_known_at !== entry.attempted_at));
const attentionStates = new Set(['unreachable', 'stale', 'no_models']);
const serviceKinds = new Set(['http', 'tcp']);
const activeContainers = (entries: Entry[]) => entries.filter(entry => ['ok', 'degraded'].includes(entry.state) && entry.last_known?.container_state === 'running');
const unhealthyContainers = (entries: Entry[]) => entries.filter(entry => entry.state === 'degraded' && entry.last_known?.health === 'unhealthy');

function relative(value?: string | null) {
  if (!value) return 'Not reported';
  const elapsed = Math.max(0, Math.floor((Date.now() - Date.parse(value)) / 1000));
  if (elapsed < 5) return 'Just now';
  if (elapsed < 60) return `${elapsed} sec ago`;
  if (elapsed < 3600) return `${Math.floor(elapsed / 60)} min ago`;
  if (elapsed < 86400) return `${Math.floor(elapsed / 3600)} hr ago`;
  return `${count(Math.floor(elapsed / 86400), 'day')} ago`;
}

function Time({value, local = false}: {value?: string | null; local?: boolean}) {
  return value ? <time title={value} dateTime={value}>{local
    ? new Date(value).toLocaleString('en', {dateStyle: 'medium', timeStyle: 'medium'})
    : relative(value)}</time> : <>Not reported</>;
}

function Status({entry}: {entry: Entry}) {
  return <span className="status"><span aria-hidden="true" className={`indicator ${neutral.has(entry.state) ? 'outline' : good.has(entry.state) ? '' : 'issue'}`}/>
    {states[entry.state] ?? 'Not reported'}</span>;
}

function EntryName({entry, open, summary}: {entry: Entry; open: OpenEntry; summary?: string}) {
  return <>
    <span className="entry-name"><button className="text-button" onClick={() => open(entry.id)}>{entry.name}</button>
      {entry.open_url && <a className="external" href={entry.open_url} target="_blank" rel="noopener noreferrer" aria-label={`Open ${entry.name} in a new tab`}>↗</a>}
    </span>
    {summary && <small>{summary}</small>}
  </>;
}

type Column = {label: string; cell: (entry: Entry) => ReactNode};
function Table({label, rows, columns}: {label: string; rows: Entry[]; columns: Column[]}) {
  return <table aria-label={label} className="inventory-table">
    <thead><tr>{columns.map(column => <th key={column.label} scope="col">{column.label}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row.id}>{columns.map(column =>
      <td key={column.label}><span className="cell-label" aria-hidden="true">{column.label}</span><div>{column.cell(row)}</div></td>)}</tr>)}</tbody>
  </table>;
}

function usage(used?: number, total?: number) {
  if (used === undefined || total === undefined || total <= 0) return;
  return Math.round((used / total) * 100);
}
function capacity(used?: number, total?: number) {
  if (used === undefined || total === undefined) return 'Not reported';
  return `${(used / 2**30).toFixed(2)} / ${(total / 2**30).toFixed(2)} GiB`;
}
function Usage({name, used, total, full}: {name: string; used?: number; total?: number; full?: boolean}) {
  const percent = usage(used, total);
  return <span className="usage">
    {percent !== undefined && <progress aria-label={`${name} utilization`} value={Math.min(100, percent)} max={100}/>}
    <span>{full ? capacity(used, total) : percent === undefined ? 'Not reported' : `${percent}%`}</span>
  </span>;
}

function scope(entry: Entry) {
  const value = entry.last_known?.scope;
  if (value === 'host') return 'Host resources';
  if (value === 'container') return entry.id === 'local'
    ? 'Disk measures the filesystem mounted at /data. Container disk quota is unavailable.'
    : 'Container-visible resources';
  return 'Scope not reported';
}

function ResourceReadings({entry}: {entry: Entry}) {
  const reading = entry.last_known;
  return <dl className="resource-grid">
    <div><dt>CPU</dt><dd>Not reported</dd></div>
    <div><dt>Memory</dt><dd><Usage name="Memory" used={reading?.memory_used} total={reading?.memory_total} full/></dd></div>
    <div><dt>Disk</dt><dd><Usage name="Disk" used={reading?.disk_used} total={reading?.disk_total} full/></dd></div>
    <div><dt>Load (1 min)</dt><dd>{reading?.load_1m ?? 'Not reported'}</dd></div>
  </dl>;
}

function nodeColumns(open: OpenEntry): Column[] {
  return [
    {label: 'Node', cell: entry => <EntryName entry={entry} open={open} summary={entry.id === 'local' ? 'Local' : 'Remote'}/>},
    {label: 'Status', cell: entry => <Status entry={entry}/>},
    {label: 'Disk usage', cell: entry => <div className={historical(entry) ? 'historical' : undefined}>
      <Usage name="Disk" used={entry.last_known?.disk_used} total={entry.last_known?.disk_total}/>
      {historical(entry) && <small>Last known</small>}
    </div>},
    {label: 'Last reading', cell: entry => <Time value={entry.last_known_at}/>},
  ];
}

function Models({entry}: {entry: Entry}) {
  const models = entry.last_known?.models;
  if (!models?.length) return <>{models ? 'No model listed' : 'Not reported'}</>;
  return <ul className="model-list">{models.map((model, index) => <li key={index}>{model.id}
    {model.context_length !== undefined && <small>Context length {model.context_length.toLocaleString('en-US')}</small>}
  </li>)}</ul>;
}

function containerSummary(docker: boolean | undefined, containers: Entry[]) {
  if (docker === undefined) return 'Configuration unavailable';
  if (!docker) return 'Not configured';
  if (!containers.length) return 'No container checks';
  const unavailable = containers.filter(entry => !['ok', 'degraded'].includes(entry.state)).length;
  return [
    `${activeContainers(containers).length} active`, `${unhealthyContainers(containers).length} unhealthy`,
    unavailable ? `${unavailable} without a current reading` : '',
  ].filter(Boolean).join(' · ');
}
function DockerSetup() {
  return <p className="muted">Docker is not configured. Set <code>HUB_DOCKER_URL</code> to a private socket proxy, then add a container check.{' '}
    <a href="https://github.com/Tecnativa/docker-socket-proxy#grant-or-revoke-access-to-certain-api-sections" target="_blank" rel="noopener noreferrer">Proxy setup docs ↗</a></p>;
}

export function Overview({entries, docker, open}: {entries: Entry[]; docker?: boolean; open: OpenEntry}) {
  const [showExperimental, setShowExperimental] = useState(false);
  const nodes = entries.filter(entry => entry.kind === 'node');
  const services = entries.filter(entry => serviceKinds.has(entry.kind));
  const essential = services.filter(entry => entry.priority === 'essential');
  const experimental = services.length - essential.length;
  const containers = entries.filter(entry => entry.kind === 'docker');
  const endpoints = entries.filter(entry => entry.kind === 'ai');
  const listed = endpoints.filter(entry => entry.state === 'models_listed').reduce((total, entry) => total + (entry.last_known?.models?.length ?? 0), 0);
  const unreachable = endpoints.filter(entry => entry.state === 'unreachable').length;
  const waiting = nodes.filter(entry => ['unknown', 'stale'].includes(entry.state)).length;
  const candidates = entries.filter(entry => entry.kind !== 'docker' || docker);
  const attention = candidates.filter(entry => attentionStates.has(entry.state));
  const experimentalIssues = attention.filter(entry => entry.priority === 'experimental').length;
  const displayed = attention.filter(entry => showExperimental || entry.priority === 'essential');

  return <>
    <dl className="kpis">
      <div><dt>Nodes</dt><dd>{nodes.filter(entry => entry.state === 'ok').length}/{nodes.length} healthy</dd>{waiting > 0 && <dd className="muted">{waiting} unknown or stale</dd>}</div>
      <div><dt>Services</dt><dd>{essential.length ? `${essential.filter(entry => entry.state === 'ok').length}/${essential.length} essential healthy` : 'No essential checks'}</dd><dd className="muted">{experimental ? `${experimental} experimental` : 'No experimental checks'}</dd></div>
      <div><dt>Containers</dt><dd>{containerSummary(docker, containers)}</dd></div>
      <div><dt>AI endpoints</dt><dd>{endpoints.length ? `${count(listed, 'model')} listed` : 'None configured'}</dd>{endpoints.length > 0 && <dd className="muted">{unreachable} unreachable</dd>}</div>
    </dl>
    <div className="overview-grid">
      <div>
        <section className="panel"><h2>Nodes</h2><Table label="Node readings" rows={nodes} columns={nodeColumns(open)}/></section>
        <section className="panel"><h2>Resource utilization</h2>{nodes.map(entry =>
          <article className="resource" key={entry.id}>
            <div className="section-title"><h3><EntryName entry={entry} open={open}/></h3><Status entry={entry}/></div>
            {historical(entry) && <p className="last-known"><strong>Last known</strong> · <Time value={entry.last_known_at}/></p>}
            <div className={historical(entry) ? 'historical' : undefined}><p className="muted">{scope(entry)}</p><ResourceReadings entry={entry}/></div>
          </article>)}</section>
      </div>
      <div>
        <section className="panel"><h2>Needs attention</h2>
          {candidates.some(entry => entry.priority === 'experimental') ?
            <label className="inline"><input type="checkbox" checked={showExperimental} onChange={event => setShowExperimental(event.target.checked)}/> Show experimental ({count(experimentalIssues, 'issue')})</label> :
            <p className="muted">No experimental checks configured.</p>}
          {!services.length && <p className="muted">No services configured.</p>}
          {!displayed.length && services.length > 0 && <p className="muted">No unreachable or stale entries, or endpoints without models, in this view.</p>}
          <ul className="compact-list">{displayed.map(entry => <li key={entry.id}>
            <div className="section-title"><EntryName entry={entry} open={open}/><Status entry={entry}/></div>
            <small>{[entry.since && relative(entry.since), entry.detail.reason].filter(Boolean).join(' · ')}</small>
            {historical(entry) && <small>Last known · <Time value={entry.last_known_at}/></small>}
          </li>)}</ul>
        </section>
        <section className="panel"><h2>AI endpoints</h2>
          {!endpoints.length ? <p className="muted">No AI endpoints configured.</p> :
            <ul className="compact-list">{endpoints.map(entry => <li key={entry.id}>
              <div className="section-title"><EntryName entry={entry} open={open}/><Status entry={entry}/></div>
              {historical(entry) && <small>Last known · <Time value={entry.last_known_at}/></small>}<Models entry={entry}/>
            </li>)}</ul>}
        </section>
        <section className="panel"><h2>Containers</h2>{docker ? <p>{containerSummary(docker, containers)}</p> : <DockerSetup/>}</section>
      </div>
    </div>
  </>;
}

function target(entry: Entry) {
  return entry.kind === 'tcp' ? `${entry.target} · port ${entry.port ?? 443}` : entry.target;
}
function observedCheck(entry: Entry) {
  const description = entry.detail.reason || (entry.detail.http_status !== undefined ? `HTTP ${entry.detail.http_status}` : entry.last_known?.result);
  return [description, entry.detail.latency_ms !== undefined ? `${entry.detail.latency_ms} ms` : null].filter(Boolean).join(' · ') || 'Not reported';
}

function Services({entries, open}: {entries: Entry[]; open: OpenEntry}) {
  const [search, setSearch] = useState('');
  const [node, setNode] = useState('');
  const [priority, setPriority] = useState('');
  const [status, setStatus] = useState('');
  const rows = entries.filter(entry => serviceKinds.has(entry.kind));
  const nodes = entries.filter(entry => entry.kind === 'node');
  const filtered = rows.filter(entry =>
    (!search || `${entry.name} ${target(entry)}`.toLowerCase().includes(search.trim().toLowerCase())) &&
    (!node || (node === 'none' ? !entry.node : entry.node === node)) &&
    (!priority || entry.priority === priority) &&
    (!status || (status === 'issues' ? !good.has(entry.state) && !neutral.has(entry.state) : entry.state === status))
  );
  const essentials = rows.filter(entry => entry.priority === 'essential').length;
  const columns = [
    {label: 'Service', cell: (entry: Entry) => <EntryName entry={entry} open={open} summary={[target(entry), entry.group].filter(Boolean).join(' · ')}/>},
    {label: 'Node & type', cell: (entry: Entry) => <>{nodes.find(node => node.id === entry.node)?.name ?? 'Unassigned'}<small>{labels[entry.kind]}</small></>},
    {label: 'Priority', cell: (entry: Entry) => <span className="capitalize">{entry.priority}</span>},
    {label: 'Observed status', cell: (entry: Entry) => <Status entry={entry}/>},
    {label: 'Check', cell: observedCheck},
    {label: 'Times', cell: (entry: Entry) => <>
      <small>Last attempt · <Time value={entry.attempted_at}/></small>
      <small>Last reading · <Time value={entry.last_known_at}/></small>
    </>},
  ];
  return <>
    {rows.length ? <p className="view-summary">{essentials ? `${essentials} essential` : 'No essential checks'} · {rows.length > essentials ? `${rows.length - essentials} experimental` : 'No experimental checks'} · {rows.filter(entry => entry.state === 'ok').length} healthy · {rows.filter(entry => entry.state === 'unreachable').length} unreachable · {rows.filter(entry => entry.state === 'stale').length} stale</p> :
      <p className="view-summary">No services configured.</p>}
    <div className="filters">
      <label>Search<input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Name or target"/></label>
      <label>Node<select value={node} onChange={event => setNode(event.target.value)}><option value="">All</option><option value="none">Unassigned</option>{nodes.map(entry => <option key={entry.id} value={entry.id}>{entry.name}</option>)}</select></label>
      <label>Priority<select value={priority} onChange={event => setPriority(event.target.value)}><option value="">All</option><option value="essential">Essential</option><option value="experimental">Experimental</option></select></label>
      <label>Status<select aria-label="Status" value={status} onChange={event => setStatus(event.target.value)}><option value="">All</option><option value="ok">Healthy</option><option value="issues">Issues</option><option value="stale">Stale</option></select></label>
      <button onClick={() => {setSearch(''); setNode(''); setPriority(''); setStatus('');}}>Clear filters</button>
      <span className="filter-count" role="status">{filtered.length} of {count(rows.length, 'service')}</span>
    </div>
    {filtered.length > 0 ? <Table label="Service checks" rows={filtered} columns={columns}/> :
      rows.length > 0 && <p className="muted">No services match these filters.</p>}
  </>;
}

export function Inventory({page, entries, docker, open}: {page: Page; entries: Entry[]; docker?: boolean; open: OpenEntry}) {
  if (page === 'services') return <Services entries={entries} open={open}/>;
  if (page === 'nodes') return <Table label="Nodes" rows={entries.filter(entry => entry.kind === 'node')} columns={nodeColumns(open)}/>;
  const containerView = page === 'containers';
  const rows = entries.filter(entry => entry.kind === (containerView ? 'docker' : 'ai'));
  if (!rows.length) return containerView ? (docker ? <p>No container checks configured.</p> : <DockerSetup/>) : <p>No AI endpoints configured.</p>;
  return <>
    {containerView && (docker ? <p className="view-summary">{containerSummary(docker, rows)}</p> : <DockerSetup/>)}
    <Table label={pages[page].title} rows={rows} columns={[
      {label: containerView ? 'Container' : 'Endpoint', cell: entry => <EntryName entry={entry} open={open} summary={entry.target}/>},
      {label: 'Observed status', cell: entry => <Status entry={entry}/>},
      {label: containerView ? 'State & health' : 'Advertised models', cell: entry => <>
        {historical(entry) && <small>Last known</small>}
        {containerView ? [entry.last_known?.container_state, entry.last_known?.health].filter(Boolean).join(' · ') || 'Not reported' : <Models entry={entry}/>}
      </>},
      {label: 'Last reading', cell: entry => <Time value={entry.last_known_at}/>},
    ]}/>
  </>;
}

export function EntryDetails({entry, actions}: {entry: Entry; actions: ReactNode}) {
  const reading = entry.last_known;
  return <>
    <div className="detail-state"><Status entry={entry}/>{entry.since && <small>State changed <Time value={entry.since}/></small>}</div>
    {entry.detail.reason && !good.has(entry.state) && <p>{entry.detail.reason}</p>}
    {actions}
    <section className="detail-section">
      <h3>Readings</h3>
      {historical(entry) && <p className="last-known"><strong>Last known</strong> · <Time value={entry.last_known_at}/></p>}
      <dl className="facts">
        <dt>Last attempt</dt><dd><Time value={entry.attempted_at} local/></dd>
        <dt>Last reading</dt><dd><Time value={entry.last_known_at} local/></dd>
        {entry.kind !== 'node' && <><dt>Target</dt><dd>{target(entry)}</dd></>}
        {entry.kind === 'node' && <><dt>Scope</dt><dd>{scope(entry)}</dd></>}
        {entry.kind === 'docker' && <><dt>Container state</dt><dd>{reading?.container_state ?? 'Not reported'}</dd><dt>Health</dt><dd>{reading?.health ?? 'Not reported'}</dd></>}
        {serviceKinds.has(entry.kind) && <><dt>Last reading result</dt><dd>{reading?.http_status !== undefined ? `HTTP ${reading.http_status}` : reading?.result ?? 'Not reported'}</dd></>}
      </dl>
      {entry.kind === 'node' && <div className={historical(entry) ? 'historical' : undefined}><ResourceReadings entry={entry}/></div>}
      {entry.kind === 'ai' && <><h3>Advertised models</h3><Models entry={entry}/><p className="muted">The model list does not verify inference readiness.</p></>}
    </section>
    <details className="diagnostics">
      <summary>Diagnostics</summary>
      <pre>{JSON.stringify({
        state: entry.state, ...entry.detail, since: entry.since,
        attempted_at: entry.attempted_at, last_known_at: entry.last_known_at,
        ...(entry.kind === 'node' ? {stale_after: entry.stale_after, scope: reading?.scope} : {}),
        ...(entry.kind === 'ai' && reading?.models ? {models: reading.models} : {}),
      }, null, 2)}</pre>
    </details>
  </>;
}
