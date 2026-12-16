import { useCallback, useEffect, useMemo, useState } from "react";
import { api, MonitorOverview, MonitorRow } from "./api";
import { currentUsername, logout } from "./auth";

/** The site's root (/): the server monitor, for users with "System stats".
 *  Who uses which endpoint, when they last did and what, and who pokes at
 *  the server unknown -- read from nginx's access log (api/routers/monitor.py). */

export const isMonitorPage = window.location.pathname === "/";

const RANGES: { label: string; hours: number }[] = [
  { label: "1h", hours: 1 }, { label: "24h", hours: 24 }, { label: "7d", hours: 24 * 7 }, { label: "30d", hours: 24 * 30 }, { label: "60d", hours: 24 * 60 },
];
const KINDS: { key: string; label: string; hint: string }[] = [
  { key: "write", label: "Writes", hint: "anything but a read: saves, uploads, deletes" },
  { key: "read", label: "Reads", hint: "pages and data asked for" },
  { key: "poll", label: "Polling", hint: "asked over and over by open pages and apps" },
  { key: "static", label: "Static", hint: "scripts, styles, images" },
  { key: "probe", label: "Probes", hint: "no one known, asking for what isn't there, or failed sign-ins" },
  { key: "poke", label: "Pokes", hint: "an unknown name or the bare address: dropped" },
];
const REFRESH_MS = 15_000;

const num = (n: number) => n.toLocaleString();
function ago(ts: number | null | undefined, now: number): string {
  if (!ts) return "—";
  const s = Math.max(0, now - ts);
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}
const when = (ts: number) => new Date(ts * 1000).toLocaleString();
const statusClass = (s: number) => s >= 500 ? "mon-s5" : s >= 400 ? "mon-s4" : s >= 300 ? "mon-s3" : "mon-s2";

interface Filter { user?: string; ip?: string; endpoint?: string }

