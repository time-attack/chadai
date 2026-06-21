"use client";

import { useEffect, useState } from "react";

type Line = {
  line_id: string;
  template: string;
  attempts: number;
  avg_reward: number;
  matches: number;
};

export function LineLeaderboard({ api }: { api: string }) {
  const [lines, setLines] = useState<Line[]>([]);

  useEffect(() => {
    fetch(`${api}/api/lines/leaderboard`)
      .then((r) => r.json())
      .then(setLines);
    const t = setInterval(() => {
      fetch(`${api}/api/lines/leaderboard`)
        .then((r) => r.json())
        .then(setLines);
    }, 5000);
    return () => clearInterval(t);
  }, [api]);

  const maxReward = Math.max(...lines.map((l) => l.avg_reward), 0.01);

  return (
    <section style={{ background: "#12121a", borderRadius: 12, padding: 20, border: "1px solid #222" }}>
      <h2 style={{ fontSize: 14, color: "#888", textTransform: "uppercase", letterSpacing: 1 }}>Line Leaderboard</h2>
      {lines.length === 0 && <p style={{ color: "#555" }}>No line stats yet.</p>}
      {lines.slice(0, 8).map((l) => (
        <div key={l.line_id} style={{ marginBottom: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
            <span style={{ color: "#aaa", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: "70%" }}>{l.template}</span>
            <span style={{ color: "#ff6b9d" }}>{l.avg_reward.toFixed(2)} ({l.attempts})</span>
          </div>
          <div style={{ height: 6, background: "#1a1a24", borderRadius: 3 }}>
            <div style={{ height: "100%", width: `${(l.avg_reward / maxReward) * 100}%`, background: "linear-gradient(90deg,#ff6b9d,#ff8c42)", borderRadius: 3 }} />
          </div>
        </div>
      ))}
    </section>
  );
}
