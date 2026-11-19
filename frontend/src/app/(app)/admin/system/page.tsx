"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Database, HardDrive, ListChecks, Mail, RefreshCw, Scale, Server, Plug } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { KeyValue } from "@/components/ui/data";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { Crumbs } from "@/components/shell/crumbs";
import { api, errorMessage } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { dateTime, num } from "@/lib/format";
import { accountApi, accountKeys } from "@/lib/queries/account";

type AIRole = components["schemas"]["AIRoleOut"];
type TestOut = components["schemas"]["AIConnectionTestOut"];

const ERROR_KIND: Record<string, string> = {
  unavailable: "The provider could not be reached.",
  config: "The configuration is incomplete.",
  output: "The model answered in an unexpected format.",
  timeout: "The model took too long to answer.",
  unexpected: "Something unexpected went wrong.",
};

function Ok({ ok, yes = "Working", no = "Problem" }: { ok: boolean; yes?: string; no?: string }) {
  return ok ? (
    <Badge tone="success" dot>
      {yes}
    </Badge>
  ) : (
    <Badge tone="danger" dot>
      {no}
    </Badge>
  );
}

function AIRoleCard({ role, cfg }: { role: "coach" | "judge"; cfg: AIRole }) {
  const [result, setResult] = useState<TestOut | null>(null);
  const test = useMutation({
    mutationFn: () => api.post<TestOut>("/admin/system/test-ai", { role }),
    onSuccess: setResult,
  });
  const isCoach = role === "coach";
  return (
    <Card>
      <CardHeader
        icon={<IconTile tone="ai">{isCoach ? <ListChecks /> : <Scale />}</IconTile>}
        title={isCoach ? "Pitch Coach model" : "AI Judge model"}
        description={isCoach ? "Gives hints to teams while they draft." : "Scores proposals against the rubric with quotes."}
        actions={
          cfg.provider === "offline" ? (
            <Badge tone="neutral">No key needed</Badge>
          ) : cfg.has_key ? (
            <Badge tone="success">Key set</Badge>
          ) : (
            <Badge tone="danger">No key</Badge>
          )
        }
      />
      <CardBody className="space-y-4">
        <KeyValue
          dense
          items={[
            { label: "Provider", value: cfg.provider },
            { label: "Model", value: <span className="font-mono text-[12.5px]">{cfg.model}</span> },
            ...(cfg.fallback_model ? [{ label: "Fallback model", value: <span className="font-mono text-[12.5px]">{cfg.fallback_model}</span> }] : []),
            { label: "Model family", value: cfg.family },
            ...(cfg.effort ? [{ label: "Effort", value: cfg.effort }] : []),
            { label: "Parallel calls", value: <span className="num">{cfg.concurrency}</span> },
          ]}
        />
        <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
          <Button variant="secondary" size="sm" icon={<Plug />} loading={test.isPending} onClick={() => test.mutate()}>
            Test connection
          </Button>
          <span aria-live="polite" className="min-w-0 text-[13px]">
            {test.isError ? (
              <span className="text-danger">{errorMessage(test.error)}</span>
            ) : result ? (
              result.ok ? (
                <span className="text-success">
                  Connected{result.latency_ms !== null && result.latency_ms !== undefined && <> in <span className="num">{num(result.latency_ms)}</span> ms</>}.
                  {result.note ? <span className="text-fg-muted"> {result.note}</span> : null}
                </span>
              ) : (
                <span className="text-danger">
                  Failed{result.error_kind ? `. ${ERROR_KIND[result.error_kind] ?? ""}` : "."} {result.error}
                </span>
              )
            ) : (
              <span className="text-fg-subtle">Sends one tiny request. No student data is used.</span>
            )}
          </span>
        </div>
      </CardBody>
    </Card>
  );
}

