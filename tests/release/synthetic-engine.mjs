// 测试进程模拟 Docker 构建、Podman 和 HTTP。候选组装、文件核验和生命周期均运行原入口。
import assert from 'node:assert/strict';
import child from 'node:child_process';
import fs from 'node:fs';
import { registerHooks, syncBuiltinESMExports } from 'node:module';
import net from 'node:net';
import path from 'node:path';
import { podman, ok } from '../../ops/podman/tests/candidate-engine.mjs';

const root = path.dirname(process.env.PATH.split(path.delimiter)[0]);
const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const { endpoint, base, fault: configuredFault, faultVersion } = read(path.join(root, 'host.json'));
const log = event => fs.appendFileSync(path.join(root, 'events'), event + '\n');
const imageFile = path.join(root, 'built.json');
const otherBuild = path.join(root, 'other-build.json');
const ownerLabel = 'io.lexiflow.synthetic-build';

function docker(args) {
  assert.equal(args[0], '--config');
  assert.deepEqual(args.slice(2, 4), ['--host', endpoint]);
  const [op, sub, name] = args.slice(4);
  const fault = faultVersion === undefined || (fs.existsSync(imageFile) && read(imageFile).version === faultVersion)
    ? configuredFault : undefined;
  const flag = key => args[args.indexOf(key) + 1];
  if (op === 'version') return { Server: { Version: 'test' } };
  if (op === 'info') return { OSType: 'linux', Architecture: 'arm64' };
  if (op === 'build') {
    const identity = read('release-identity.json');
    const image = 'sha256:' + identity.dataset.sha256;
    const labels = Object.fromEntries(args.flatMap((arg, i) =>
      arg === '--label' ? [args[i + 1].split('=')] : []));
    fs.writeFileSync(imageFile, JSON.stringify({ identity, image, labels, version: read('dataset.zip').version }));
    log('build ' + image);
    if (fault === 'before-iid') process.exit(1);
    fs.writeFileSync(flag('--iidfile'), image + '\n');
    return {};
  }
  if (op === 'image' && sub === 'ls') {
    // 兼容端点默认漏列匿名镜像。残留反例只在 rm 返回成功后漏列。
    const all = args.includes('--all') || args.includes('-a');
    for (const file of [imageFile, otherBuild]) {
      if (!fs.existsSync(file)) continue;
      const { image, labels, removed } = read(file);
      if (!all && (fault !== 'residue' || removed)) continue;
      const filter = 'label=' + ownerLabel + '=' + labels[ownerLabel];
      // 模拟列表过期，只有 inspect 才能发现令牌已被替换。
      if (file === imageFile) {
        if (fault !== 'foreign') assert.equal(flag('--filter'), filter);
      } else if (args.includes('--filter') && flag('--filter') !== filter) continue;
      process.stdout.write(image + '\n');
      if (fault === 'ambiguous') process.stdout.write('sha256:' + 'b'.repeat(64) + '\n');
    }
    process.exit(0);
  }
  if (op === 'image' && sub === 'rm') {
    log('remove ' + args.at(-1));
    const built = read(imageFile);
    assert.equal(args.at(-1), built.image);
    if (fault === 'residue') fs.writeFileSync(imageFile, JSON.stringify({ ...built, removed: true }));
    else fs.unlinkSync(imageFile);
    return {};
  }
  if (op === 'image' && sub === 'inspect') {
    const { image, labels } = name === base.reference ? { image: base.imageId } : read(imageFile);
    return [{ Id: image, Os: 'linux', Architecture: 'arm64', Config: { Labels: labels } }];
  }
  assert.equal(op, 'image');
  assert.equal(sub, 'save');
  if (fault === 'save') process.exit(1);
  if (fault === 'foreign' || fault === 'wrong-build') {
    const other = read(imageFile);
    other.labels[fault === 'foreign' ? ownerLabel : 'io.lexiflow.build-id'] = 'foreign';
    fs.writeFileSync(imageFile, JSON.stringify(other));
  }
  fs.copyFileSync(imageFile, flag('--output'));
  return {};
}

