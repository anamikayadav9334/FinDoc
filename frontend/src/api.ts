export type CheckResult = { name: string; result: "pass" | "warn" | "fail"; message: string };

export type AppStatus = {
  version: string;
  mode: "demo" | "private_real" | "real_paid";
  banner: string;
  data_goes: string;
  data_dir: string;
  checks: CheckResult[];
};

export async function fetchStatus(): Promise<AppStatus> {
  const res = await fetch("/api/status");
  if (!res.ok) throw new Error(`Status request failed (${res.status})`);
  return (await res.json()) as AppStatus;
}
