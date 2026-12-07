import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  ConnectionTestReport,
  ConsoleApi,
  TelephonyProvider,
  TelephonyProvidersResponse,
} from "./api";

// Human labels for the non-secret settings the API exposes per provider.
const SETTING_LABELS: Record<string, string> = {
  region: "AWS region",
  instanceId: "Amazon Connect instance ID",
  contactFlowId: "Contact flow ID",
  queueId: "Queue ID",
  sourcePhoneNumber: "Source phone number",
  campaignId: "Outbound campaign ID",
  roleArn: "IAM role (STS AssumeRole)",
  hasStaticKeys: "Static access keys",
  hasEventSecret: "EventBridge event secret",
  accountSid: "Account SID",
  fromNumber: "From number",
  twimlUrl: "TwiML URL",
  statusCallbackUrl: "Status callback URL",
  hasAuthToken: "Auth token",
};

const AUTH_LABELS: Record<string, string> = {
  "sts-assume-role": "IAM role via STS AssumeRole",
  "aws-credential-chain": "AWS credential chain (instance/task role, SSO, profile)",
  "static-keys": "Static access keys — prefer an IAM role",
};

const CAPABILITY_LABELS: Record<string, string> = {
  outbound: "Outbound calls",
  lifecycleEvents: "Call status events",
  inbound: "Inbound calls",
  liveMediaBridge: "Live AI audio",
  agentHandoff: "Human-agent handoff",
  recording: "Recording",
};

function statusOf(provider: TelephonyProvider): { label: string; tone: string } {
  if (!provider.enabled) {
    return provider.configured
      ? { label: "Configured · not enabled", tone: "idle" }
      : { label: "Not configured", tone: "idle" };
  }
  if (provider.simulated) return { label: "Simulation", tone: "sim" };
  if (!provider.configured) return { label: "Enabled · incomplete config", tone: "warn" };
  return provider.live
    ? { label: "Connected · live calls on", tone: "live" }
    : { label: "Connected · dry run only", tone: "ok" };
}

function formatSetting(value: string | boolean | null): string {
  if (value === true) return "set";
  if (value === false) return "not set";
  return value ?? "—";
}

export function Telephony({ api, onError }: { api: ConsoleApi; onError: (message: string | null) => void }) {
  const [providers, setProviders] = useState<TelephonyProvidersResponse | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const [reports, setReports] = useState<Record<string, ConnectionTestReport | string>>({});

  const load = useCallback(async () => {
    try {
      setProviders(await api.providers());
      onError(null);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : String(err));
    }
  }, [api, onError]);

  useEffect(() => {
    void load();
  }, [load]);

  const test = async (id: string) => {
    setTesting(id);
    try {
      const report = await api.testProvider(id);
      setReports((current) => ({ ...current, [id]: report }));
    } catch (err) {
      const message = err instanceof ApiError ? err.message : String(err);
      setReports((current) => ({ ...current, [id]: message }));
    } finally {
      setTesting(null);
    }
  };

  if (!providers) return <section><p className="muted">Loading telephony providers…</p></section>;

  // Carriers first, simulators after; disabled carriers stay visible so an
  // operator can see what setting them up would take.
  const ordered = [...providers.data].sort(
    (a, b) => Number(a.simulated) - Number(b.simulated) || Number(b.enabled) - Number(a.enabled),
  );

  return (
    <section>
      <div className="telephony-head">
        <div>
          <h2>Telephony integrations</h2>
          <p className="muted">
            Twilio and Amazon Connect are equal providers. Each campaign picks one; campaigns that
            name none use the default (<strong>{providers.default}</strong>). Live dialing is{" "}
            <strong>{providers.liveCallsEnabled ? "on" : "off"}</strong> (VOXORA_ALLOW_LIVE_CALLS).
          </p>
        </div>
        <button onClick={() => void load()}>Refresh</button>
      </div>
      <div className="provider-grid">
        {ordered.map((provider) => {
          const status = statusOf(provider);
          const report = reports[provider.id];
          const settings = Object.entries(provider.settings ?? {});
          return (
            <article key={provider.id} className={`provider-card ${provider.enabled ? "" : "disabled"}`}>
              <header>
                <h3>{provider.name}</h3>
                <span className={`badge ${status.tone}`}>{status.label}</span>
                {provider.default && <span className="badge default">Default</span>}
              </header>
              <p className="muted small">{provider.message}</p>

              {settings.length > 0 && (
                <dl className="settings">
                  {settings.map(([key, value]) => (
                    <div key={key}>
                      <dt>{SETTING_LABELS[key] ?? key}</dt>
                      <dd className={value === null || value === false ? "muted" : ""}>{formatSetting(value)}</dd>
                    </div>
                  ))}
                </dl>
              )}

              {provider.authentication && (
                <p className="small">
                  <strong>AWS authentication:</strong> {AUTH_LABELS[provider.authentication] ?? provider.authentication}
                </p>
              )}
              {provider.answerMachineDetection !== undefined && (
                <p className="small">
                  <strong>Answering-machine detection:</strong> {provider.answerMachineDetection ? "on" : "off"}
                </p>
              )}

              {provider.capabilities && (
                <ul className="capabilities">
                  {Object.entries(provider.capabilities).map(([key, supported]) => (
                    <li key={key} className={supported ? "yes" : "no"}>
                      {supported ? "✓" : "—"} {CAPABILITY_LABELS[key] ?? key}
                      {!supported && <span className="muted"> (not built yet)</span>}
                    </li>
                  ))}
                </ul>
              )}

              <div className="card-actions">
                <button onClick={() => void test(provider.id)} disabled={!provider.enabled || testing !== null}>
                  {testing === provider.id ? "Testing…" : "Test connection"}
                </button>
                {!provider.enabled && (
                  <span className="muted small">
                    Enable with VOXORA_TELEPHONY_PROVIDERS={provider.id} and restart.
                  </span>
                )}
              </div>

              {typeof report === "string" && <p className="error small">{report}</p>}
              {report && typeof report !== "string" && (
                <div className={`test-report ${report.ok ? "ok" : "fail"}`}>
                  <strong>{report.ok ? "Connection OK" : "Connection failed"}</strong>
                  <span className="muted"> · no call placed</span>
                  <ul>
                    {report.checks.map((check) => (
                      <li key={check.check}>
                        {check.ok ? "✓" : "✗"} {check.check}
                        {check.status ? ` — ${check.status}` : ""}
                        {check.error ? ` — ${check.error}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </article>
          );
        })}
      </div>
      <p className="muted small">
        Settings are read from the server environment (see <code>docs/amazon-connect.md</code>) and
        shown without secrets. Credentials never reach the browser.
      </p>
    </section>
  );
}