export function MonitorPage() {
  const [hours, setHours] = useState(24);
  const [data, setData] = useState<MonitorOverview | null>(null);
  const [error, setError] = useState<{ status?: number; text: string } | null>(null);
  const [kinds, setKinds] = useState<Set<string>>(new Set(["write", "read"]));
  const [filter, setFilter] = useState<Filter>({});
  const [rows, setRows] = useState<MonitorRow[] | null>(null);
  const [tick, setTick] = useState(0);
  const me = currentUsername();

  useEffect(() => { document.title = "Cyan House · Monitor"; }, []);
  useEffect(() => {
    const id = window.setInterval(() => { if (!document.hidden) setTick((t) => t + 1); }, REFRESH_MS);
    return () => window.clearInterval(id);
  }, []);
  useEffect(() => {
    let alive = true;
    api.monitor(hours)
      .then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => { if (alive) setError({ status: e?.status, text: String(e?.message ?? e) }); });
    return () => { alive = false; };
  }, [hours, tick]);
  useEffect(() => {
    let alive = true;
    api.monitorRequests(hours, [...kinds], filter)
      .then((r) => { if (alive) setRows(r.rows); })
      .catch(() => {});
    return () => { alive = false; };
  }, [hours, kinds, filter, tick]);

  const pickFilter = useCallback((f: Filter, ks?: string[]) => {
    setFilter(f);
    if (ks) setKinds(new Set(ks));
    document.getElementById("mon-requests")?.scrollIntoView({ behavior: "smooth" });
  }, []);

  if (error?.status === 403) {
    return (
      <div className="mon-page mon-center">
        <h2>Server monitor</h2>
        <p className="muted">{me} doesn't have the "System stats" permission.</p>
        <div className="mon-row"><a href="/ui/">Open Cyan House</a><button className="ghost" onClick={logout}>Sign out</button></div>
      </div>
    );
  }
  const now = data?.now ?? Math.floor(Date.now() / 1000);
  return (
    <div className="mon-page">
      <header className="mon-head">
        <h1>Cyan House <span className="muted">· server monitor</span></h1>
        <div className="mon-ranges" role="group" aria-label="Range">
          {RANGES.map((r) => (
            <button key={r.hours} className={"ghost" + (hours === r.hours ? " active" : "")} onClick={() => setHours(r.hours)}>{r.label}</button>
          ))}
        </div>
        <span className="mon-grow" />
        <span className="muted small">{data ? `updated ${new Date(data.now * 1000).toLocaleTimeString()}` : "loading…"}</span>
        <a className="ghost mon-link" href="/ui/">Cyan House</a>
        <button className="ghost" onClick={logout} title={`Signed in as ${me}`}>Sign out</button>
      </header>
      {error && <p className="error">{error.text}</p>}
      {data && <>
        <section className="mon-tiles">
          <Tile label="Requests" value={num(data.summary.requests)} />
          <Tile label="Addresses" value={num(data.summary.ips)} />
          <Tile label="Users" value={num(data.summary.users)} />
          <Tile label="Writes" value={num(data.summary.writes)} />
          <Tile label="Server errors" value={num(data.summary.errors)} warn={data.summary.errors > 0} />
          <Tile label="Unknown pokes" value={num(data.summary.suspect)} sub={`${num(data.summary.suspect_ips)} addresses`}
                warn={data.summary.suspect > 0} />
        </section>

        <section className="mon-card">
          <h3>Activity <span className="muted small">what people did (reads and writes) per {stepLabel(data.step)}</span></h3>
          <Timeline data={data} />
        </section>

        <section className="mon-endpoints">
          {data.endpoints.map((e) => (
            <button key={e.endpoint} className={"mon-card mon-endpoint" + (filter.endpoint === e.endpoint ? " active" : "")}
                    onClick={() => pickFilter(filter.endpoint === e.endpoint ? {} : { endpoint: e.endpoint },
                                              e.endpoint === "unknown" ? ["poke"] : undefined)}>
              <span className="mon-ep-name">{e.label}</span>
              <span className="mon-ep-num">{num(e.requests)}</span>
              <span className="muted small">{num(e.ips)} addr · {e.failed ? `${num(e.failed)} failed · ` : ""}{ago(e.last, now)}</span>
              {e.users.length > 0 && <span className="mon-chips">{e.users.map((u) => <span key={u} className="mon-chip">{u}</span>)}</span>}
            </button>
          ))}
        </section>

        <section className="mon-card">
          <h3>People</h3>
          <People data={data} now={now} onPick={(u) => pickFilter({ user: u }, ["write", "read"])} />
        </section>

        <section className="mon-card">
          <h3>Unknown visitors <span className="muted small">unknown names, scanners, failed sign-ins</span></h3>
          <Suspects data={data} now={now} onPick={(ip) => pickFilter({ ip }, ["poke", "probe", "read", "write"])} />
        </section>
      </>}

      <section className="mon-card" id="mon-requests">
        <h3>Requests</h3>
        <div className="mon-row mon-wrap">
          {KINDS.map((k) => (
            <label key={k.key} className="mon-kind" title={k.hint}>
              <input type="checkbox" checked={kinds.has(k.key)}
                     onChange={(e) => setKinds((s) => { const n = new Set(s); if (e.target.checked) n.add(k.key); else n.delete(k.key); return n; })} />
              {k.label}
            </label>
          ))}
          <span className="mon-grow" />
          {(["user", "ip", "endpoint"] as const).map((k) => filter[k] && (
            <button key={k} className="mon-chip mon-chip-x" onClick={() => setFilter((f) => ({ ...f, [k]: undefined }))}>
              {k}: {filter[k]} ✕
            </button>
          ))}
        </div>
        <Requests rows={rows} now={now} onPick={pickFilter} />
      </section>
    </div>
  );
}

function stepLabel(s: number) {
  return s === 300 ? "5 minutes" : s === 3600 ? "hour" : s === 21600 ? "6 hours" : "day";
}

