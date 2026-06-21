"use client";

import { useEffect, useState } from "react";

type Attempt = {
  id: number;
  profile_name: string;
  filled_line: string;
  reward: number;
  matched: boolean;
  mode: string;
  created_at: string | null;
};

export function AttemptLog({ api }: { api: string }) {
  const [rows, setRows] = useState<Attempt[]>([]);

  useEffect(() => {
    fetch(`${api}/api/attempts?limit=20`)
      .then((r) => r.json())
      .then(setRows);
    const t = setInterval(() => {
      fetch(`${api}/api/attempts?limit=20`)
        .then((r) => r.json())
        .then(setRows);
    }, 4000);
    return () => clearInterval(t);
  }, [api]);

  return (
    <section style={{ background: "#12121a", borderRadius: 12, padding: 20, border: "1px solid #222" }}>
      <h2 style={{ fontSize: 14, color: "#888", textTransform: "uppercase", letterSpacing: 1 }}>Recent Attempts</h2>
      <table style={{ width: "100%", fontSize: 13, borderCollapse: "collapse" }}>
        <thead>
          <tr style={{ color: "#666", textAlign: "left" }}>
            <th style={{ padding: 8 }}>Profile</th>
            <th>Line</th>
            <th>Reward</th>
            <th>Match</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} style={{ borderTop: "1px solid #1a1a1a" }}>
              <td style={{ padding: 8 }}>{r.profile_name}</td>
              <td style={{ maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.filled_line}</td>
              <td>{r.reward.toFixed(2)}</td>
              <td style={{ color: r.matched ? "#21d07c" : "#666" }}>{r.matched ? "✓" : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
