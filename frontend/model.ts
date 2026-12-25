export type Kind = 'node' | 'http' | 'tcp' | 'docker' | 'ai';
export type Config = {
  kind: Kind; name: string; priority: 'essential' | 'experimental'; group: string;
  node: string | null; target: string; port?: number; interval: number; timeout: number;
  stale_after: number; open_url: string; secret?: string;
};
export type Entry = Config & {
  id: string; state: string; since: string | null; attempted_at: string | null;
  last_known_at: string | null; age_seconds: number | null; has_token: boolean;
  detail: { reason?: string; diagnostic?: string; http_status?: number; latency_ms?: number };
  last_known: null | {
    scope?: string; memory_used?: number; memory_total?: number; disk_used?: number;
    disk_total?: number; load_1m?: number; models?: {id: string; context_length?: number}[];
    container_state?: string; health?: string; http_status?: number; result?: string;
  };
};
export type Session = {configured: boolean; csrf: string | null};
export const labels: Record<Kind, string> = {node: 'Node', http: 'HTTP(S)', tcp: 'TCP', docker: 'Docker', ai: 'OpenAI-compatible'};
export const states: Record<string, string> = {
  unknown: 'Awaiting first reading', ok: 'Healthy', stale: 'Stale', unreachable: 'Unreachable',
  error: 'Check failed', auth_failed: 'Authentication failed', models_listed: 'Models listed',
  no_models: 'Reachable, no model listed', degraded: 'Container needs attention', not_reported: 'Not reported',
};
export const good = new Set(['ok', 'models_listed']);
export const neutral = new Set(['unknown', 'not_reported']);

