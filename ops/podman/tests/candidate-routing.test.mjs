import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { apiContract } from '../../../scripts/contracts/contract-lock.mjs';

import test from 'node:test';
import assert from 'node:assert/strict';
import child from 'node:child_process';
import { registerHooks, syncBuiltinESMExports } from 'node:module';

const target = { candidateDirectory: '/synthetic/candidate', candidateSha256: 'a'.repeat(64) };
const endpointKey = 'LEXIFLOW_RELEASE_ARM64_DOCKER_HOST';

const endpoint = 'unix:///synthetic/isolated.sock';
const digest = 'b'.repeat(64);
const image = 'sha256:' + 'c'.repeat(64);
const identity = { schemaVersion: 1, baseVersion: '1.2.3', chromeVersion: '1.2.3.1', channel: 'release',
  dirty: false, softwareVersion: '1.2.3', sourceCommit: '1'.repeat(40),
  buildId: '2'.repeat(64), sourceSha256: '3'.repeat(64) };
const dataset = { releaseId: 'a', preparationId: 'b', ruleId: 'r', sqlVersion: 'v1', sha256: '4'.repeat(64) };
const proof = { buildIdentity: identity, candidateSha256: target.candidateSha256, manifestSha256: '5'.repeat(64),
  manifest: { artifacts: [{ role: 'extension', metadata: { expectedDataset: dataset } },
    { role: 'dataset', sha256: dataset.sha256 },
    { role: 'runtime-image', platform: 'linux/arm64', path: 'images/linux-arm64/runtime-image.tar', imageDigest: image }] } };
const archiveError = 'Error: unable to load image: payload does not match any of the supported image formats:\n * oci-archive: loading index: open /fixture/index.json: no such file or directory\n * docker-archive: loading tar component "manifest.json": file does not exist';
const pullError = 'Error: pinging container registry 127.0.0.1:65534: dial tcp 127.0.0.1:65534: connect: connection refused';
const ok = (stdout = '') => ({ status: 0, stdout: typeof stdout === 'string' ? stdout : JSON.stringify(stdout) });
const absent = { status: 1 };
const refusal = stderr => ({ status: 125, stderr });

// 合成宿主及制品只在这个测试进程替换，执行实际 Node 入口、控制流和私有命令环境。
async function loadCandidateRuntime() {
  const custom = registerHooks({
    resolve(specifier, context, next) {
      if (context.parentURL?.endsWith('/single-runtime-candidate.mjs')) {
        const code = specifier.endsWith('/source-build-identity.mjs')
          ? 'export const resolveBuildIdentity=()=>(' + JSON.stringify(identity) + '),assertBuildIdentityMatches=()=>{};'
          : specifier.endsWith('/release-candidate-verifier.mjs')
            ? 'export const verifyReleaseCandidate=async()=>(' + JSON.stringify(proof) + ');' : null;
        if (code) return { shortCircuit: true, url: 'data:text/javascript,' + encodeURIComponent(code) };
      }
      return next(specifier, context);
    },
  });
  try { return (await import('../candidates/check-podman-candidate-lifecycle.mjs')).runCandidateRuntime; }
  finally { custom.deregister(); }
}
const runCandidateRuntime = await loadCandidateRuntime();

test('an old target-only request cannot select the daily machine even with a configured socket', async t => {
  const calls = [];
  const daily = Array.from({ length: 11 }, (_, i) => 'service-' + i);
  const original = child.spawnSync;
  const previous = process.env[endpointKey];
  process.env[endpointKey] = 'unix:///synthetic/isolated.sock';
  t.mock.method(child, 'spawnSync', (file, args, options) => {
    if (file !== 'podman') return original(file, args, options);
    const engine = options.env.CONTAINER_HOST === process.env[endpointKey] ? 'isolated' : 'daily';
    calls.push([engine, ...args]);
    return { status: 0, stdout: JSON.stringify([{ State: 'running', services: daily }]) };
  });
  syncBuiltinESMExports();
  try {
    const result = await runCandidateRuntime({ target });
    assert.deepEqual(calls, []);
    assert.equal(result.failure.code, 'REQUEST_INVALID');
    assert.equal(result.cleanup.settled, false);
  } finally {
    if (previous === undefined) delete process.env[endpointKey];
    else process.env[endpointKey] = previous;
    t.mock.restoreAll();
    syncBuiltinESMExports();
  }
});

