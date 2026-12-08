/**
 * Runs the live-quote sidecar for `npm run dev:all` / `dev:no-ollama`
 * (ceres.exe starts it on its own on Windows).
 *
 *   node scripts/stream-sidecar.mjs [--port 9319]
 *
 * Not built → says so and exits 0: the /api/stream/* proxies then use the
 * Python backend's own routes, which serve the same quotes. Build it with
 * `cargo build --release` in backend/native/ceres_stream (or scripts/setup.sh).
 */
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";

const argv = process.argv.slice(2);
const i = argv.indexOf("--port");
const port = i >= 0 ? argv[i + 1] : process.env.STREAM_PORT || "9319";

const exe = join(
  process.cwd(),
  "backend/native/ceres_stream/target/release",
  process.platform === "win32" ? "ceres-stream.exe" : "ceres-stream"
);

if (!existsSync(exe)) {
  console.log(
    "[stream] ceres-stream not built — live quotes come from the Python backend. " +
      "Build: cd backend/native/ceres_stream && cargo build --release"
  );
  process.exit(0);
}

const child = spawn(exe, ["--port", String(port)], { stdio: "inherit" });
const stop = () => child.kill();
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
child.on("exit", (code) => process.exit(code ?? 0));
