import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const workflow = readFileSync('.github/workflows/sync_schema_files.yml', 'utf8');
const script = workflow.split('          script: |\n')[1].split('\n      - ')[0]
    .split('\n').map(line => line.slice(12)).join('\n');
const runScript = new Function('require', 'core', script);
const install = readFileSync('.github/workflows/install.yml', 'utf8');
const manifest = JSON.parse(readFileSync('deps/tools/schema-manifest.json', 'utf8'));
manifest.source = { repository: 'MaaXYZ/MaaFramework', ref: install.match(/MAAFW_VERSION: "([^"]+)"/)[1] };

function check({ source = install, snapshot = manifest, missing = false, corrupt = false } = {}) {
    const outputs = {};
    const fs = {
        existsSync: path => !missing && require('node:fs').existsSync(path),
        readFileSync: (path, encoding) => {
            if (path.endsWith('install.yml')) return source;
            if (path.endsWith('schema-manifest.json')) {
                if (snapshot === null) throw Object.assign(new Error('missing'), { code: 'ENOENT' });
                return JSON.stringify(snapshot);
            }
            return corrupt ? Buffer.from('corrupt') : readFileSync(path, encoding);
        },
    };
    runScript(name => name === 'node:fs' ? fs : require(name), {
        setOutput: (name, value) => { outputs[name] = value; }, info() {},
    });
    return outputs;
}

test('current framework tag and six hashes match: skip sync', () => {
    assert.equal(check().changed, 'false');
    assert.equal(check().ref, manifest.source.ref);
});
test('version change triggers sync', () => {
    assert.equal(check({ source: install.replace(`MAAFW_VERSION: "${manifest.source.ref}"`, 'MAAFW_VERSION: "v999.0.0"') }).changed, 'true');
});
test('unrelated install change does not trigger sync', () => {
    assert.equal(check({ source: install.replace('MXU_VERSION:', 'MXU_VERSION_UNRELATED:') }).changed, 'false');
});
test('missing manifest, missing file, corrupt file and foreign source trigger repair', () => {
    assert.equal(check({ snapshot: null }).changed, 'true');
    assert.equal(check({ missing: true }).changed, 'true');
    assert.equal(check({ corrupt: true }).changed, 'true');
    assert.equal(check({ snapshot: { ...manifest, source: { repository: 'other', ref: manifest.source.ref } } }).changed, 'true');
});
test('empty, latest, expression and duplicate versions fail closed', () => {
    for (const value of ['""', 'latest', '${{ vars.VERSION }}', '"v5.15.0"\n  MAAFW_VERSION: "v5.16.0"']) {
        assert.throws(() => check({ source: install.replace(`"${manifest.source.ref}"`, value) }), /固定版本/);
    }
});
test('CRLF install workflow is supported', () => {
    assert.equal(check({ source: install.replace(/\r?\n/g, '\r\n') }).changed, 'false');
});