function Tile({ label, value, sub, warn }: { label: string; value: string; sub?: string; warn?: boolean }) {
  return (
    <div className={"mon-card mon-tile" + (warn ? " warn" : "")}>
      <span className="muted small">{label}</span>
      <span className="mon-tile-num">{value}</span>
      {sub && <span className="muted small">{sub}</span>}
    </div>
  );
}

/** One series, so no legend: the title names it. Bars from the baseline, a
 *  tooltip on each (the whole column is its target). */
function Timeline({ data }: { data: MonitorOverview }) {
  const [hover, setHover] = useState<number | null>(null);
  const buckets = useMemo(() => {
    const by = new Map(data.timeline.map((b) => [b.t, b]));
    const out = [];
    const start = Math.floor(data.since / data.step) * data.step;
    for (let t = start; t <= data.now; t += data.step) out.push(by.get(t) ?? { t, requests: 0, activity: 0, suspect: 0 });
    return out;
  }, [data]);
  const max = Math.max(1, ...buckets.map((b) => b.activity));
  const W = 1000, H = 140, gap = 2;
  const bw = W / buckets.length;
  const h = hover !== null ? buckets[hover] : null;
  return (
    <div className="mon-chart">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" onMouseLeave={() => setHover(null)}>
        <line x1={0} x2={W} y1={H - 0.5} y2={H - 0.5} className="mon-axis" />
        {buckets.map((b, i) => {
          const bh = (b.activity / max) * (H - 6);
          return (
            <g key={b.t} onMouseEnter={() => setHover(i)}>
              <rect x={i * bw} y={0} width={bw} height={H} fill="transparent" />
              {bh > 0 && <rect x={i * bw + gap / 2} y={H - bh} width={Math.max(1, bw - gap)} height={bh} rx={Math.min(4, bw / 3)}
                               className={"mon-bar" + (hover === i ? " hover" : "")} />}
            </g>
          );
        })}
      </svg>
      <div className="mon-chart-foot muted small">
        <span>{new Date(data.since * 1000).toLocaleString()}</span>
        <span>{h ? `${new Date(h.t * 1000).toLocaleString()} · ${num(h.activity)} actions · ${num(h.requests)} requests in all${h.suspect ? ` · ${num(h.suspect)} unknown` : ""}`
                 : `peak ${num(max)}`}</span>
        <span>now</span>
      </div>
    </div>
  );
}

