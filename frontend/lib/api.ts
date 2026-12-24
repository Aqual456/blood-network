export type User = { id: string; email: string; role: "HOSPITAL" | "BLOOD_BANK" | "ADMIN"; org_name: string };
export class ApiError extends Error {
  constructor(public status: number, public code: string, detail: string) { super(detail); }
}

// The access token lives in memory only, so injected script cannot read it from storage later.
let token: string | null = null;
let me: User | null = null;
let pending: Promise<User | null> | null = null;

async function parse(r: Response) {
  if (r.status === 204) return null;
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const first = body.errors?.[0];
    throw new ApiError(r.status, body.code ?? "error", first ? `${first.field}: ${first.message}` : (body.detail ?? "The server could not be reached."));
  }
  return body;
}

/** Refresh tokens are single-use, and replaying one ends the session. So refresh once per tab
 *  (shared promise) and one tab at a time (Web Lock). */
export function refresh(): Promise<User | null> {
  pending ??= (async () => {
    const run = async () => {
      const r = await fetch("/api/v1/auth/refresh", { method: "POST" });
      if (!r.ok) { token = null; me = null; return null; }
      const s = await r.json();
      token = s.access_token;
      return (me = s.user as User);
    };
    try { return await (navigator.locks ? navigator.locks.request("bn-refresh", run) : run()); }
    catch { return null; }
    finally { pending = null; }
  })();
  return pending;
}

/** Moving between pages keeps the session; only a full page load needs the cookie. */
export const session = async () => (token && me ? me : refresh());

export async function login(email: string, password: string): Promise<User> {
  const s = await parse(await fetch("/api/v1/auth/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ email, password }) }));
  token = s.access_token;
  return (me = s.user);
}

export async function logout() {
  await fetch("/api/v1/auth/logout", { method: "POST" }).catch(() => {});
  token = null;
  me = null;
}

async function send(path: string, init: RequestInit = {}) {
  const go = () => fetch(`/api/v1${path}`, { ...init, headers: { ...(init.headers ?? {}), ...(token ? { authorization: `Bearer ${token}` } : {}) } });
  let r = await go();
  if (r.status === 401 && (await refresh())) r = await go();
  return r;
}

export const get = async <T,>(path: string): Promise<T> => parse(await send(path));
export const post = async <T,>(path: string, body?: unknown, headers: Record<string, string> = {}, method = "POST"): Promise<T> =>
  parse(await send(path, { method, headers: { "content-type": "application/json", ...headers }, body: body === undefined ? undefined : JSON.stringify(body) }));

/** Reads a streamed answer, one JSON object per line. */
export async function lines<T>(path: string, on: (x: T) => void) {
  const r = await send(path, { method: "POST" });
  if (!r.ok || !r.body) return void (await parse(r));
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
  for (let buf = ""; ; ) {
    const { value, done } = await reader.read();
    if (done) return;
    const parts = (buf + value).split("\n");
    buf = parts.pop() ?? "";
    for (const p of parts) if (p) on(JSON.parse(p));
  }
}

/** Server-sent events over fetch: EventSource cannot send an Authorization header. */
export function stream(onEvent: (e: FeedEvent) => void, onState: (live: boolean) => void): () => void {
  const ctl = new AbortController();
  let last: string | null = null;
  (async () => {
    while (!ctl.signal.aborted) {
      try {
        const r = await send("/ops/stream", { signal: ctl.signal, headers: last ? { "Last-Event-ID": last } : {} });
        if (!r.ok || !r.body) throw new Error("stream refused");
        onState(true);
        const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
        let buf = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += value;
          const parts = buf.split("\n\n");
          buf = parts.pop() ?? "";
          for (const p of parts) {
            const id = p.match(/^id: (.*)$/m)?.[1], data = p.match(/^data: (.*)$/m)?.[1];
            if (id) last = id;
            if (data) onEvent(JSON.parse(data));
          }
        }
      } catch { /* reconnect below; Last-Event-ID replays what was missed */ }
      if (ctl.signal.aborted) return;
      onState(false);
      await new Promise((ok) => setTimeout(ok, 2000));
    }
  })();
  return () => ctl.abort();
}

export type FeedEvent = { id: number; event_type: string; entity_id: string; correlation_id: string; occurred_at: string; is_simulated: boolean; payload: Record<string, any> };
export type Cover = { id: number; name: string; state: string; lat: number; lon: number; grp: string; stock: number; daily_demand: number; days_cover: number; note?: string; level: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL" };
export type BankPin = { id: string; name: string; district: string; state: string; lat: number; lon: number; is_operational: boolean; available: number };
export type MapData = { banks: BankPin[]; districts: Cover[]; cover: Cover[]; thresholds_days: { critical: number; high: number; medium: number } };

export type Message = { seq: number; id: string; audience: "HOSPITAL" | "BLOOD_BANK" | "NATIONAL" | "REGION" | "USER"; priority: "EMERGENCY" | "HIGH" | "NORMAL"; recipient_name: string; recipient_email: string; subject: string; body: string; is_simulated: boolean; status: "QUEUED" | "SENDING" | "DELIVERED" | "FAILED" | "IN_APP"; attempts: number; last_error: string | null; created_at: string; delivered_at: string | null; took_ms: number | null };
export type Messages = { items: Message[]; stats: { delivered: number; waiting: number; failed: number; emergencies: number; median_ms: number | null; waiting_because: string | null }; via_n8n: boolean; links: { n8n: string; inbox: string } | null };
