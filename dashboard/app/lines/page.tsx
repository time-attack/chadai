"use client";

import { LineLeaderboard } from "@/components/LineLeaderboard";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function LinesPage() {
  return (
    <main style={{ padding: 24, maxWidth: 800, margin: "0 auto" }}>
      <h1 style={{ fontSize: 28 }}>Pickup Line Leaderboard</h1>
      <p style={{ color: "#888" }}>Thompson sampling bandit learns which templates get matches.</p>
      <LineLeaderboard api={API} />
    </main>
  );
}