async function fixture(t) {
  const temp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'lf-route-')));
  fs.chmodSync(temp, 0o700);
  const props = ['platform','arch'].map(key => Object.getOwnPropertyDescriptor(process,key));
  const keys = [endpointKey, 'CONTAINER_HOST', 'DOCKER_HOST'];
  const previous = keys.map(key => process.env[key]);
  const daily = { services: Array.from({length:11}, (_,i) => 'daily-' + i), writes: [] };
  const isolated = { images: [], containers: new Map(), volumes: new Map([['foreign', {Name:'foreign'}]]) };
  const initial = structuredClone({ daily, isolated });
  const calls = [];
  const state = { digest, mode: '', nextId: 0, corrupt: false, events: [] };
  t.after(() => {
    keys.forEach((key,i) => { if(previous[i]===undefined) delete process.env[key]; else process.env[key]=previous[i]; });
    Object.defineProperties(process, { platform: props[0], arch: props[1] });
    t.mock.restoreAll();
    syncBuiltinESMExports();
    fs.rmSync(temp, { recursive:true, force:true });
    assert.deepEqual(daily, initial.daily);
    assert.deepEqual(isolated.volumes.get('foreign'), initial.isolated.volumes.get('foreign'));
    assert.ok(calls.every(row => row.endpoint === endpoint));
  });
  Object.defineProperties(process, { platform: {value:'darwin'}, arch: {value:'arm64'} });
  Object.assign(process.env, { [endpointKey]:endpoint,
    CONTAINER_HOST:'unix:///daily', DOCKER_HOST:'unix:///daily' });
  const mkdtemp = fs.mkdtempSync;
  t.mock.method(fs,'mkdtempSync', prefix => mkdtemp(path.join(temp,path.basename(prefix))));
  t.mock.method(net, 'createServer', () => ({once() {}, listen(port,host,cb) {
    assert.equal(host,'127.0.0.1'); assert.equal(port,18082); cb();
  }, close(cb) { cb(); }}));
  t.mock.method(globalThis, 'fetch', async () => ({ok:true,json:async()=>({
    softwareVersion:identity.softwareVersion,apiContract:apiContract(),mode:'formal',ready:true,
    reason:'OK',datasetVersion:1,publishedDataset:dataset,
  })}));
  t.mock.method(child,'spawnSync',(file,args,{env})=>{
    if(file==='/usr/bin/getconf')return ok(temp+'\n');
    if(file==='python3')return env[endpointKey]===endpoint ? ok(state.digest+'\n') : absent;
    assert.equal(file,'podman');
    const selected = args[0]==='--url' ? args[1] : env.CONTAINER_HOST;
    calls.push({ endpoint:selected, args:args.slice(2) });
    if(selected!==endpoint){ daily.writes.push(args); return absent; }
    assert.equal(env.CONTAINER_HOST, endpoint);
    assert.equal(env.DOCKER_HOST, endpoint);
    assert.equal(args[0], '--url');
    return podman(isolated,state,args.slice(2));
  });
  syncBuiltinESMExports();
  return { state, isolated, initial: initial.isolated, calls, run:()=>runCandidateRuntime({target,podmanBindingSha256:digest}) };
}

