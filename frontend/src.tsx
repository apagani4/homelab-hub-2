import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

import { labels } from './model';
import type { Config, Entry, Kind, Session } from './model';
import { ConsoleShell, Inventory, Overview, EntryDetails, pages } from './console';
import type { Page } from './console';

async function request<T>(path: string, method = 'GET', body?: unknown, csrf?: string | null): Promise<T> {
  const headers = new Headers();
  if (csrf) headers.set('X-CSRF-Token', csrf);
  if (body !== undefined) headers.set('Content-Type', body instanceof File ? 'application/vnd.sqlite3' : 'application/json');
  const response = await fetch('/api' + path, { method, headers, body: body instanceof File ? body : JSON.stringify(body) });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(typeof payload?.detail === 'string' ? payload.detail : `Request failed (HTTP ${response.status})`);
  }
  return response.status === 204 ? undefined as T : response.json();
}

function Drawer({ title, close, children }: {title: string; close: () => void; children: ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    const opener = document.activeElement;
    dialog?.showModal();
    return () => {
      dialog?.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
      else document.getElementById('main')?.focus();
    };
  }, []);
  return <dialog className="drawer" ref={ref} aria-labelledby="dialog-title" onCancel={event => {event.preventDefault(); close();}}>
    <div className="dialog-heading"><h2 id="dialog-title">{title}</h2><button className="quiet" onClick={close}>Close</button></div>
    {children}
  </dialog>;
}

type DockerContainer = { id: string; name: string; image: string; state: string; status: string; tracked: boolean };

function DockerPicker({configured, pick}: {configured?: boolean; pick: (name: string) => void}) {
  const [containers, setContainers] = useState<DockerContainer[]>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  async function load() {
    setLoading(true);
    setError('');
    setContainers(undefined);
    try { setContainers(await request<DockerContainer[]>('/docker/containers')); }
    catch (err) { setError((err as Error).message); }
    finally { setLoading(false); }
  }
  return <div className="docker-picker">
    {configured === false ? <small>Docker socket proxy is not configured. You can enter a name or ID manually.</small> : <>
      <button type="button" disabled={loading} onClick={() => void load()}>Load from Docker</button>
      {loading && <small role="status">Loading containers…</small>}
      {error && <small role="alert" className="error">{error}. You can still enter a name or ID manually.</small>}
      {containers?.length === 0 && <small role="status">The proxy returned no usable containers.</small>}
      {!!containers?.length && <label>Discovered containers
        <select value="" onChange={event => {
          const container = containers.find(item => item.id === event.target.value);
          if (container && !container.tracked) pick(container.name);
        }}>
          <option value="">Choose a container</option>
          {containers.map(item => <option key={item.id} value={item.id} disabled={item.tracked}>
            {item.name} · {item.state}{item.tracked ? ' · Already monitored' : ''}
          </option>)}
        </select>
      </label>}
    </>}
  </div>;
}

