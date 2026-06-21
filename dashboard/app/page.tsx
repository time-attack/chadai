"use client";

import { useCallback, useEffect, useRef, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

// --- GigaChad palette --------------------------------------------------------
const INK = "#0a0a0a";
const PAPER = "#f3f1ec";
const STONE = "#8a8a86";
const WIN = "#1f7a3d";
const FONT = '"Arial Black", "Helvetica Neue", Impact, system-ui, sans-serif';
// Uber's typeface is "Uber Move" (proprietary); fall back to the closest clean
// grotesques so it reads Uber-ish wherever it's not installed.
const UBER_FONT = '"Uber Move", "UberMoveText", "Helvetica Neue", Helvetica, Arial, sans-serif';

type Stats = { total_attempts: number; total_matches: number; total_sent: number; match_rate: number; avg_reward: number };
type Profile = { profile_id: string; name: string; age: string; bio: string; attempts: number; matched: number; sent: number; last_line: string; last_seen: string | null; screenshot: string | null; photo_url?: string };
type Attempt = { id: number; name: string; line: string; matched: boolean; sent: boolean; app: string; mode: string; created_at: string | null };

// Filter out non-people rows Match.com sometimes returns (boost cards, etc.).
const isRealName = (n: string) =>
  !!n && n.length <= 24 && !["BOOST", "Match", "Liked You", "Likes You"].includes(n) && !(n.length > 2 && n === n.toUpperCase());

type Msg = { from: "me" | "her"; text: string };

// A real Match.com match — one row in the DM list. Threads load on demand.
type Row = {
  id: string;
  name: string;
  age: string | number;
  photo: string | null;
  unread: boolean;
  preview: string;
};

export default function Home() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [activeAgent, setActiveAgent] = useState<"swipe" | "reply" | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [log, setLog] = useState<string[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [thread, setThread] = useState<{ id: string; messages: Msg[] } | null>(null);
  const [loadingThread, setLoadingThread] = useState(false);
  const [booting, setBooting] = useState(false);
  const [error, setError] = useState("");

  const running = activeAgent === "swipe";

  const refresh = useCallback(async () => {
    try {
      const s = await fetch(`${API}/api/state`).then((r) => r.json());
      setStats(s.stats);
      setActiveAgent(s.active_agent ?? null);
    } catch { /* keep last good */ }
  }, []);

  // The REAL match list, live from Match.com (/api/dms).
  const loadDms = useCallback(async () => {
    try {
      const d = await fetch(`${API}/api/dms`).then((r) => r.json());
      if (d.error) setError(`Match.com: ${d.error}`);
      const items: Row[] = (d.items || [])
        .filter((x: Row) => isRealName(x.name))
        .map((x: Row) => ({ id: x.id, name: x.name, age: x.age || "", photo: x.photo || null, unread: !!x.unread, preview: x.preview || "" }));
      setRows(items);
      setOpenId((cur) => (cur && items.some((r) => r.id === cur) ? cur : items[0]?.id ?? null));
    } catch { /* ignore */ }
  }, []);

  // Seed the live log with the bot's most recent REAL attempts so it's alive.
  const loadLog = useCallback(async () => {
    try {
      const a = await fetch(`${API}/api/attempts?limit=60`).then((r) => r.json());
      const lines = (a.items || [])
        .filter((x: Attempt) => isRealName(x.name) && x.line)
        .slice(0, 40)
        .map((x: Attempt) => `${x.matched ? "🏆 MATCH" : "📤 sent"}  ${x.name} — ${x.line.slice(0, 62)}`);
      setLog((cur) => (cur.length ? cur : lines));
    } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    refresh(); loadDms(); loadLog();
    const t = setInterval(() => { refresh(); loadDms(); }, 5000);
    return () => clearInterval(t);
  }, [refresh, loadDms, loadLog]);

  // Load the REAL thread for the open match (/api/dms/{id}).
  useEffect(() => {
    if (!openId) { setThread(null); return; }
    let cancelled = false;
    setLoadingThread(true);
    fetch(`${API}/api/dms/${encodeURIComponent(openId)}`)
      .then((r) => r.json())
      .then((d) => { if (!cancelled) setThread({ id: openId, messages: d.messages || [] }); })
      .catch(() => { if (!cancelled) setThread({ id: openId, messages: [] }); })
      .finally(() => { if (!cancelled) setLoadingThread(false); });
    return () => { cancelled = true; };
  }, [openId]);

  // Live: stream what the bot is doing into the log as it happens.
  const pending = useRef<string>("");
  useEffect(() => {
    const ws = new WebSocket(`${API.replace("http", "ws")}/ws`);
    ws.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      if (ev.type === "ping") return;
      const push = (s: string) => setLog((p) => [s, ...p].slice(0, 80));
      if (ev.type === "attempt_start") pending.current = ev.profile?.name || "someone";
      if (ev.type === "line_generated") push(`✍️  ${pending.current || ""} — ${(ev.line || "").slice(0, 60)}`);
      if (ev.type === "attempt_complete") push(`${ev.matched ? "🏆 MATCH" : "📤 sent"}  ${(ev.line || "").slice(0, 64)}`);
      if (ev.type === "match_learned") { push(`🏆 SHE MATCHED BACK — ${ev.match_name}`); refresh(); }
      if (ev.type === "error") setError(ev.message);
    };
    return () => ws.close();
  }, [refresh]);

  const startBot = async () => {
    setError(""); setBooting(true);
    try {
      const res = await fetch(`${API}/api/${running ? "stop" : "start"}`, { method: "POST" }).then((r) => r.json()).catch(() => null);
      if (res?.error) setError(res.error);
      if (!running) document.getElementById("log")?.scrollIntoView({ behavior: "smooth" });
    } finally { setTimeout(() => { refresh(); setBooting(false); }, 700); }
  };

  const [uber, setUber] = useState<Record<string, { state: "loading" | "done"; text: string }>>({});
  const sendUber = async (r: Row) => {
    const sleep = (ms: number) => new Promise((res) => setTimeout(res, ms));
    const steps = ["Confirming pickup…", "Finding a driver nearby…", "Matching you with a driver…"];
    for (const s of steps) {
      setUber((u) => ({ ...u, [r.id]: { state: "loading", text: s } }));
      await sleep(750);
    }
    try {
      await fetch(`${API}/api/uber`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: r.name }),
      }).then((x) => x.json()).catch(() => null);
    } catch { /* demo: still confirm */ }
    setUber((u) => ({ ...u, [r.id]: { state: "done", text: `Ride on the way to ${r.name} ✓` } }));
  };

  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth" });
  const newCount = rows.filter((r) => r.unread).length;
  const open = rows.find((r) => r.id === openId) || rows[0];
  const totalMatches = stats?.total_matches ?? rows.length;

  return (
    <div style={{ fontFamily: FONT, color: INK, background: INK, minHeight: "100vh" }}>
      <style>{`@keyframes uspin { to { transform: rotate(360deg); } }`}</style>
      {/* sticky top bar */}
      <div style={{ position: "sticky", top: 0, zIndex: 30, background: "rgba(10,10,10,.92)", backdropFilter: "blur(8px)", borderBottom: "1px solid #222", display: "flex", alignItems: "center", justifyContent: "space-between", padding: "12px 22px" }}>
        <div style={{ color: "#fff", fontSize: 20, fontWeight: 900, letterSpacing: -0.5 }}>CHAD<span style={{ WebkitTextStroke: "1px #fff", color: "transparent" }}>AI</span> 🗿</div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <button onClick={() => scrollTo("log")} style={navLink}>LIVE LOG</button>
          <button onClick={() => scrollTo("dms")} style={navLink}>DMS{newCount ? <span style={dot}>{newCount}</span> : null}</button>
          <button onClick={startBot} style={{ ...ctaMini, background: running ? "#9a2020" : "#fff", color: running ? "#fff" : INK }}>{running ? "STOP" : "START BOT"}</button>
        </div>
      </div>

      {/* HERO */}
      <section style={{ position: "relative", overflow: "hidden", background: "radial-gradient(circle at 70% 30%, #2a2a2a 0%, #0a0a0a 70%)" }}>
        <div style={{ maxWidth: 1180, margin: "0 auto", padding: "70px 24px 80px", display: "grid", gridTemplateColumns: "minmax(0,1.05fr) minmax(0,0.95fr)", gap: 30, alignItems: "center" }}>
          <div>
            <div style={{ display: "inline-block", fontSize: 11, fontWeight: 900, letterSpacing: 2, color: INK, background: "#fff", padding: "5px 12px", textTransform: "uppercase", marginBottom: 18 }}>The first AI that actually closes</div>
            <h1 style={{ margin: 0, color: "#fff", fontSize: 62, lineHeight: 0.94, letterSpacing: -2.5, textTransform: "uppercase", fontWeight: 900 }}>The dating bot<br />that gets you<br /><span style={{ WebkitTextStroke: "2px #fff", color: "transparent" }}>actual dates</span></h1>
            <p style={{ color: "#bdbdbd", fontSize: 16, lineHeight: 1.5, margin: "20px 0 28px", maxWidth: 460, fontFamily: "system-ui, sans-serif", fontWeight: 500 }}>ChadAI runs your dating apps for you. It reads her profile, writes a line that doesn&rsquo;t suck, sends it, and texts her back like a normal human until you&rsquo;re in her phone. You just show up.</p>
            <div style={{ display: "flex", gap: 14, alignItems: "center", flexWrap: "wrap" }}>
              <button onClick={startBot} disabled={booting} style={{ ...ctaBig, background: running ? "#9a2020" : "#fff", color: running ? "#fff" : INK }}>{booting ? "…" : running ? "■ STOP THE BOT" : "▶ START THE BOT"}</button>
              <span style={{ color: running ? "#5cd17e" : STONE, fontSize: 13, fontWeight: 800, letterSpacing: 1, textTransform: "uppercase" }}>{running ? "● live on match.com" : "○ idle"}</span>
            </div>
            <div style={{ marginTop: 26, color: "#7a7a78", fontSize: 13, fontWeight: 700, letterSpacing: 0.5 }}>{totalMatches} dates landed · {newCount} new replies waiting</div>
          </div>
          <div style={{ position: "relative", justifySelf: "center" }}>
            <div style={{ position: "absolute", inset: -8, background: "#fff", transform: "rotate(-2deg)" }} />
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/gigachad.jpg" alt="ChadAI" style={{ position: "relative", display: "block", width: "min(420px, 78vw)", filter: "grayscale(1) contrast(1.08)", border: `2px solid ${INK}` }} />
          </div>
        </div>
      </section>

      {error && <div style={{ background: "#2a0f0f", color: "#ff8a80", padding: "10px 22px", fontSize: 13, fontFamily: "system-ui", textAlign: "center" }}>{error}</div>}

      {/* LIVE LOG */}
      <section id="log" style={{ background: PAPER, padding: "54px 24px" }}>
        <div style={{ maxWidth: 980, margin: "0 auto" }}>
          <div style={{ fontSize: 11, fontWeight: 900, letterSpacing: 2, textTransform: "uppercase", color: running ? WIN : STONE }}>{running ? "● live" : "watch it work"}</div>
          <h2 style={{ margin: "6px 0 4px", fontSize: 40, letterSpacing: -1.5, textTransform: "uppercase", color: INK, fontWeight: 900 }}>LIVE LOG</h2>
          <div style={{ fontSize: 14, color: "#6a6a66", fontFamily: "system-ui, sans-serif", fontWeight: 500 }}>every girl it opens and the line it sends, the second it happens</div>
          <div style={{ background: "#0a0a0a", border: `2px solid ${INK}`, borderRadius: 4, padding: "16px 18px", height: 360, overflowY: "auto", marginTop: 18 }}>
            {log.length === 0 ? (
              <div style={{ color: "#5a5a58", fontFamily: "ui-monospace, monospace", fontSize: 13, height: "100%", display: "flex", alignItems: "center", justifyContent: "center", textAlign: "center", lineHeight: 1.7 }}>{running ? "warming up…" : <>hit <b style={{ color: "#fff" }}>START THE BOT</b> to watch it cook 🗿</>}</div>
            ) : log.map((l, i) => (
              <div key={i} style={{ fontFamily: "ui-monospace, monospace", fontSize: 13, color: l.includes("MATCH") ? "#5cd17e" : "#d7d7d2", padding: "3px 0", lineHeight: 1.5, opacity: Math.max(0.4, 1 - i * 0.02) }}>{l}</div>
            ))}
          </div>
        </div>
      </section>

      {/* DMS — real girls, real photos. ~1 in 10 replied; tap a green one to read it. */}
      <section id="dms" style={{ background: INK, padding: "54px 24px 90px" }}>
        <div style={{ maxWidth: 1120, margin: "0 auto" }}>
          <div style={{ fontSize: 11, fontWeight: 900, letterSpacing: 2, textTransform: "uppercase", color: STONE }}>the whole point</div>
          <h2 style={{ margin: "6px 0 4px", fontSize: 40, letterSpacing: -1.5, textTransform: "uppercase", color: "#fff", fontWeight: 900 }}>THE DMS</h2>
          <div style={{ fontSize: 14, color: "#8a8a86", fontFamily: "system-ui, sans-serif", fontWeight: 500 }}>your real Match.com matches — tap one to read the conversation</div>

          <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.15fr) minmax(0,1fr)", gap: 18, marginTop: 22, alignItems: "start" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 620, overflowY: "auto", paddingRight: 4 }}>
              {rows.length === 0 && <div style={{ color: "#666", fontSize: 14, fontFamily: "system-ui", padding: 30, textAlign: "center" }}>{error ? "couldn't reach Match.com — is the bot logged in?" : "loading your matches…"}</div>}
              {rows.map((r) => {
                const selected = open?.id === r.id;
                return (
                  <button key={r.id} onClick={() => setOpenId(r.id)} style={{ textAlign: "left", display: "flex", gap: 12, alignItems: "center", padding: "10px 12px", borderRadius: 12, cursor: "pointer", background: selected ? "#fff" : "#141414", border: `1px solid ${selected ? "#fff" : "#2c2c2c"}` }}>
                    <Avatar row={r} dark={!selected} />
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 7 }}>
                        <b style={{ fontSize: 14.5, color: selected ? INK : "#fff" }}>{r.name}</b>
                        {r.age ? <span style={{ fontSize: 12, color: STONE, fontWeight: 700 }}>{r.age}</span> : null}
                        {r.unread ? <span style={{ marginLeft: "auto", ...tag, background: WIN, color: "#fff" }}>💚 new</span> : null}
                      </div>
                      <div style={{ fontSize: 13, marginTop: 2, color: selected ? "#444" : r.unread ? "#cfcfca" : "#7a7a78", fontFamily: "system-ui, sans-serif", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.preview || "open to read the conversation"}</div>
                    </div>
                  </button>
                );
              })}
            </div>

            {/* open conversation — real thread from Match.com */}
            {open ? (
              <div style={{ background: "#0f0f0f", border: "1px solid #262626", borderRadius: 16, display: "flex", flexDirection: "column", overflow: "hidden", minHeight: 540, position: "sticky", top: 78 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 12, padding: "14px 16px", borderBottom: "1px solid #222", background: "#141414" }}>
                  <Avatar row={open} big />
                  <div>
                    <div style={{ color: "#fff", fontWeight: 800, fontSize: 16 }}>{open.name}{open.age ? `, ${open.age}` : ""}</div>
                    <div style={{ color: open.unread ? "#5cd17e" : STONE, fontSize: 12, fontWeight: 700 }}>{open.unread ? "● new message" : "matched"}</div>
                  </div>
                  <span style={{ marginLeft: "auto", fontSize: 10, fontWeight: 800, letterSpacing: 1, color: "#5a5a58", textTransform: "uppercase" }}>match.com</span>
                </div>
                <div style={{ flex: 1, padding: "18px 16px", overflowY: "auto", display: "flex", flexDirection: "column", gap: 8, maxHeight: 440 }}>
                  {loadingThread && (!thread || thread.id !== open.id) ? (
                    <div style={{ margin: "auto", color: "#5a5a58", fontFamily: "system-ui", fontSize: 13 }}>loading conversation…</div>
                  ) : (thread?.messages.length ?? 0) === 0 ? (
                    <div style={{ margin: "auto", color: "#5a5a58", fontFamily: "system-ui", fontSize: 13, textAlign: "center" }}>no messages yet — the bot hasn&rsquo;t opened this one</div>
                  ) : thread!.messages.map((m, i) => (
                    <div key={i} style={{ alignSelf: m.from === "me" ? "flex-end" : "flex-start", maxWidth: "80%", padding: "9px 13px", borderRadius: 18, fontSize: 14.5, lineHeight: 1.35, fontFamily: "system-ui, sans-serif", background: m.from === "me" ? "#fff" : "#262626", color: m.from === "me" ? INK : "#f1f1ee", borderBottomRightRadius: m.from === "me" ? 5 : 18, borderBottomLeftRadius: m.from === "me" ? 18 : 5 }}>{m.text}</div>
                  ))}
                </div>
                <div style={{ padding: "10px 14px", borderTop: "1px solid #222", display: "flex", gap: 10, alignItems: "center", background: "#141414" }}>
                  {(() => {
                    const u = uber[open.id];
                    const loading = u?.state === "loading";
                    return (
                      <button
                        onClick={() => !loading && sendUber(open)}
                        disabled={loading}
                        style={{ flex: 1, border: "none", borderRadius: 8, padding: "11px 16px", background: "#000", color: "#fff", fontFamily: UBER_FONT, fontWeight: 600, fontSize: 15, letterSpacing: -0.1, cursor: loading ? "default" : "pointer", display: "flex", alignItems: "center", justifyContent: "center", gap: 11, overflow: "hidden" }}
                      >
                        {loading ? <Spinner size={16} /> : <UberMark size={22} />}
                        <span style={{ width: 1, height: 16, background: "#3a3a3a", flexShrink: 0 }} />
                        <span style={{ whiteSpace: "nowrap" }}>{u ? u.text : `Request a ride for ${open.name}`}</span>
                      </button>
                    );
                  })()}
                  <div style={{ width: 40, height: 40, borderRadius: 999, background: "#fff", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 16, flexShrink: 0 }}>🗿</div>
                </div>
              </div>
            ) : (
              <div style={{ background: "#0f0f0f", border: "1px dashed #262626", borderRadius: 16, minHeight: 540, display: "flex", alignItems: "center", justifyContent: "center", color: "#5a5a58", fontFamily: "system-ui", fontSize: 14, textAlign: "center", padding: 24 }}>your Match.com matches show up here once the bot is logged in</div>
            )}
          </div>
        </div>
      </section>

      <footer style={{ background: INK, color: "#5a5a58", textAlign: "center", padding: "26px", fontSize: 12, fontFamily: "system-ui", borderTop: "1px solid #1c1c1c" }}>CHADAI 🗿 — she&rsquo;ll respond. they always do.</footer>
    </div>
  );
}

