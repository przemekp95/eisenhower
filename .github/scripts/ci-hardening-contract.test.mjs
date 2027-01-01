import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const readWorkflow = (name) => readFileSync(`.github/workflows/${name}`, "utf8");

test("every workflow uses explicit least-privilege token permissions", () => {
  const ci = readWorkflow("ci.yml");
  const release = readWorkflow("release.yml");
  const policy = readWorkflow("branch-policy.yml");
  const sync = readWorkflow("sync-master-into-dev.yml");
  const aws = readWorkflow("aws-deploy.yml");

  assert.match(ci, /^permissions:\n  contents: read$/m);
  assert.match(release, /^permissions:\n  contents: read$/m);
  assert.match(policy, /^permissions: \{\}$/m);
  assert.match(sync, /^permissions:\n  actions: write\n  contents: write\n  pull-requests: write\n  statuses: write$/m);
  assert.match(aws, /^permissions:\n  contents: read$/m);
});

test("every job has a bounded timeout and every external action is immutable", () => {
  for (const name of ["ci.yml", "release.yml", "branch-policy.yml", "sync-master-into-dev.yml", "aws-deploy.yml", "pr-main-timing.yml"]) {
    const workflow = readWorkflow(name);
    const jobsBlock = workflow.split(/^jobs:\s*$/m)[1];
    const jobCount = (jobsBlock.match(/^  [a-z0-9][a-z0-9-]*:\s*$/gm) ?? []).length;
    const timeoutCount = (jobsBlock.match(/^    timeout-minutes: \d+\s*$/gm) ?? []).length;
    assert.equal(timeoutCount, jobCount, `${name} must bound every job`);
    assert.doesNotMatch(workflow, /^\s+uses: [^\s]+@v\d+(?:\.\d+)*\s*$/m, `${name} has a movable action tag`);

    for (const [, action, ref] of workflow.matchAll(/^\s+uses: ([^\s@]+)@([^\s#]+)/gm)) {
      if (!action.startsWith("./")) {
        assert.match(ref, /^[a-f0-9]{40}$/, `${name} must pin ${action} to a full commit SHA`);
      }
    }
  }
});

test("AWS staging delivery uses environment-scoped OIDC and immutable green SHAs without static keys", () => {
  const aws = readWorkflow("aws-deploy.yml");
  const release = readWorkflow("release.yml");
  const deploymentGate = aws.split(/^  staging-deployment-gate:\s*$/m)[1]?.split(/^  deploy-staging:\s*$/m)[0] ?? "";
  const deployJob = aws.split(/^  deploy-staging:\s*$/m)[1] ?? "";

  assert.match(aws, /workflow_run:[\s\S]*branches:\n      - dev/);
  assert.match(aws, /workflow_dispatch:[\s\S]*release_sha:/);
  assert.match(deploymentGate, /environment: staging/);
  assert.match(deploymentGate, /DEPLOY_ENABLED: \$\{\{ vars\.AWS_STAGING_DEPLOY_ENABLED \}\}/);
  assert.match(deploymentGate, /enabled: \$\{\{ steps\.gate\.outputs\.enabled \}\}/);
  assert.match(deployJob, /needs: staging-deployment-gate/);
  assert.match(deployJob, /needs\.staging-deployment-gate\.outputs\.enabled == 'true'/);
  assert.doesNotMatch(deployJob, /vars\.AWS_STAGING_DEPLOY_ENABLED == 'true'/);
  assert.match(aws, /environment: staging/);
  assert.match(aws, /actions: read/);
  assert.match(aws, /id-token: write/);
  assert.match(aws, /role-to-assume: \$\{\{ vars\.AWS_STAGING_DEPLOY_ROLE_ARN \}\}/);
  assert.match(aws, /github\.event\.workflow_run\.head_sha/);
  assert.match(aws, /git\/ref\/heads\/dev/);
  assert.match(aws, /actions\/workflows\/ci\.yml\/runs\?branch=dev&event=push&status=success/);
  assert.match(aws, /Eisenhower-staging-Registries/);
  assert.match(aws, /role-to-assume: \$\{\{ steps\.registries\.outputs\.image_publishing_role_arn \}\}/);
  assert.match(aws, /Eisenhower-staging-Platform/);
  assert.match(aws, /role-to-assume: \$\{\{ steps\.platform-stopped\.outputs\.migration_ops_role_arn \}\}/);
  assert.match(aws, /load_balancer_dns_name=\$load_balancer_dns_name/);
  assert.match(aws, /::notice title=Cloudflare DNS target::/);
  assert.match(aws, /--retry 60 --retry-all-errors --retry-delay 15/);
  assert.match(aws, /Restore AWS OIDC deployment identity after migration/);

  assert.doesNotMatch(release, /AWS_/);
  assert.doesNotMatch(aws, /AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY/);
  assert.doesNotMatch(aws, /--force-new-deployment/);
  assert.match(readWorkflow("ci.yml"), /\.codex\/verify --scope aws/);
});

test("AWS staging builds ARM64 images natively with isolated reusable caches", () => {
  const aws = readWorkflow("aws-deploy.yml");
  const deployJob = aws.split(/^  deploy-staging:\s*$/m)[1] ?? "";

  assert.match(deployJob, /^    runs-on: ubuntu-24\.04-arm$/m);
  assert.doesNotMatch(deployJob, /docker\/setup-qemu-action/);
  assert.match(deployJob, /cache-from: type=gha,scope=aws-staging-api/);
  assert.match(deployJob, /cache-to: type=gha,mode=max,scope=aws-staging-api/);
  assert.match(deployJob, /cache-from: type=gha,scope=aws-staging-web/);
  assert.match(deployJob, /cache-to: type=gha,mode=max,scope=aws-staging-web/);
});

test("release and master synchronization are serialized and exact-SHA gated", () => {
  const release = readWorkflow("release.yml");
  const sync = readWorkflow("sync-master-into-dev.yml");
  const ci = readWorkflow("ci.yml");

  assert.match(release, /group: release-production/);
  assert.match(release, /release-preflight:[\s\S]*run: node \.github\/scripts\/release-preflight\.mjs/);
  assert.doesNotMatch(release, /run:[^\n]*\$\{\{ inputs\.release_sha \}\}/);
  assert.match(release, /RELEASE_SHA_INPUT: \$\{\{ inputs\.release_sha \}\}/);
  assert.match(sync, /group: sync-master-into-dev/);
  assert.match(sync, /context=ci\/master-exact-sha-reuse/);
  assert.match(ci, /\.context == "ci\/master-exact-sha-reuse"/);
});

test("CI services and filesystem scanners are pinned", () => {
  const ci = readWorkflow("ci.yml");
  assert.match(ci, /mongo:7@sha256:[a-f0-9]{64}/);
  assert.match(ci, /postgres:16-alpine@sha256:[a-f0-9]{64}/);
  assert.match(ci, /redis:7-alpine@sha256:[a-f0-9]{64}/);
  const preparation = readFileSync(".github/scripts/prepare-ai-ci.sh", "utf8");
  assert.match(preparation, /mongo:7@sha256:[a-f0-9]{64}/);
  assert.match(preparation, /qdrant\/qdrant:v1\.12\.0@sha256:[a-f0-9]{64}/);
  const security = ci.split(/^  security-lint:\s*$/m)[1].split(/^  test-backend-node:\s*$/m)[0];
  assert.match(security, /actions\/checkout@[^\n]+\n\s+with:\s+persist-credentials: false/);
  assert.match(security, /timeout-minutes: 45/);
  assert.ok(ci.includes(".github/scripts/scan-filesystem.sh"));
  const scan = readFileSync(".github/scripts/scan-filesystem.sh", "utf8");
  for (const installer of ["install-anchore.sh", "install-gitleaks.sh"]) {
    assert.ok(scan.includes(installer));
    const build = readFileSync(".github/scripts/" + installer, "utf8");
    assert.match(build, /[a-f0-9]{64}/);
    assert.ok(build.includes("sha256sum -c -"));
  }
  assert.ok(scan.includes('syft" --config "$config"'));
  assert.ok(scan.includes('grype" --config "$config"'));
  assert.ok(scan.includes("--fail-on high"));
  assert.ok(scan.includes("--redact=100"));
  assert.ok(scan.includes("SYFT_JAVASCRIPT_INCLUDE_DEV_DEPENDENCIES=true"));
});

test("backend CI runs PostgreSQL and Redis integration coverage", () => {
  const ci = readWorkflow("ci.yml");
  const backendJob = ci.split(/^  test-backend-node:\s*$/m)[1].split(/^  test-api-client:\s*$/m)[0];

  assert.match(backendJob, /pg_isready -h 127\.0\.0\.1 -U eisenhower -d eisenhower/);
  assert.match(backendJob, /redis-cli ping/);
  assert.match(backendJob, /npx prisma migrate deploy/);
  assert.match(backendJob, /POSTGRES_TEST_URL: postgresql:\/\/eisenhower:eisenhower_test@127\.0\.0\.1:33196\/eisenhower/);
  assert.match(backendJob, /REDIS_TEST_URL: redis:\/\/127\.0\.0\.1:33197/);
});

test("release bounds the inventory and vulnerability scans of large ROCm layers", () => {
  const release = readWorkflow("release.yml");
  assert.match(release, /timeout 15m .*\/syft" scan/);
  assert.match(release, /timeout 15m .*\/grype" "sbom:/);
});

test("release scans and publishes distinct Gufo and reranker artifacts", () => {
  const release = readWorkflow("release.yml");
  for (const kind of ["gufo", "response"]) {
    assert.ok(release.includes("- name: backend-ai-" + kind + "-rocm"));
    assert.ok(release.includes("backend-ai-" + kind + "-rocm|eisenhower-ai-" + kind + "-rocm"));
  }
  for (const workflow of [release, readWorkflow("deploy.yml")]) {
    assert.match(workflow, /images \| length.*-eq 9/);
  }
});

test("private release uses the canonical gate and the approved receipt only on request", () => {
  assert.match(readWorkflow("ci.yml"), /run: \.codex\/verify$/m);
  const deploy = readWorkflow("deploy.yml");
  assert.match(deploy, /private_rag:\s+description:/);
  assert.match(deploy, /test -s "\$receipt"/);
  assert.match(deploy, /deploy\.sh release\/release-manifest.json "\$env_file" "\$receipt"/);
});

test("CI and release request the supported SDK packages explicitly", () => {
  for (const workflow of ["ci.yml", "release.yml"]) {
    const source = readWorkflow(workflow);
    if (workflow === "ci.yml") {
      assert.match(source, /uses: android-actions\/setup-android@[^\n]+\n +with:\n +packages: ''\n +accept-android-sdk-licenses: true/);
      assert.doesNotMatch(source, /sdkmanager --licenses/);
      assert.match(source, /sdkmanager [\\]\s+"platform-tools" [\\]\s+"platforms;android-36"/);
    } else assert.match(source, /uses: android-actions\/setup-android@[^\n]+\n +with:\n +packages: platform-tools\n/);
    assert.match(source, /sdkmanager [\\][\s\S]+?"platforms;android-36"/);
  }
});

test("template scopes, exact evidence, version pin and isolated browser shards", () => {
  const ci = readWorkflow("ci.yml");
  for (const required of ["node-version-file: .nvmrc", ".codex/verify --scope pipeline",
    ".codex/verify --scope audit-node", "Full verification PR", "node .github/scripts/reuse.mjs",
    "npm run format:check", "--shard=", "needs.browser-shards.result", "--build-cache"]) {
    assert.ok(ci.includes(required), required);
  }
  assert.match(ci, /cancel-in-progress: \$\{\{ github.event_name == 'pull_request' \}\}/);
  assert.match(readFileSync(".codex/verify", "utf8"), /audit --include=dev --audit-level=low/);
  assert.match(readWorkflow("release.yml"), /node-version-file: .nvmrc/);
});

test("build images match the project Node toolchain", () => {
  const version = readFileSync(".nvmrc", "utf8").trim();
  assert.match(version, /^\d+\.\d+\.\d+$/);
  const web = readFileSync("web/Dockerfile", "utf8");
  const stages = web.split("\n").filter(line => line.startsWith("FROM node:"));
  assert.equal(stages.length, 2);
  assert.ok(stages.every(line => line.startsWith("FROM node:" + version + "-alpine@sha256:")));
  const node = readFileSync("backend-node/Dockerfile", "utf8");
  for (const suffix of ["", "-minimal"]) {
    assert.ok(node.includes("nodejs-" + version.split(".")[0] + suffix + "=" + version + "-r"));
  }
});

test("CI and release use the same Android tools and generated wrapper", () => {
  for (const name of ["ci.yml", "release.yml"]) {
    const source = readWorkflow(name);
    for (const item of ["java-version: \"17\"", "build-tools;36.0.0", "ndk;27.1.12297006", "cmake;3.30.5", "gradle-9.3.1-bin.zip"]) {
      assert.ok(source.includes(item), name + " missing " + item);
    }
    assert.ok(source.indexOf("gradle-9.3.1-bin.zip") > source.indexOf("expo prebuild"));
    assert.ok(source.indexOf("gradle-9.3.1-bin.zip") < source.indexOf("./gradlew assembleRelease"));
  }
  assert.equal(readFileSync(".python-version","utf8").trim(),"3.11");
  assert.match(readWorkflow("ci.yml"), /python-version-file: .python-version/);
  const versions = [...readWorkflow("ci.yml").matchAll(/setup-uv@[^\n]+\n +with:\n +version: "([^"]+)"/g)];
  assert.ok(versions.length >= 3);
  assert.deepEqual([...new Set(versions.map(match=>match[1]))],["0.11.17"]);
});

test("Prisma readiness waits for TCP, not the temporary initialization socket", () => {
  for (const source of [readWorkflow("ci.yml"),readFileSync("scripts/with-backend-test-stores.sh","utf8")]) {
    assert.match(source, /pg_isready -h 127\.0\.0\.1 -U eisenhower -d eisenhower/);
  }
});

test("full plans require canonical verification, including PR and push", () => {
  const ci = readWorkflow("ci.yml");
  assert.match(ci, /- name: Run repository gate\n +if: needs.resolve-run-mode.outputs.full_ci == 'true'\n +run: .codex\/verify/);
  assert.match(readWorkflow("release.yml"), /backend-ai-response-rocm.*mode=min/);
});

test("Gradle seed is isolated from releases and follows APK validation", () => {
  const ci = readWorkflow("ci.yml");
  const native = ci.split("  test-mobile-native-android:")[1].split("  test-aws-infrastructure:")[0];
  assert.ok(native.indexOf("Upload Gradle seed") > native.indexOf("Upload APK artifact"));
  assert.match(native, /gradlew assembleRelease --build-cache --parallel/);
  assert.doesNotMatch(native, /cache: gradle|reactNativeArchitectures/);
  assert.match(ci, /steps.evidence.outputs.seed_run/);
  assert.match(ci, /actions\/cache\/save@[a-f0-9]{40}/);
  assert.doesNotMatch(readWorkflow("release.yml"), /gradle-seed/);
});

test("restore the matching seed only in dev PRs without skipping assembly", () => {
  const ci = readWorkflow("ci.yml");
  const restore = ci.slice(ci.indexOf("      - name: Restore Gradle seed"),ci.indexOf("      - name: Android native CI candidate APK"));
  assert.match(restore, /github.event_name == 'pull_request' && github.base_ref == 'dev'/);
  assert.match(restore, /actions\/cache\/restore@[a-f0-9]{40}/);
  assert.match(restore, /import-gradle.py/);
  const keys = ci.match(/key: gradle-seed-v1-.+/g);
  assert.equal(keys.length, 2);
  assert.equal(keys[0], keys[1]);
  assert.match(ci, /steps.restore.outputs.cache-hit != 'true' && needs.resolve-run-mode.outputs.full_ci == 'true'/);
});

test("full CI prepares independent environments together and keeps the canonical gate", () => {
  const lane = readWorkflow("ci.yml").split("  test-backend-ai:")[1].split("  test-mobile-native-android:")[0];
  assert.match(lane, /bash .github\/scripts\/prepare-ai-ci.sh/);
  const script = readFileSync(".github/scripts/prepare-ai-ci.sh", "utf8");
  for (const command of ["--only python", "--only node", "mongosh", "6333/readyz", "tesseract-ocr-eng", "actionlint@v1.7.11"]) {
    assert.ok(script.includes(command));
  }
  assert.match(lane, /- name: Run repository gate\n +if: needs.resolve-run-mode.outputs.full_ci == 'true'\n +run: .codex\/verify/);
});

test("shared policy delegates only read-only GitHub configuration checks to an immutable workflow", () => {
  const workflow = readWorkflow("shared-ci.yml");
  assert.match(workflow, /^permissions:\n  contents: read$/m);
  assert.match(workflow, /^  pull_request:\n    paths: \['\.github\/\*\*'\]$/m);
  assert.match(workflow, /^  push:\n    branches: \[master\]\n    paths: \['\.github\/\*\*'\]$/m);
  assert.match(workflow, /^  workflow_dispatch:$/m);
  assert.match(workflow, /^    uses: przemekp95\/pipeline-templates\/\.github\/workflows\/ci-policy\.yml@[a-f0-9]{40}(?: # [^\n]*)?$/m);
  assert.doesNotMatch(workflow, /^\s+(?:secrets|with):/m);
});