function EntryForm({existing, kinds, nodes, save, cancel, back, finish, busy, docker}: {
  existing?: Entry; kinds: Kind[]; nodes: Entry[]; save: (entry: Config, check: boolean) => void;
  cancel?: () => void; back?: () => void; finish?: () => void; busy: boolean; docker?: boolean;
}) {
  const [kind, setKind] = useState(existing?.kind ?? kinds[0]);
  const nameInput = useRef<HTMLInputElement>(null);
  const targetInput = useRef<HTMLInputElement>(null);
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const get = (name: string) => String(data.get(name) ?? '').trim();
    const check = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'check';
    save({
      kind, name: get('name'), target: get('target'), priority: get('priority') === 'experimental' ? 'experimental' : 'essential',
      node: get('node') || null, group: get('group'), port: kind === 'tcp' ? Number(get('port')) : undefined,
      interval: Number(get('interval') || 30), timeout: Number(get('timeout') || 3),
      stale_after: Number(get('stale_after') || 60), open_url: get('open_url'),
      secret: data.has('clear') ? '' : String(data.get('secret') ?? '') || undefined,
    }, check);
  }
  return <form onSubmit={submit} className="form">
    <fieldset disabled={busy}>
      {kinds.length > 1 && <label>Check type<select value={kind} onChange={event => setKind(event.target.value as Kind)}>{kinds.map(item => <option value={item} key={item}>{labels[item]}</option>)}</select></label>}
      <label>Name<input ref={nameInput} name="name" required maxLength={100} defaultValue={existing?.name} /></label>
      {kind !== 'node' && <label key={kind}>{({http: 'Probe URL', tcp: 'Hostname or IP address', docker: 'Container name or ID', ai: 'Base URL ending in /v1'})[kind]}
        <input ref={targetInput} name="target" required maxLength={2048} type={kind === 'http' || kind === 'ai' ? 'url' : 'text'} defaultValue={existing?.target}/>
        {kind === 'http' && <small>In Docker, http://localhost:&lt;port&gt; reaches the hub container itself. Use a host name the container can reach to probe the host.</small>}
      </label>}
      {kind === 'docker' && !existing && <DockerPicker configured={docker} pick={name => {
        if (targetInput.current) {
          targetInput.current.value = name;
          targetInput.current.focus();
        }
        if (nameInput.current && !nameInput.current.value.trim()) nameInput.current.value = name.slice(0, 100);
      }}/>}
      {kind === 'tcp' && <label>TCP port<input name="port" type="number" min="1" max="65535" required defaultValue={existing?.port ?? 443}/></label>}
      {kind === 'ai' && <>
        <label>{existing?.has_token ? 'Replace bearer token' : 'Bearer token (optional)'}<input name="secret" type="password" autoComplete="new-password" maxLength={4096}/></label>
        {existing?.has_token && <label className="inline"><input name="clear" type="checkbox"/> Remove stored token</label>}
      </>}
      <div className="form-pair">
        <label>Priority<select name="priority" defaultValue={existing?.priority}><option value="essential">Essential</option><option value="experimental">Experimental</option></select><small>Essential checks appear in the main summary. Use Experimental for temporary checks.</small></label>
        {kind === 'node' && existing?.id !== 'local' && <label>Mark stale after (seconds)<input name="stale_after" type="number" min="15" max="86400" required defaultValue={existing?.stale_after ?? 60}/></label>}
      </div>
      {kind !== 'node' && <>
        <div className="form-pair">
          <label>Interval (seconds)<input name="interval" type="number" min="5" max="86400" required defaultValue={existing?.interval ?? 30}/></label>
          <label>Timeout (seconds)<input name="timeout" type="number" min="0.1" max="30" step="0.1" required defaultValue={existing?.timeout ?? 3}/></label>
          <label>Group (optional)<input name="group" maxLength={100} defaultValue={existing?.group}/></label>
          <label>Node (optional)<select name="node" defaultValue={existing?.node ?? ''}><option value="">None</option>{nodes.map(node => <option key={node.id} value={node.id}>{node.name}</option>)}</select></label>
        </div>
        <label>Link to open (optional)<input type="url" name="open_url" defaultValue={existing?.open_url}/><small>Optional browser-facing link. It can differ from the probe address.</small></label>
      </>}
      <div className="actions">
        <button className="primary">{busy ? 'Working…' : 'Save'}</button>
        {kind === 'ai' && <button value="check">Save and test connection</button>}
        {back && <button type="button" onClick={back}>Back</button>}
        {cancel && <button type="button" className="quiet" onClick={cancel}>Skip</button>}
        {finish && <button type="button" className="quiet" onClick={finish}>Finish setup now</button>}
      </div>
    </fieldset>
  </form>;
}