export default function SystemPage() {
  const sys = useQuery({ queryKey: accountKeys.system, queryFn: accountApi.system, refetchInterval: 30_000 });
  const d = sys.data;

  return (
    <>
      <Crumbs items={[{ label: "Lecturers", href: "/admin" }, { label: "System" }]} />
      <PageHeader
        title="System health"
        description="How the platform is set up and whether each part is working. No campaign content is shown here."
        actions={
          <Button variant="secondary" icon={<RefreshCw />} loading={sys.isFetching} onClick={() => sys.refetch()}>
            Refresh
          </Button>
        }
      />

      {sys.isPending ? (
        <div className="grid gap-5 lg:grid-cols-2">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-56" />
          ))}
        </div>
      ) : sys.isError || !d ? (
        <Notice tone="danger" title="Could not load the system status." action={<Button size="sm" variant="secondary" onClick={() => sys.refetch()}>Try again</Button>}>
          {errorMessage(sys.error)}
        </Notice>
      ) : (
        <div className="space-y-5">
          {d.warnings.length > 0 && (
            <Notice tone="warning" title="Settings to fix before a real cohort uses this">
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {d.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </Notice>
          )}

          <section aria-labelledby="ai-h" className="space-y-4">
            <div>
              <h2 id="ai-h" className="text-[15px] font-semibold">AI configuration</h2>
              <p className="mt-0.5 text-[13px] text-fg-muted">
                Preset <span className="font-medium text-fg">{d.ai.preset}</span>. The Coach and the Judge must come from different model families so one model
                never marks its own work.
              </p>
            </div>
            {d.ai.errors.map((e) => (
              <Notice key={e} tone="danger" title={d.ai.same_family ? "Coach and Judge use the same model family" : "AI configuration error"}>
                {e}
              </Notice>
            ))}
            {d.ai.warnings.map((w) => (
              <Notice key={w} tone="warning">
                {w}
              </Notice>
            ))}
            {d.ai.errors.length === 0 &&
              (d.ai.coach.provider === "offline" || d.ai.judge.provider === "offline" ? (
                <Notice tone="info" title="Running in offline mode">
                  {d.ai.coach.provider === "offline" && d.ai.judge.provider === "offline"
                    ? "No AI keys are configured, so the built-in Coach and Judge are in use. They follow the same rules (quoted evidence, hints only) with simple heuristics. "
                    : "One role uses the built-in offline model. "}
                  Add API keys in the backend .env file to use the paid or free models. The setup guide explains each preset.
                </Notice>
              ) : (
                !d.ai.same_family && (
                  <Notice tone="success" title="Coach and Judge use different model families.">
                    This meets the independence rule (NFR3).
                  </Notice>
                )
              ))}
            <div className="grid gap-5 lg:grid-cols-2">
              <AIRoleCard role="coach" cfg={d.ai.coach} />
              <AIRoleCard role="judge" cfg={d.ai.judge} />
            </div>
          </section>

          <section aria-labelledby="infra-h" className="space-y-4">
            <h2 id="infra-h" className="text-[15px] font-semibold">Services</h2>
            <div className="grid gap-5 lg:grid-cols-2">
              <Card>
                <CardHeader
                  icon={<IconTile><Database /></IconTile>}
                  title="Database"
                  actions={<Ok ok={d.database.ok} />}
                />
                <CardBody>
                  {d.database.error && <Notice tone="danger" className="mb-3">{d.database.error}</Notice>}
                  <KeyValue
                    dense
                    items={[
                      { label: "Database", value: d.database.database ?? "Not known" },
                      { label: "PostgreSQL", value: d.database.postgres_version ?? "Not known" },
                      {
                        label: "pgvector",
                        value: d.database.pgvector_version ? `Version ${d.database.pgvector_version}` : <span className="text-danger">Not installed</span>,
                      },
                    ]}
                  />
                </CardBody>
              </Card>

              <Card>
                <CardHeader icon={<IconTile><HardDrive /></IconTile>} title="File storage" actions={<Ok ok={d.storage.ok} />} />
                <CardBody>
                  <KeyValue
                    dense
                    items={[
                      { label: "Backend", value: d.storage.backend },
                      ...(d.storage.detail ? [{ label: "Detail", value: d.storage.detail }] : []),
                    ]}
                  />
                </CardBody>
              </Card>

              <Card>
                <CardHeader icon={<IconTile><Mail /></IconTile>} title="Email" actions={<Ok ok={d.email.ok} />} />
                <CardBody className="space-y-3">
                  {d.email.backend === "console" && (
                    <Notice tone="info">Email is not configured. Invitation and reset links are shown on screen instead of being sent.</Notice>
                  )}
                  <KeyValue
                    dense
                    items={[
                      { label: "Backend", value: d.email.backend },
                      ...(d.email.detail ? [{ label: "Detail", value: d.email.detail }] : []),
                    ]}
                  />
                </CardBody>
              </Card>

              <Card>
                <CardHeader
                  icon={<IconTile><Server /></IconTile>}
                  title="Retrieval and live updates"
                  actions={d.embeddings.loaded === null || d.embeddings.loaded === undefined ? <Badge>Not installed</Badge> : <Ok ok={d.embeddings.loaded} yes="Loaded" no="Not loaded" />}
                />
                <CardBody>
                  <KeyValue
                    dense
                    items={[
                      { label: "Embedding model", value: <span className="font-mono text-[12.5px]">{d.embeddings.model}</span> },
                      { label: "Vector size", value: <span className="num">{d.embeddings.dimension}</span> },
                      { label: "Live updates", value: d.events.listening ? `Listening, ${d.events.subscribers} open connection${d.events.subscribers === 1 ? "" : "s"}` : "Not listening" },
                      ...(d.embeddings.detail ? [{ label: "Detail", value: d.embeddings.detail }] : []),
                    ]}
                  />
                </CardBody>
              </Card>
            </div>
          </section>

          <section aria-labelledby="run-h" className="grid gap-5 lg:grid-cols-2">
            <Card>
              <CardHeader title="Background jobs" description="Work the server does outside a page request." />
              <CardBody>
                {Object.keys(d.jobs).length === 0 ? (
                  <p className="text-[13.5px] text-fg-muted">No jobs recorded.</p>
                ) : (
                  <KeyValue
                    dense
                    items={Object.entries(d.jobs).map(([k, v]) => ({ label: k.replace(/_/g, " "), value: <span className="num">{num(v)}</span> }))}
                  />
                )}
              </CardBody>
            </Card>
            <Card>
              <CardHeader title="Environment" />
              <CardBody>
                <KeyValue
                  dense
                  items={[
                    { label: "Environment", value: <Badge tone={d.environment === "production" ? "primary" : "neutral"}>{d.environment}</Badge> },
                    { label: "Demo mode", value: d.demo_mode ? <Badge tone="warning">On</Badge> : <Badge>Off</Badge> },
                    { label: "Python", value: <span className="num">{d.python_version}</span> },
                    ...Object.entries(d.sdk_versions).map(([k, v]) => ({
                      label: k,
                      value: v ? <span className="font-mono text-[12.5px]">{v}</span> : <span className="text-fg-subtle">Not installed</span>,
                    })),
                    { label: "Campaigns", value: <span className="num">{num(d.campaigns)} ({num(d.live_campaigns)} live)</span> },
                    ...Object.entries(d.users).map(([k, v]) => ({ label: `${k} accounts`, value: <span className="num">{num(v)}</span> })),
                    { label: "Checked", value: dateTime(d.checked_at) },
                  ]}
                />
              </CardBody>
            </Card>
          </section>
        </div>
      )}
    </>
  );
}