function podman({images,containers,volumes}, state, args) {
  const [op,sub] = args, last = args.at(-1);
  const byId = id => [...containers.values()].find(c=>c.Id===id);
  const flag = key => args[args.indexOf(key)+1];
  const labels = () => Object.fromEntries([flag('--label').split('=')]);
  const volume = (Name,Labels) => ({Name,Labels,Driver:'local',Mountpoint:'/data/'+Name,CreatedAt:'now'});
  const hash = char => ok(char.repeat(64)+'  /data\n');
  const initHash = char => ok(char.repeat(64)+'  .lexiflow-initializing\n');
  const exit = c => { c.State={Status:'exited',ExitCode:1}; return ok(); };
  if(op==='ps')return ok([...containers.values()]);
  if(op==='image'&&sub==='exists')return images.includes(last)?ok():absent;
  if(op==='image'&&sub==='inspect')return ok([{Id:image,Os:'linux',Architecture:'arm64',Labels:{
    'org.opencontainers.image.version':identity.softwareVersion,'org.opencontainers.image.revision':identity.sourceCommit,
    'io.lexiflow.build-id':identity.buildId,'io.lexiflow.source-sha256':identity.sourceSha256,'io.lexiflow.image-role':'runtime',
  }}]);
  if(op==='load'){
    if(last.endsWith('invalid-runtime-image.tar'))return refusal(state.mode==='bad-load'?'connection refused':state.loadError??archiveError);
    images.push(image);
    if(state.mode==='drift')state.digest='f'.repeat(64);
    return ok();
  }
  if(op==='pull'){
    if(state.mode==='timeout')return {status:null,error:{code:'ETIMEDOUT'}};
    const [,token]=/^127\.0\.0\.1:65534\/lexiflow-acceptance\/no-such-([a-f0-9]{32}):invalid$/.exec(last);
    return refusal((state.pullError??pullError).replaceAll('TOKEN',token));
  }
  if(op==='rmi'){ if(state.mode!=='residue')images.splice(images.indexOf(last),1); return ok(); }
  if(op==='volume'){
    if(sub==='ls')return ok([...volumes.values()]);
    if(sub==='inspect')return ok([volumes.get(last)]);
    if(sub==='create'){ volumes.set(last,volume(last,labels())); return ok(); }
    if(sub==='rm'){ volumes.delete(last); return ok(); }
  }
  if(op==='container'&&sub==='exists')return containers.has(last)?ok():absent;
  if(op==='inspect')return ok([containers.get(last)]);
  if(op==='port'){
    const holder=byId(sub);
    if(!holder?.Published || holder.State.Status!=='running' || last!=='8080/tcp')return absent;
    return ok(state.mode==='wrong-binding'?'127.0.0.1:18081\n':'127.0.0.1:18082\n');
  }
  if(op==='logs')return ok('lexiflow-runtime: volume-unknown-content\n');
  if(op==='run'&&args.includes('--rm')){
    const v=volumes.get(flag('--volume').split(':')[0]);
    if(last.includes('.lexiflow-initializing')){
      assert.ok(args.includes('--read-only'));
      assert.ok(flag('--volume').endsWith(':/var/lib/lexiflow:ro'));
      assert.equal(v,state.observedVolume);
      state.events.push('read:'+v.marker);
      if(v.marker!=='initializing')return absent;
      return initHash(state.mode==='changed-marker'?'f':'a');
    }
    if(last.includes('printf foreign'))v.foreign=true;
    if(last.includes('LEXIFLOW-CORRUPT-DB'))state.corrupt=true;
    if(last.includes('mv -f'))state.corrupt=false;
    return hash(last.includes('lexiflow-ready')?'a':state.corrupt?'b':'c');
  }
  if(op==='run'||op==='create'){
    const name=flag('--name');
    if(containers.has(name)){
      const owner=containers.get(name);
      state.events.push('collision');
      const other=state.mode==='wrong-name'?'unrelated':name;
      const id=state.mode==='wrong-id'?'f'.repeat(64):owner.Id;
      if(state.mode==='collision')return refusal('Error: remote service unavailable');
      if(state.mode==='collision-ok')return ok();
      if(state.mode==='quoted-id')return refusal(`Error: error creating container storage: the container name "${name}" is already in use by "${id}".`);
      const reason=`Error: creating container storage: the container name "${other}" is already in use by ${id}. You have to remove that container to be able to reuse that name: that name is already in use`;
      if(state.mode==='remote-name')return refusal(reason+'\n');
      if(state.mode==='mixed-name')return refusal(reason+'; Error: remote service unavailable\n');
      return refusal(reason+', or use --replace to instruct Podman to do so.');
    }
    const published=args.includes('127.0.0.1:18082:8080');
    if(name.endsWith('-port')){
      state.events.push('port');
      if(state.mode==='port')return refusal('Error: remote service unavailable');
      if(state.mode==='port-ok')return ok();
      if(!published||![...containers.values()].some(c=>c.Published&&c.State.Status==='running'))
        return refusal('Error: no target listener');
      if(state.remotePort){
        const holder=containers.get(name.slice(0,-5)+'-holder');
        const rejected={Id:'f'.repeat(64),Image:image,Labels:labels(),State:{Status:'configured'}};
        containers.set(name,rejected);
        if(state.mode==='holder-stopped')holder.State.Status='exited';
        if(state.mode==='holder-replaced')holder.Id='e'.repeat(64);
        if(state.mode==='binding-lost')holder.Published=false;
        if(state.mode==='reject-running')rejected.State.Status='running';
        if(state.mode==='reject-foreign')rejected.Labels={};
        return state.remotePort;
      }
      if(state.mode==='pasta')return refusal("Error: pasta failed with exit code 1:\nFailed to bind port 18082 (Address already in use) for option '-t 127.0.0.1/18082-18082:8080-8080'");
      if(state.mode==='tcp4')return refusal('Error: cannot listen on the TCP port: listen tcp4 127.0.0.1:18082: bind: address already in use');
      const port=state.mode==='wrong-port'?18081:18082;
      const reason=`Error: rootlessport listen tcp 127.0.0.1:${port}: bind: address already in use`;
      if(state.mode==='port-exit')return {status:1,stderr:reason};
      if(state.mode==='mixed-error')return refusal('Error: remote service unavailable\n'+reason);
      return refusal(reason);
    }
    if(name===state.interruptedName){
      const retained=volumes.get(flag('--volume').split(':')[0]);
      assert.equal(retained,state.observedVolume);
      state.events.push('retry:'+retained.marker);
    }
    const mounts=args.flatMap((v,i)=>{
      if(v!=='--volume')return [];
      const [Name,Destination]=args[i+1].split(':');
      if(!volumes.has(Name))volumes.set(Name,volume(Name,{}));
      return [{Name,Destination,Type:'volume',RW:true}];
    });
    const c={Id:String(++state.nextId).padStart(64,'0'),Image:image,Labels:labels(),Mounts:mounts,Published:published,
      State:{Status:op==='create'?'created':'running'}};
    containers.set(name,c);
    if(state.mode==='foreign')c.Labels={};
    if(volumes.get(mounts[0]?.Name)?.foreign||state.corrupt)exit(c);
    return ok(c.Id);
  }
  if(op==='exec'&&last.includes('.lexiflow-initializing')){
    const c=byId(sub);
    state.observedVolume=volumes.get(c.Mounts[0].Name);
    state.observedVolume.marker='initializing';
    state.interruptedName=[...containers].find(([,v])=>v===c)[0];
    state.events.push('observe:initializing');
    return initHash('a');
  }
  if(op==='exec')return last.includes('kill -KILL')?exit(containers.get(sub)??byId(sub)):hash('a');
  if(op==='stop'||op==='kill'){
    const c=byId(last);
    if(op==='kill'){
      const v=volumes.get(c.Mounts[0].Name);
      assert.equal(v,state.observedVolume);
      if(state.mode==='replaced-volume')v.CreatedAt='replacement';
      if(state.mode==='late-kill')v.marker='ready';
      if(state.mode==='pending')v.marker='ready.pending';
      if(state.mode==='lost-marker')delete v.marker;
      state.events.push('kill:'+v.marker);
      c.State={Status:'exited',ExitCode:state.mode==='wrong-exit'?1:137};
      return ok();
    }
    return exit(c);
  }
  if(op==='rm'){for(const [name,c] of containers)if(c.Id===last)containers.delete(name);return ok();}
  throw new Error('Unexpected fake command '+op);
}

