import { execFileSync } from "node:child_process";
import { buildImpactPlan, parseNameStatusZ } from "./ci-impact-plan.mjs";

const [, , mode, base] = process.argv;
const git = (...args) => execFileSync("git", args, { maxBuffer: 16 * 1024 * 1024 });
let changes, mergeBase, error;
try {
  const ref = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").toString().trim();
  mergeBase = git("merge-base", "HEAD", ref).toString().trim();
  changes = parseNameStatusZ(git("diff", "--name-status", "-z", "-M", mergeBase, "--"));
  for (const path of git("ls-files", "--others", "--exclude-standard", "-z").toString().split("\0")) {
    if (path) changes.push({ status: "A", path });
  }
} catch (issue) {
  error = issue.message;
}
const plan = buildImpactPlan({ eventName: "pull_request", refName: "local", baseRefName: base.replace(/^origin\//, ""), changes, mergeBase, error });
const checks = { "api-client": "test-api-client", "backend-ai": "test-ai", mcp: "test-mcp", n8n: "test-n8n" };
const full = plan.fullCi || plan.targets.some(target => target !== "security-lint" && !Object.hasOwn(checks, target));
const commands = full ? [[".codex/verify"]] : [
  [".codex/verify", "--scope", "pipeline"],
  ...plan.targets.filter(target => checks[target]).map(target => ["make", checks[target]]),
];
console.log(JSON.stringify({ ...plan, commands }, null, 2));
if (mode === "changed") {
  for (const [command, ...args] of commands) execFileSync(command, args, { stdio: "inherit" });
}
