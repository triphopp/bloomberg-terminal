"use client";

/**
 * NATIVE light in the shared status row: shown only when a Rust kernel is not in
 * use (not built here, or refused → numpy twin) or was built from older source
 * than the checkout. Numbers stay right either way — the twins
 * are held to Rust by tests — but slower, or from the previous code, and
 * before this light nobody could tell without reading the backend log.
 * Backend: GET /api/health/native (backend/native_ext.py report()).
 */

import { useQuery } from "@tanstack/react-query";

interface NativeKernel {
  kernel: string;
  version: number;
  engine: "rust" | "numpy";
  status: string;
  rebuild_needed: boolean;
}

interface NativeReport {
  installed: boolean;
  rebuild_hint: string;
  kernels: NativeKernel[];
  degraded: string[];
}

export function NativeRibbon() {
  const { data } = useQuery<NativeReport>({
    queryKey: ["health-native"],
    queryFn: async () => {
      const r = await fetch("/api/health/native");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    },
    staleTime: 60_000,
    refetchInterval: 2 * 60_000,
  });

  if (!data || data.degraded.length === 0) return null;

  const bad = data.kernels.filter((k) => data.degraded.includes(k.kernel));
  const lines = bad.map((k) =>
    k.engine === "numpy"
      ? `${k.kernel}: ใช้ numpy แทน Rust — ${k.status}`
      : `${k.kernel}: ซอร์สเปลี่ยนหลัง build — ตัวเลขยังมาจากโค้ดเก่า`
  );
  const title = [
    "kernel Rust ไม่ได้ใช้งานเต็มที่ (ผลยังถูก แต่ช้ากว่า หรือมาจากโค้ดเก่า):",
    ...lines,
    "",
    `แก้: ${data.rebuild_hint} (backend ที่เปิด auto-reload โหลดเอง ไม่งั้นรีสตาร์ต)`,
  ].join("\n");

  return (
    <output
      className="flex h-full shrink-0 items-center gap-1.5 border-r border-[#242424] px-2 font-mono select-none"
      title={title}
      aria-label={`NATIVE degraded: ${data.degraded.join(", ")}`}
    >
      <span className="font-bold tracking-wide" style={{ color: "#888", fontSize: 9 }}>
        NATIVE
      </span>
      <span className="font-bold" style={{ color: "#FF4444", fontSize: 9 }}>
        ●{" "}
        {data.installed ? (bad.some((k) => k.engine === "numpy") ? "NUMPY" : "STALE") : "NOT BUILT"}
      </span>
      <span className="text-[8.5px]" style={{ color: "#FF4444" }}>
        {data.installed ? data.degraded.join(" · ") : data.rebuild_hint}
      </span>
    </output>
  );
}
