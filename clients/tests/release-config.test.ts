import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

function read(path: string): string {
  return readFileSync(join(process.cwd(), path), "utf8");
}

describe("1.5.6 release security configuration", () => {
  it("keeps all release versions in sync", () => {
    expect(JSON.parse(read("package.json")).version).toBe("1.5.6");
    expect(read("src-tauri/tauri.conf.json")).toContain('"version": "1.5.6"');
    expect(read("src-tauri/Cargo.toml")).toContain('version = "1.5.6"');
    expect(read("android/app/build.gradle")).toContain("versionCode 20");
    expect(read("android/app/build.gradle")).toContain('versionName "1.5.6"');
    expect(read("public/sw.js")).toContain('CACHE_NAME = "hermes-companion-v34"');
  });

  it("disables Android debug backup and the unused broad FileProvider", () => {
    const manifest = read("android/app/src/main/AndroidManifest.xml");
    expect(manifest).toContain('android:allowBackup="false"');
    expect(manifest).toContain('android:dataExtractionRules="@xml/data_extraction_rules"');
    expect(manifest).not.toContain("androidx.core.content.FileProvider");
  });

  it("enables a desktop CSP and excludes release devtools", () => {
    const tauri = JSON.parse(read("src-tauri/tauri.conf.json"));
    expect(tauri.app.security.csp).toEqual(expect.any(String));
    expect(tauri.app.security.csp).toContain("connect-src");
    expect(tauri.app.security.csp).toContain("worker-src 'self' blob:");
    expect(tauri.app.security.csp).toContain("img-src 'self' asset: http://asset.localhost data: blob:");
    expect(tauri.app.security.csp).toContain("script-src 'self' 'wasm-unsafe-eval'");
    expect(read("src-tauri/Cargo.toml")).not.toContain('"devtools"');
  });

  it("only removes Paimon-owned service worker caches", () => {
    const serviceWorker = read("public/sw.js");
    expect(serviceWorker).toContain('CACHE_PREFIX = "hermes-companion-"');
    expect(serviceWorker).toContain("key.startsWith(CACHE_PREFIX)");
  });
});