test('two engines: full lifecycle interrupts init, retries, cleans and repeats on the isolated engine', async t=>{
  const f=await fixture(t);
  for(let attempt=1;attempt<=2;attempt++){
    const out=await f.run();
    assert.equal(out.status,'PASS',JSON.stringify(out.failure));
    assert.equal(out.cleanup.settled,true);
    assert.deepEqual(f.isolated,f.initial);
    assert.deepEqual(f.state.events.splice(0),['collision','port','observe:initializing',
      'kill:initializing','read:initializing','retry:initializing']);
    for(const command of ['pull','kill','rmi'])assert.equal(f.calls.filter(c=>c.args[0]===command).length,attempt);
    assert.equal(f.calls.filter(c=>c.args[0]==='load').length,2*attempt);
    assert.ok(!JSON.stringify(out).includes(endpoint));
  }
});

for(const mode of ['collision','wrong-name','wrong-id','collision-ok','mixed-name','port','port-ok','wrong-port',
  'wrong-binding','port-exit','mixed-error'])test('conflict needs the reserved target: '+mode,async t=>{
  const f=await fixture(t);
  f.state.mode=mode;
  const out=await f.run();
  assert.equal(out.status,'FAIL',JSON.stringify(out.failure));
  assert.notEqual(out.phases[0].status,'PASS');
  assert.deepEqual(f.state.events, ['collision','wrong-name','wrong-id','collision-ok','mixed-name'].includes(mode)
    || mode==='wrong-binding'?['collision']:['collision','port']);
  assert.equal(out.cleanup.settled,true);
  assert.deepEqual(f.isolated,f.initial);
});

