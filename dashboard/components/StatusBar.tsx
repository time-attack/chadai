"use client";

import { useEffect, useState } from "react";

export function StatusBar({
  stats,
  status,
  running,
  onToggle,
  onRunOnce,
}: {
  stats: { total_attempts: number; total_matches: number; match_rate: number; avg_reward: number } | null;
  status: string;
  running: boolean;
  onToggle: () => void;
  onRunOnce: () => void;
}) {
  const statusColor = status === "MATCHED" ? "#21d07c" : status === "ERROR" ? "#ff4458" : "#ff8c42";

  return (
    <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center" }}>
      <div style={{ background: "#12121a", padding: "12px 20px", borderRadius: 8, border: "1px solid #222" }}>
        <span style={{ color: "#888", fontSize: 12 }}>STATUS</span>
        <p style={{ margin: "4px 0 0", color: statusColor, fontWeight: 700 }}>{status}</p>
      </div>
      <div style={{ background: "#12121a", padding: "12px 20px", borderRadius: 8, border: "1px solid #222" }}>
        <span style={{ color: "#888", fontSize: 12 }}>ATTEMPTS</span>
        <p style={{ margin: "4px 0 0", fontWeight: 700 }}>{stats?.total_attempts ?? 0}</p>
      </div>
      <div style={{ background: "#12121a", padding: "12px 20px", borderRadius: 8, border: "1px solid #222" }}>
        <span style={{ color: "#888", fontSize: 12 }}>MATCHES</span>
        <p style={{ margin: "4px 0 0", fontWeight: 700, color: "#21d07c" }}>{stats?.total_matches ?? 0}</p>
      </div>
      <div style={{ background: "#12121a", padding: "12px 20px", borderRadius: 8, border: "1px solid #222" }}>
        <span style={{ color: "#888", fontSize: 12 }}>MATCH RATE</span>
        <p style={{ margin: "4px 0 0", fontWeight: 700 }}>{((stats?.match_rate ?? 0) * 100).toFixed(1)}%</p>
      </div>
      <div style={{ background: "#12121a", padding: "12px 20px", borderRadius: 8, border: "1px solid #222" }}>
        <span style={{ color: "#888", fontSize: 12 }}>AVG REWARD</span>
        <p style={{ margin: "4px 0 0", fontWeight: 700 }}>{(stats?.avg_reward ?? 0).toFixed(2)}</p>
      </div>
      <button onClick={onRunOnce} style={{ padding: "12px 20px", background: "#333", color: "#fff", border: "none", borderRadius: 8, cursor: "pointer" }}>
        Run Once
      </button>
      <button onClick={onToggle} style={{ padding: "12px 20px", background: running ? "#ff4458" : "#ff6b9d", color: "#fff", border: "none", borderRadius: 8, cursor: "pointer", fontWeight: 600 }}>
        {running ? "Stop Session" : "Start Session"}
      </button>
    </div>
  );
}