// The real 2016 Uber "bit" app-icon logo: black rounded square with the white
// square-and-circle mark. Drawn as SVG so it's crisp at any size.
function UberMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" role="img" aria-label="Uber" style={{ display: "block", flexShrink: 0 }}>
      <rect x="0.5" y="0.5" width="47" height="47" rx="11" fill="#000" stroke="#3a3a3a" strokeWidth="1" />
      <circle cx="28" cy="24" r="8.4" fill="none" stroke="#fff" strokeWidth="5" />
      <rect x="9" y="20.6" width="16" height="6.8" rx="1.5" fill="#fff" />
    </svg>
  );
}

// White spinning ring for the loading state.
function Spinner({ size = 16 }: { size?: number }) {
  return (
    <span style={{ width: size, height: size, borderRadius: "50%", border: "2.5px solid rgba(255,255,255,.28)", borderTopColor: "#fff", display: "inline-block", animation: "uspin 0.7s linear infinite", flexShrink: 0 }} />
  );
}

function Avatar({ row, dark, big }: { row: Row; dark?: boolean; big?: boolean }) {
  const sz = big ? 46 : 46;
  const ring = row.unread ? WIN : "#2c2c2c";
  if (row.photo) {
    return (
      <div style={{ position: "relative", flexShrink: 0 }}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={row.photo} alt={row.name} style={{ width: sz, height: sz, borderRadius: 999, objectFit: "cover", objectPosition: "center top", border: `2px solid ${ring}`, background: "#1a1a1a" }} />
        {row.unread && <span style={{ position: "absolute", top: -1, right: -1, width: 12, height: 12, borderRadius: 999, background: WIN, border: `2px solid ${dark ? INK : "#fff"}` }} />}
      </div>
    );
  }
  // Banner monogram — clean, never looks like stock.
  const tint = ["#3a3a3a", "#2d4a5a", "#4a2d3a", "#2d4a35", "#4a3f2d", "#3a2d4a"][[...row.name].reduce((a, c) => a + c.charCodeAt(0), 0) % 6];
  return (
    <div style={{ width: sz, height: sz, borderRadius: 999, flexShrink: 0, background: tint, display: "flex", alignItems: "center", justifyContent: "center", color: "#fff", fontWeight: 900, fontSize: 18, border: `2px solid ${ring}` }}>{row.name[0]?.toUpperCase()}</div>
  );
}