function installHost() {
  for (const key of ['NODE_OPTIONS', 'PRIVATE_TOKEN', 'DOCKER_HOST', 'CONTAINER_HOST', 'CONTAINER_CONNECTION'])
    assert.equal(process.env[key], undefined);
  assert.equal(process.env.LEXIFLOW_RELEASE_ARM64_DOCKER_HOST, endpoint);
  Object.defineProperties(process, { platform: { value: 'darwin' }, arch: { value: 'arm64' } });
  const daily = Array.from({ length: 11 }, (_, i) => 'daily-' + i);
  const isolated = { images: [], containers: new Map(), volumes: new Map([['foreign', { Name: 'foreign' }]]) };
  const before = structuredClone({ daily, isolated });
  const state = { nextId: 0, events: [] };
  let loaded, binding;
  const real = child.spawnSync;
  child.spawnSync = (file, args, options) => {
    if (file === '/usr/bin/getconf') return ok(root + '\n');
    if (file === 'python3' && args.includes('ops.release.host_resources.release_docker_preflight')) {
      assert.equal(options.env.LEXIFLOW_RELEASE_ARM64_DOCKER_HOST, endpoint);
      // 每个子进程实际重算一次，其余命令在本次模拟引擎上复用相同答复。
      return binding ??= real(file, args, options);
    }
    if (file !== 'podman') return real(file, args, options);
    if (args[0] !== '--url' || args[1] !== endpoint || options.env.CONTAINER_HOST !== endpoint
      || options.env.DOCKER_HOST !== endpoint) {
      daily.push(args);
      throw new Error('DAILY_ENGINE_SELECTED');
    }
    if (args[2] === 'load' && !args.at(-1).endsWith('invalid-runtime-image.tar')) {
      loaded = read(args.at(-1));
      log('load ' + loaded.image);
    }
    return podman(isolated, state, args.slice(2), loaded?.image, loaded?.identity.buildIdentity);
  };
  net.createServer = () => ({ once() {}, listen(port, host, cb) {
    assert.equal(port, 18082); assert.equal(host, '127.0.0.1'); cb();
  }, close(cb) { cb(); } });
  globalThis.fetch = async () => {
    const { softwareVersion, apiContract, sqlVersion, dataset } = loaded.identity;
    const { bytes, ...fields } = dataset;
    return { ok: true, json: async () => ({ softwareVersion, apiContract, mode: 'formal', ready: true,
      reason: 'OK', datasetVersion: loaded.version, publishedDataset: { ...fields, sqlVersion } }) };
  };
  syncBuiltinESMExports();
  process.on('exit', () => {
    assert.deepEqual({ daily, isolated }, before);
    log('clean ' + daily.length);
  });
}

if (process.argv[1].endsWith('synthetic-engine.mjs')) console.log(JSON.stringify(docker(process.argv.slice(2))));
else if (process.argv[1].endsWith('build-synthetic-release-candidates.mjs')) {
  // 不依赖检出中的 npm 包。用既有合成扩展生成器打包，仍由原校验器核对 ZIP 和身份。
  const zip = new URL('../../ops/release/tests/zip-fixture.mjs', import.meta.url);
  registerHooks({ resolve(specifier, context, next) {
    if (!specifier.endsWith('/extension/scripts/packaging/package-extension-release.mjs'))
      return next(specifier, context);
    const stub = `import { extensionBytes } from '${zip}';
      export function createExtensionZip({ buildIdentity, expectedDataset }) {
        return { archive: extensionBytes(buildIdentity, expectedDataset) };
      }`;
    return { shortCircuit: true, url: 'data:text/javascript,' + encodeURIComponent(stub) };
  } });
} else installHost();
