import { q, q1 } from "./db";
import { DEFAULT_RULES, clampRules, Rules } from "./config";

export async function currentRules(): Promise<{ version: number; rules: Rules }> {
  const r = await q1<{ version: number; rules: Rules }>("select version, rules from pilot.rules_versions order by version desc limit 1");
  if (r) return { version: r.version, rules: { ...DEFAULT_RULES, ...r.rules } };
  const { rules } = clampRules(DEFAULT_RULES);
  const n = await q1<{ version: number }>("insert into pilot.rules_versions(source,summary,rules) values('system','Initial rules (v1): 8% size, 3% stop, 6% target, 3-day max hold, 10% hard cap',$1) returning version", [JSON.stringify(rules)]);
  return { version: n!.version, rules };
}

export async function saveRules(next: Rules, source: string, summary: string) {
  const { rules, limited } = clampRules(next);
  const r = await q1<{ version: number }>("insert into pilot.rules_versions(source,summary,rules) values($1,$2,$3) returning version", [source, summary + (limited.length ? ` | limited to fixed rules: ${limited.join("; ")}` : ""), JSON.stringify(rules)]);
  return { version: r!.version, rules, limited };
}
export const listRules = () => q("select version,created_at,source,summary,rules from pilot.rules_versions order by version desc");
