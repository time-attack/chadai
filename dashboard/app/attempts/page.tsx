"use client";

import { AttemptLog } from "@/components/AttemptLog";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function AttemptsPage() {
  return (
    <main style={{ padding: 24, maxWidth: 1000, margin: "0 auto" }}>
      <h1 style={{ fontSize: 28 }}>Attempt History</h1>
      <AttemptLog api={API} />
    </main>
  );
}
