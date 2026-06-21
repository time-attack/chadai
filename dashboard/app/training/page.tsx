export default function TrainingPage() {
  return (
    <main style={{ padding: 24, maxWidth: 800, margin: "0 auto" }}>
      <h1 style={{ fontSize: 28 }}>RL Training</h1>
      <div style={{ background: "#12121a", padding: 24, borderRadius: 12, border: "1px solid #222", marginTop: 16 }}>
        <h2 style={{ fontSize: 16, color: "#ff6b9d" }}>HUD Workflow</h2>
        <pre style={{ color: "#aaa", fontSize: 13, lineHeight: 1.8, overflow: "auto" }}>
{`# Auth (key in ~/.zshrc)
hud set HUD_API_KEY=...

# Deploy environment
hud deploy .

# Sync tasks
hud sync tasks chadai-taskset

# Eval (~10 runs per task)
hud eval chadai-taskset claude --full

# RL training (by Sunday 8 AM)
hud rl run chadai-taskset -m <forked-model-id>
hud rl status <model-id>`}
        </pre>
        <p style={{ color: "#888", marginTop: 16 }}>
          Redeem hackathon credits: HUD code <code style={{ color: "#ff8c42" }}>YC-RL-HACKATHON</code>
        </p>
      </div>
    </main>
  );
}