function TokenPanel({owner, csrf, activeLabel}: {owner: string; csrf: string; activeLabel: string}) {
  const [active, setActive] = useState<boolean>();
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    request<{active: boolean}>(`/tokens/${owner}`).then(result => setActive(result.active)).catch(err => setError(err.message));
  }, [owner]);
  async function change(revoke: boolean) {
    setError(''); setNote(''); setToken(''); setBusy(true);
    try {
      const value = Array.from(crypto.getRandomValues(new Uint8Array(32)), byte => byte.toString(16).padStart(2, '0')).join('');
      await request(`/tokens/${owner}`, revoke ? 'DELETE' : 'PUT', revoke ? undefined : {token: value}, csrf);
      setActive(!revoke);
      if (!revoke) setToken(value);
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }
  const shell = (value: string) => "'" + value.replaceAll("'", "'\\''") + "'";
  const snippet = owner === 'external' ? token : `HUB_NODE_TOKEN=${shell(token)} python3 -m backend.agent --hub ${shell(location.origin)} --node ${shell(owner)}`;
  return <section className="token">
    <h3>{activeLabel}</h3>
    <p>{active === undefined ? 'Checking token…' : active ? 'A token is active.' : 'No active token.'}</p>
    <div className="actions">
      <button disabled={busy || active === undefined} onClick={() => void change(false)}>{active ? 'Rotate token' : 'Create token'}</button>
      {active && <button disabled={busy} onClick={() => void change(true)}>Revoke token</button>}
    </div>
    {token && <label>{owner === 'external' ? 'Copy the token now. It is shown once.' : 'Copy this command once. Use a hub address reachable from the remote node.'}
      <textarea readOnly value={snippet} onFocus={event => event.currentTarget.select()}/>
      <button onClick={() => {
        if (!navigator.clipboard) { setNote('Select the text and copy it manually.'); return; }
        void navigator.clipboard.writeText(snippet).then(() => setNote('Copied.')).catch(() => setNote('Select the text and copy it manually.'));
      }}>Copy</button>
    </label>}
    {note && <p role="status">{note}</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}

function App() {
  const [session, setSession] = useState<Session>();
  const [entries, setEntries] = useState<Entry[]>();
  const [step, setStep] = useState(0);
  const [page, setPage] = useState<Page>('overview');
  const [docker, setDocker] = useState<boolean>();
  const [health, setHealth] = useState('Checking hub');
  const [refreshing, setRefreshing] = useState(false);
  const pendingRefresh = useRef<Promise<void> | null>(null);
  const [selected, setSelected] = useState<string>();
  const [editor, setEditor] = useState<{kinds: Kind[]; entry?: Entry}>();
  const [error, setError] = useState('');
  const [refreshError, setRefreshError] = useState('');
  const [busy, setBusy] = useState(false);
  const [restoreFile, setRestoreFile] = useState<File>();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [notice, setNotice] = useState('');
  const csrf = session?.csrf;
  const refresh = useCallback(() => {
    if (pendingRefresh.current) return pendingRefresh.current;
    setRefreshing(true);
    const signal = AbortSignal.timeout(8000);
    const inventory = fetch('/api/entries', {signal}).then(async response => {
      if (response.status === 401) {
        setSession({configured: true, csrf: null});
        setEntries(undefined);
        setSelected(undefined);
        setEditor(undefined);
        setRestoreFile(undefined);
        setStep(0);
        setPage('overview');
        setNotice('Your session expired. Sign in again.');
        return;
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setEntries(await response.json());
      setDocker(response.headers.get('X-Hub-Docker-Configured') === 'true');
      setRefreshError('');
    }).catch(err => setRefreshError(err.message));
    const healthCheck = fetch('/healthz', {signal}).then(async response => {
      const result = await response.json();
      setHealth(!response.ok ? 'Scheduler unavailable' : result.scheduler === 'running'
        ? 'Scheduler running' : result.scheduler === 'disabled' ? 'Scheduler disabled' : 'Hub online');
    }).catch(() => setHealth('Hub health unavailable'));
    pendingRefresh.current = Promise.all([inventory, healthCheck]).then(() => {}).finally(() => {
      pendingRefresh.current = null;
      setRefreshing(false);
    });
    return pendingRefresh.current;
  }, []);
  const loadSession = useCallback(() => {
    setError('');
    request<Session>('/session').then(setSession).catch(err => setError(err.message));
  }, []);
  useEffect(() => { loadSession(); }, [loadSession]);
  useEffect(() => {
    if (!csrf) return;
    void refresh();
    const timer = setInterval(() => void refresh(), 5000);
    return () => clearInterval(timer);
  }, [csrf, refresh]);

  async function action(run: () => Promise<void>) {
    setBusy(true); setError('');
    try { await run(); }
    catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }
  function close() { setSelected(undefined); setEditor(undefined); setConfirmDelete(false); setError(''); }
  async function save(config: Config, check: boolean, existing?: Entry) {
    const saved = await request<Entry>(existing ? `/entries/${existing.id}` : '/entries', existing ? 'PUT' : 'POST', config, csrf);
    if (check) await request(`/entries/${saved.id}/check`, 'POST', undefined, csrf);
    await pendingRefresh.current;
    await refresh();
    setEditor(undefined);
    if (check || (config.kind === 'node' && !existing)) setSelected(saved.id);
  }
  const errorLine = error && <p role="alert" className="error">{error}</p>;
  const nodes = entries?.filter(entry => entry.kind === 'node') ?? [];
  const selectedEntry = entries?.find(entry => entry.id === selected);
  const finish = () => { setError(''); setStep(0); };
  const local = nodes.find(node => node.id === 'local');
  const open = (id: string) => { setError(''); setSelected(id); };
  const navigate = (next: Page) => { close(); setPage(next); };
  const signOut = () => void action(async () => {
    await request('/logout', 'POST', undefined, csrf);
    await pendingRefresh.current;
    close(); setEntries(undefined); setSession({configured: true, csrf: null}); setPage('overview');
  });
  const shell = Boolean(csrf && !step);
  const add = (kinds: Kind[]) => { setError(''); setEditor({kinds}); };

  const content = <>
      {!session ? <section className="narrow"><h1>HomeLab Hub 2</h1>{error ? <>{errorLine}<button onClick={loadSession}>Retry</button></> : <p role="status">Loading hub…</p>}</section>
      : !csrf ? <section className="narrow auth">
        <h1>{session.configured ? 'Sign in' : 'Set up your hub'}</h1>
        <p className="muted">{session.configured ? 'Enter your local admin password.' : 'Step 1 of 4 · Create the local admin account.'}</p>
        <form className="form" onSubmit={event => {
          event.preventDefault();
          const password = new FormData(event.currentTarget).get('password');
          void action(async () => {
            const result = await request<Session>(session.configured ? '/login' : '/setup', 'POST', {password});
            setSession(result);
            if (!session.configured) setStep(2);
          });
        }}>
          <label>Password<input required name="password" type="password" minLength={12} maxLength={256} autoComplete={session.configured ? 'current-password' : 'new-password'}/></label>
          {!session.configured && <p className="muted">Use at least 12 characters.</p>}
          {errorLine}<button className="primary" disabled={busy}>{session.configured ? 'Sign in' : 'Create admin'}</button>
        </form>
        {notice && <p role="status">{notice}</p>}
      </section>
      : step ? <section className="narrow">
        <p className="muted">Step {step} of 4</p>
        <h1>{step === 2 ? 'Confirm your local node' : step === 3 ? 'Add your first service' : 'Add a local AI endpoint'}</h1>
        {step === 4 && <p className="muted">The hub reads the endpoint’s model list.</p>}
        {step === 2 && !local ? <p role="status">Loading local node…</p> :
          <EntryForm key={step} kinds={step === 2 ? ['node'] : step === 3 ? ['http', 'tcp'] : ['ai']}
            existing={step === 2 ? local : undefined} nodes={nodes} busy={busy} finish={finish}
            back={step === 3 ? () => { setError(''); setStep(step - 1); } : undefined}
            cancel={() => {setError(''); if (step === 4) finish(); else setStep(step + 1);}}
            save={(config, check) => void action(async () => {
              await save(config, check, step === 2 ? local : undefined);
              if (step === 4) finish(); else setStep(step + 1);
            })}/>}
        {errorLine}
      </section>
      : page === 'settings' ? <>
        <h1>Settings</h1>
        <div className="settings">
          {!restoreFile && errorLine}
          <section><h2>Backup and restore</h2><p>Backups preserve inventory, the admin password hash, and readings.</p>
            <p><strong>Backups exclude sessions, read-only API tokens, remote node tokens, and AI endpoint bearer tokens.</strong> After restoring, re-enter AI endpoint bearer tokens and reissue remote node and read-only API tokens.</p>
            <div className="actions"><a className="button" href="/api/backup" download>Export backup</a><a className="button" href="/api/config.yaml" download>Export YAML</a></div>
            <p className="muted export-note">YAML is export-only. It contains configuration as entered, without stored secrets or readings.</p>
            <form className="form restore" onSubmit={event => {
              event.preventDefault();
              const file = new FormData(event.currentTarget).get('backup');
              if (file instanceof File && file.size) setRestoreFile(file);
            }}><label>Restore a backup<input name="backup" type="file" accept=".sqlite" required/></label><button>Review restore</button></form>
          </section>
          <TokenPanel owner="external" csrf={csrf} activeLabel="Read-only API token"/>
        </div>
      </> : <>
        <div className="page-title"><div><h1>{pages[page].title}</h1><p className="muted">{pages[page].subtitle}</p></div>
          {pages[page].kinds &&
            <button className="primary" onClick={() => add(pages[page].kinds!)}>{pages[page].action}</button>}
        </div>
        {!selected && !editor && errorLine}
        {refreshError && <p role="alert" className="error">Could not refresh inventory. {refreshError} {entries && 'Showing the previous snapshot.'}</p>}
        {!entries ? <p role="status">{refreshError ? 'Inventory unavailable.' : 'Loading inventory…'}</p> :
          page === 'overview' ? <Overview entries={entries} docker={docker} open={open}/> :
            <Inventory key={page} page={page} entries={entries} docker={docker} open={open}/>}
      </>}
      {csrf && editor && <Drawer title={editor.entry ? 'Edit entry' : `Add ${editor.kinds[0] === 'node' ? 'remote node' : editor.kinds[0] === 'ai' ? 'endpoint' : editor.kinds[0] === 'docker' ? 'container check' : 'service'}`} close={close}>
        <EntryForm existing={editor.entry} kinds={editor.kinds} nodes={nodes} busy={busy} docker={docker}
          save={(config, check) => void action(() => save(config, check, editor.entry))}/>
        {errorLine}
      </Drawer>}
      {csrf && selectedEntry && !editor && <Drawer title={selectedEntry.name} close={close}>
        <EntryDetails entry={selectedEntry} actions={<>
        <div className="actions">
          {(selectedEntry.kind !== 'node' || selectedEntry.id === 'local') && <button className="primary" disabled={busy} onClick={() => void action(async () => {
            await request(`/entries/${selectedEntry.id}/check`, 'POST', undefined, csrf); await refresh();
          })}>{selectedEntry.kind === 'ai' ? 'Test connection' : 'Check now'}</button>}
          <button onClick={() => {setError(''); setEditor({kinds: [selectedEntry.kind], entry: selectedEntry});}}>Edit</button>
          {selectedEntry.open_url && <a className="button" href={selectedEntry.open_url} target="_blank" rel="noopener noreferrer">Open ↗</a>}
          {selectedEntry.id !== 'local' && <button className="quiet" onClick={() => setConfirmDelete(true)}>Delete</button>}
        </div>
        {confirmDelete && <div className="confirmation"><p>Delete {selectedEntry.name} and its last reading?</p><div className="actions">
          <button disabled={busy} onClick={() => void action(async () => {
            await request(`/entries/${selectedEntry.id}`, 'DELETE', undefined, csrf); close(); await refresh();
          })}>Confirm deletion</button><button onClick={() => setConfirmDelete(false)}>Cancel</button></div></div>}
        </>}/>
        {selectedEntry.kind === 'node' && selectedEntry.id !== 'local' && <TokenPanel key={selectedEntry.id} owner={selectedEntry.id} csrf={csrf} activeLabel="Agent token"/>}
        {errorLine}
      </Drawer>}
      {csrf && restoreFile && <Drawer title="Restore backup" close={() => {setRestoreFile(undefined); setError('');}}>
        <p>Restore {restoreFile.name}? This replaces the current inventory, readings, and admin password. Sign in afterward with the password from the backup. Re-enter AI endpoint bearer tokens and reissue remote node and read-only API tokens.</p>
        {errorLine}<button className="primary" disabled={busy} onClick={() => void action(async () => {
          await request('/restore', 'POST', restoreFile, csrf); setRestoreFile(undefined);
          await pendingRefresh.current;
          setEntries(undefined); setSession({configured: true, csrf: null}); setPage('overview'); setNotice('Backup restored. Sign in to view your inventory.');
        })}>{busy ? 'Restoring…' : 'Restore and sign out'}</button>
      </Drawer>}
  </>;
  return <>
    <a className="skip" href="#main">Skip to content</a>
    {shell ? <ConsoleShell page={page} navigate={navigate} health={health} refreshing={refreshing}
      refresh={() => void refresh()} signOut={signOut}>{content}</ConsoleShell> :
      <main id="main" className="setup" tabIndex={-1}>{content}</main>}
  </>;
}

document.documentElement.dataset.theme = localStorage.getItem('hub-theme') || 'system';
createRoot(document.getElementById('root')!).render(<App/>);
