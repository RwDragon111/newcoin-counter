import assert from 'node:assert/strict';
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';
import {identity, wifi} from './app/win_start.mjs';

const address = '192.168.1.72';
const nets = {WiFi:[{address,internal:false,cidr:address+'/24'}]};

test('Windows: require a single configured private IPv4, ignoring duplicate lines', () => {
  assert.equal(wifi(address+'\r\n'+address+'\r\n',nets).address,address);
  for (const out of ['',address+'\r\n10.0.0.3','8.8.8.8','192.168.1.99','127.0.0.1'])
    assert.throws(() => wifi(out,nets));
});

test('Windows: do not fall back to another identity or contact a public address', async t => {
  const base = mkdtempSync(join(tmpdir(),'Ньюкоины тест '));
  t.after(() => rmSync(base,{recursive:true,force:true}));
  const acme = join(base,'duckdns','acme','certificates');
  mkdirSync(acme,{recursive:true});
  const host = 'test-fixture.duckdns.org';
  writeFileSync(join(acme,host+'.crt'),'bad cert');
  writeFileSync(join(acme,host+'.issuer.crt'),'bad issuer');
  writeFileSync(join(acme,host+'.key'),'bad key');
  const resolve = async name => {
    assert.equal(name,host);
    return [{family:4,address},{family:4,address:'8.8.8.8'}];
  };
  await assert.rejects(identity(base,{address},resolve),/DNS/);
  await assert.rejects(identity(base,{address},async () => [{family:4,address}]),/PEM|decoder|cert/i);
  const manual = join(base,'https','domain');
  mkdirSync(manual,{recursive:true});
  writeFileSync(join(manual,'hostname.txt'),'https://bad.example');
  await assert.rejects(identity(base,{address},resolve),/hostname/);
});