for(const mode of ['pasta','tcp4','quoted-id','remote-name'])test('remote conflict diagnostic: '+mode,async t=>{
  const f=await fixture(t);
  f.state.mode=mode;
  const out=await f.run();
  assert.equal(out.status,'PASS',JSON.stringify(out.failure));
  assert.deepEqual(f.isolated,f.initial);
});

// Podman 6.2.1 remote quotes a literal backslash and n, followed by a real line feed.
const gvproxy='Error: something went wrong with the request: "proxy already running for tcp on 127.0.0.1:18082\\n"\n';
test('gvproxy conflict requires both mappings on the same running holder',async t=>{
  const f=await fixture(t);
  f.state.remotePort={status:126,stderr:gvproxy};
  const out=await f.run();
  assert.equal(out.status,'PASS',JSON.stringify(out.failure));
  const ports=f.calls.filter(c=>c.args[0]==='port').map(c=>c.args);
  assert.equal(ports.length,2);
  assert.deepEqual(ports[0],ports[1]);
  assert.match(ports[0][1],/^[a-f0-9]{64}$/);
  assert.equal(ports[0][2],'8080/tcp');
  assert.equal(out.cleanup.settled,true);
  assert.deepEqual(f.isolated,f.initial);
});

for(const [mode,stderr,status=126] of [
  ['wrong-exit',gvproxy,125],['wrong-port',gvproxy.replace('18082','18081')],
  ['wrong-host',gvproxy.replace('127.0.0.1','0.0.0.0')],['wrong-protocol',gvproxy.replace('tcp','udp')],
  ['unescaped',gvproxy.replace('\\n','\n')],['missing-lf',gvproxy.trimEnd()],
  ['unrelated','Error: remote service unavailable\n'],['mixed',gvproxy+'Error: remote service unavailable\n'],
  ['mixed-inline',gvproxy.trimEnd()+'; Error: remote service unavailable\n'],
])test('reject unproven gvproxy conflict: '+mode,async t=>{
  const f=await fixture(t);
  f.state.remotePort={status,stderr};
  const out=await f.run();
  assert.equal(out.status,'FAIL',JSON.stringify(out.failure));
  assert.equal(out.failure.code,'PORT_CONFLICT_UNPROVEN');
  assert.deepEqual(f.state.events,['collision','port']);
  assert.equal(out.cleanup.settled,true);
  assert.deepEqual(f.isolated,f.initial);
});

