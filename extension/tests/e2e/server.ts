// Disposable Elestash server for E2E. Default: local Python process. ELESTASH_E2E_USE_DOCKER=1: a container from this checkout's Dockerfile.
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { createServer } from "node:net";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const repo = resolve(import.meta.dirname, "../../..");
const docker = process.env.ELESTASH_E2E_USE_DOCKER === "1";

/** Known first-run setup code, passed to the server as ELESTASH_SETUP_CODE and typed into the setup form. */
export const SETUP_CODE = "e2e-setup-code-0123";

export const freePort = (): Promise<number> =>
  new Promise((res, rej) => {
    const s = createServer().once("error", rej).listen(0, "127.0.0.1", () => {
      const { port } = s.address() as { port: number };
      s.close(() => res(port));
    });
  });

export type TestServer = { origin: string; start(): Promise<void>; stop(): Promise<void>; dispose(): Promise<void> };

async function ready(origin: string): Promise<void> {
  for (let i = 0; i < 120; i++) {
    try {
      if ((await fetch(`${origin}/api/v1/extension/info`)).ok) return;
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`Elestash did not start at ${origin}`);
}

/** `port` is chosen by the caller so the extension can be built for that origin before the server starts. */
export function createTestServer(port: number): TestServer {
  const origin = `http://127.0.0.1:${port}`;
  const dataDir = mkdtempSync(join(tmpdir(), "elestash-e2e-"));
  const name = `elestash-e2e-${port}`;
  let proc: ChildProcess | null = null;
  const env = { ...process.env, ELESTASH_SETUP_CODE: SETUP_CODE, ELESTASH_DATA_DIR: dataDir, ELESTASH_HOST: "127.0.0.1", ELESTASH_PORT: String(port), ELESTASH_DISABLE_LINK_PREVIEWS: "1", ELESTASH_DISABLE_BACKGROUND: "1" };
  let created = false;

  return {
    origin,
    async start() {
      if (docker) {
        if (!created) {
          execFileSync("docker", ["build", "-t", "elestash-e2e", repo], { stdio: "inherit" });
          execFileSync("docker", ["run", "-d", "--name", name, "-p", `127.0.0.1:${port}:27246`, "-v", `${name}-data:/data`,
            "-e", `ELESTASH_SETUP_CODE=${SETUP_CODE}`, "-e", "ELESTASH_DISABLE_LINK_PREVIEWS=1", "-e", "ELESTASH_DISABLE_BACKGROUND=1", "elestash-e2e"], { stdio: "inherit" });
          created = true;
        } else execFileSync("docker", ["start", name], { stdio: "inherit" });
      } else {
        proc = spawn(join(repo, ".venv/bin/python"), ["-m", "backend.main"], { cwd: repo, env, stdio: "ignore" });
      }
      await ready(origin);
    },
    async stop() {
      if (docker) return void execFileSync("docker", ["stop", name], { stdio: "ignore" });
      const p = proc;
      proc = null;
      if (!p || p.exitCode !== null) return;
      await new Promise<void>((r) => { p.once("exit", () => r()); p.kill("SIGTERM"); });
    },
    async dispose() {
      await this.stop().catch(() => {});
      if (docker) {
        try { execFileSync("docker", ["rm", "-f", name], { stdio: "ignore" }); execFileSync("docker", ["volume", "rm", `${name}-data`], { stdio: "ignore" }); } catch { /* already gone */ }
      }
    },
  };
}