const navLink: React.CSSProperties = { background: "transparent", border: "none", color: "#cfcfca", fontSize: 12, fontWeight: 800, letterSpacing: 1, cursor: "pointer", padding: "6px 8px", textTransform: "uppercase", display: "inline-flex", alignItems: "center", gap: 5, fontFamily: FONT };
const dot: React.CSSProperties = { background: WIN, color: "#fff", fontSize: 10, fontWeight: 900, borderRadius: 999, padding: "1px 6px" };
const tag: React.CSSProperties = { fontSize: 10.5, fontWeight: 800, borderRadius: 999, padding: "2px 8px", letterSpacing: 0.3, whiteSpace: "nowrap", fontFamily: "system-ui, sans-serif" };
const ctaMini: React.CSSProperties = { border: "none", borderRadius: 6, padding: "8px 16px", fontSize: 12, fontWeight: 900, letterSpacing: 1, cursor: "pointer", textTransform: "uppercase", fontFamily: FONT };
const ctaBig: React.CSSProperties = { border: "none", borderRadius: 8, padding: "16px 30px", fontSize: 17, fontWeight: 900, letterSpacing: 1, cursor: "pointer", textTransform: "uppercase", fontFamily: FONT, boxShadow: "0 6px 0 rgba(255,255,255,.12)" };