for(const remotePort of [
  refusal('Error: rootlessport listen tcp 127.0.0.1:18082: bind: address already in use'),
  {status:126,stderr:gvproxy},
])for(const [mode,code] of [
  ['holder-stopped','PORT_HOLDER_NOT_RUNNING'],['holder-replaced','CONTAINER_ID_UNPROVEN'],
  ['binding-lost','PORT_BINDING_UNPROVEN'],['reject-running','PORT_CONFLICT_NOT_REJECTED'],
])test(`port diagnostic ${remotePort.status} cannot override ${mode}`,async t=>{
  const f=await fixture(t);
  Object.assign(f.state,{mode,remotePort});
  const out=await f.run();
  assert.equal(out.status,'FAIL',JSON.stringify(out.failure));
  assert.equal(out.failure.code,code);
  assert.equal(out.cleanup.settled,true);
  assert.deepEqual(f.isolated,f.initial);
});

test('retain a foreign container even after a matching gvproxy conflict',async t=>{
  const f=await fixture(t);
  Object.assign(f.state,{mode:'reject-foreign',remotePort:{status:126,stderr:gvproxy}});
  const out=await f.run();
  assert.equal(out.status,'BLOCKED');
  assert.equal(out.cleanup.settled,false);
  assert.deepEqual([...f.isolated.containers.values()].map(c=>c.Id),['f'.repeat(64)]);
});

for(const mode of ['late-kill','lost-marker','pending','changed-marker','wrong-exit'])
  test('interruption must still be provable before retry: '+mode,async t=>{
    const f=await fixture(t);
    f.state.mode=mode;
    const out=await f.run();
    assert.equal(out.status,'FAIL',JSON.stringify(out.failure));
    assert.notEqual(out.phases[4].facts.initInterrupted,true);
    assert.ok(f.state.events.includes('observe:initializing'));
    assert.ok(f.state.events.some(e=>e.startsWith('kill:')));
    assert.ok(!f.state.events.some(e=>e.startsWith('retry:')));
    assert.equal(out.cleanup.settled,true);
    assert.deepEqual(f.isolated,f.initial);
  });

// Podman 6.2.1 remote 的原始 stderr，仅替换临时目录和本次随机 token。
const remoteArchive=[
  'Error: unable to load image: payload does not match any of the supported image formats:',
  ' * oci: open index.json: not a directory',
  ' * oci-archive: loading index: openat index.json: no such file or directory',
  ' * docker-archive: loading tar component "manifest.json": file does not exist',
  ' * dir: reading version file "/TEMP/version": open /TEMP/version: not a directory',
].join('\n')+'\n';
const remotePull='Error: unable to copy from source docker://127.0.0.1:65534/lexiflow-acceptance/no-such-TOKEN:invalid: '+
  'initializing source docker://127.0.0.1:65534/lexiflow-acceptance/no-such-TOKEN:invalid: '+
  'fetching manifest invalid in 127.0.0.1:65534/lexiflow-acceptance/no-such-TOKEN: '+
  'pinging container registry 127.0.0.1:65534: Get "https://127.0.0.1:65534/v2/": '+
  'dial tcp 127.0.0.1:65534: connect: connection refused\n';

