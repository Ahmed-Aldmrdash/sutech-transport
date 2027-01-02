"use client";

import { useEffect } from "react";
import { reportPageError } from "@/features/live/report-error";

/**
 * Last-resort screen when the root layout itself fails. It can't use translations or the
 * theme, so it shows both languages in plain markup.
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => reportPageError(error), [error]);
  return (
    <html lang="ar" dir="rtl">
      <body
        style={{ fontFamily: "system-ui, sans-serif", background: "#f7f7f7", color: "#1f1a24" }}
      >
        <main style={{ maxWidth: 480, margin: "15vh auto", padding: 16, textAlign: "center" }}>
          <h1 style={{ fontSize: 24 }}>حدثت مشكلة · Something went wrong</h1>
          <button
            type="button"
            onClick={reset}
            style={{
              marginTop: 24,
              height: 48,
              padding: "0 20px",
              borderRadius: 8,
              border: 0,
              background: "#58286e",
              color: "#fff",
              fontWeight: 700,
            }}
          >
            أعد المحاولة · Try again
          </button>
          <p style={{ marginTop: 32, fontSize: 12, color: "#6b6375" }}>
            تصميم وتطوير فريق SUWay · Created by Team SUWay
          </p>
        </main>
      </body>
    </html>
  );
}