function People({ data, now, onPick }: { data: MonitorOverview; now: number; onPick: (u: string) => void }) {
  const active = new Map(data.users.map((u) => [u.user, u]));
  const quiet = data.ever.filter((e) => !active.has(e.user));
  return (
    <div className="mon-table-wrap">
      <table className="mon-table">
        <thead><tr><th>User</th><th>Last seen</th><th>Last action</th><th>Endpoints</th><th className="r">Requests</th><th className="r">Writes</th><th>Addresses</th></tr></thead>
        <tbody>
          {data.users.map((u) => (
            <tr key={u.user} onClick={() => onPick(u.user)} className="mon-click">
              <td><b>{u.user}</b>{u.only_inferred && <span className="muted small" title="only guessed from address and browser"> ~</span>}</td>
              <td title={when(u.last)}>{ago(u.last, now)}</td>
              <td className="mon-path">{u.last_op ? <><span className="mon-method">{u.last_op.method}</span> {u.last_op.path}</> : "—"}</td>
              <td>{u.endpoints.map((e) => <span key={e} className="mon-chip">{e}</span>)}</td>
              <td className="r">{num(u.requests)}</td>
              <td className="r">{num(u.writes)}</td>
              <td className="mon-ips">{u.ips.slice(0, 3).join(", ")}{u.ips.length > 3 ? ` +${u.ips.length - 3}` : ""}</td>
            </tr>
          ))}
          {quiet.map((e) => (
            <tr key={e.user} className="mon-quiet">
              <td>{e.user}</td>
              <td title={when(e.last_ts)}>{ago(e.last_ts, now)}</td>
              <td className="mon-path"><span className="mon-method">{e.last_method}</span> {e.last_path}</td>
              <td><span className="mon-chip">{e.last_endpoint}</span></td>
              <td className="r muted" colSpan={2}>{num(e.total)} in all</td>
              <td className="mon-ips">{e.last_ip}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Suspects({ data, now, onPick }: { data: MonitorOverview; now: number; onPick: (ip: string) => void }) {
  const [all, setAll] = useState(false);
  const list = all ? data.suspects : data.suspects.slice(0, 15);
  if (!data.suspects.length) return <p className="muted">No one in this range.</p>;
  return (
    <div className="mon-table-wrap">
      <table className="mon-table">
        <thead><tr><th>Address</th><th className="r">Requests</th><th>Last</th><th>Asked for</th><th>Status</th><th>Tried</th><th>User agent</th></tr></thead>
        <tbody>
          {list.map((s) => (
            <tr key={s.ip} onClick={() => onPick(s.ip)} className="mon-click">
              <td className="mon-ips">{s.ip}{s.known_user && <span className="mon-chip" title="this address was also used by">{s.known_user}</span>}</td>
              <td className="r">{num(s.requests)}</td>
              <td title={`first ${when(s.first)}\nlast ${when(s.last)}`}>{ago(s.last, now)}</td>
              <td className="mon-path">{s.hosts.filter((h) => h !== "-").map((h) => <span key={h} className="mon-chip">{h}</span>)}{s.paths.join("  ")}</td>
              <td>{s.statuses.map((c) => <span key={c} className={"mon-status " + statusClass(c)}>{c}</span>)}</td>
              <td>{s.claimed.map((c) => <span key={c} className="mon-chip warn">{c}</span>)}</td>
              <td className="mon-ua" title={s.ua}>{s.ua}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.suspects.length > 15 && (
        <button className="ghost small" onClick={() => setAll((a) => !a)}>{all ? "Fewer" : `All ${data.suspects.length}`}</button>
      )}
    </div>
  );
}

function Requests({ rows, now, onPick }: { rows: MonitorRow[] | null; now: number; onPick: (f: Filter, ks?: string[]) => void }) {
  if (!rows) return <p className="muted">Loading…</p>;
  if (!rows.length) return <p className="muted">Nothing.</p>;
  return (
    <div className="mon-table-wrap">
      <table className="mon-table mon-requests">
        <thead><tr><th>When</th><th>Who</th><th>Endpoint</th><th>Request</th><th>Status</th><th className="r">×</th><th className="r">Time</th></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td title={when(r.last_ts)}>{ago(r.last_ts, now)}</td>
              <td>
                {r.user
                  ? <button className="mon-linkbtn" onClick={() => onPick({ user: r.user })} title={r.inferred ? "guessed from address and browser" : r.ip}>
                      {r.inferred ? <i>{r.user}~</i> : r.user}
                    </button>
                  : <button className="mon-linkbtn mon-ips" onClick={() => onPick({ ip: r.ip })}>{r.ip}</button>}
                {r.claimed && <span className="mon-chip warn" title="tried to sign in as">{r.claimed}</span>}
              </td>
              <td><span className="mon-chip">{r.endpoint}</span>{r.host !== "-" && !r.host.startsWith("cyanhouse") && <span className="muted small"> {r.host}</span>}</td>
              <td className="mon-path" title={r.ua}><span className="mon-method">{r.method}</span> {r.path}</td>
              <td><span className={"mon-status " + statusClass(r.status)}>{r.status}</span></td>
              <td className="r">{r.n > 1 ? num(r.n) : ""}</td>
              <td className="r muted">{r.rt_max >= 1 ? `${r.rt_max.toFixed(1)}s` : `${Math.round(r.rt_max * 1000)}ms`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