test('two engines: complete Podman 6.2.1 image diagnostics prove both rejections',async t=>{
  const f=await fixture(t);
  Object.assign(f.state,{loadError:remoteArchive,pullError:remotePull});
  for(const directory of ['/TEMP','/var/tmp/libpod-images-load.tar123456']){
    f.state.loadError=remoteArchive.replaceAll('/TEMP',directory);
    const out=await f.run();
    assert.equal(out.status,'PASS',JSON.stringify(out.failure));
    assert.equal(out.phases[0].facts.imageLoadFailureRejected,true);
    assert.equal(out.phases[0].facts.imagePullFailureRejected,true);
    assert.equal(out.cleanup.settled,true);
    assert.deepEqual(f.isolated,f.initial);
  }
});

const channel='Error: remote service unavailable';
const timeout='Error: unable to connect to Podman socket: dial unix /synthetic/isolated.sock: i/o timeout';
for(const [op,compact,full,altered] of [
  ['load',archiveError,remoteArchive,{
    index:archiveError.replace('index.json','index.json.bak'),
    manifest:remoteArchive.replace('manifest.json','manifest.json.bak'),
    directory:remoteArchive.replace('/TEMP','/OTHER'),
    missing:remoteArchive.split('\n').slice(0,-2).join('\n'),
    extra:remoteArchive.replace(' * docker-archive:',channel+'\n * docker-archive:'),
  }],
  ['pull',pullError,remotePull,{
    port:pullError.replaceAll('65534','65533'),
    reference:remotePull.replace('TOKEN','other'),
    repository:remotePull.replace('TOKEN: pinging','other: pinging'),
    url:remotePull.replace('65534/v2/','65533/v2/'),
    inline:remotePull.replace('pinging',channel+': pinging'),
  }],
]){
  for(const [reason,message] of Object.entries({
    channel,timeout,mixed:compact+'\n'+channel+'\n',slow:compact+'\n'+timeout+'\n',
    prefix:channel+'\n'+full,suffix:full+timeout+'\n',...altered,
  }))test('reject unproven image '+op+': '+reason,async t=>{
    const f=await fixture(t);
    f.state[op+'Error']=message;
    const out=await f.run();
    assert.equal(out.status,'FAIL',JSON.stringify(out.failure));
    assert.equal(out.failure.code,op==='load'?'IMAGE_LOAD_REJECTION_UNPROVEN':'IMAGE_PULL_REJECTION_UNPROVEN');
    assert.deepEqual(f.state.events,[]);
    assert.equal(out.cleanup.settled,true);
    assert.deepEqual(f.isolated,f.initial);
  });
}

test('two engines: invalid load reason and pull timeout fail with owned cleanup, then allow a clean retry',async t=>{
  const f=await fixture(t);
  for(const mode of ['bad-load','timeout','']){
    f.state.mode=mode;
    const out=await f.run();
    assert.equal(out.status,mode==='timeout'?'BLOCKED':mode?'FAIL':'PASS',JSON.stringify(out.failure));
    assert.equal(out.cleanup.settled,true);
    assert.deepEqual(f.isolated,f.initial);
  }
});

for(const mode of ['drift','residue','foreign','replaced-volume'])test('two engines: cleanup fails closed for '+mode,async t=>{
  const f=await fixture(t);
  f.state.mode=mode;
  const out=await f.run();
  assert.equal(out.status,'BLOCKED',JSON.stringify(out.failure));
  assert.equal(out.cleanup.settled,false);
  if(mode==='drift')assert.equal(f.calls.at(-1).args[0],'load');
  if(mode==='foreign')assert.equal(f.isolated.containers.size,1);
  if(mode==='residue')assert.deepEqual(f.isolated.images,[image]);
  if(mode==='replaced-volume')assert.ok([...f.isolated.volumes.values()].some(v=>v.CreatedAt==='replacement'));
});


test('a missing or changed engine is rejected before the first Podman command', async t=>{
  const f=await fixture(t);
  for(const value of ['', 'unix:///daily', 'unix:///synthetic/alias.sock']){
    process.env[endpointKey]=value;
    const out=await f.run();
    assert.equal(out.status,'BLOCKED');
    assert.equal(out.cleanup.settled,false);
    assert.deepEqual(f.calls,[]);
    assert.deepEqual(f.isolated,f.initial);
  }
});
