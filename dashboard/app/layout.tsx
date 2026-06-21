export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body style={{ margin: 0, background: "#f3f1ec", color: "#0a0a0a" }}>{children}</body>
    </html>
  );
}
