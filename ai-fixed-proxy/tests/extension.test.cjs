const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const assets = path.resolve(__dirname, '../assets');
const originalRules = [
  'DOMAIN,mcp.scys.com,DIRECT',
  'DOMAIN-SUFFIX,github.com,Proxies',
  'MATCH,Final',
];

const fullValues = {
  REPLACE_WITH_SERVER: 'fixed.example.test',
  REPLACE_WITH_PORT: 43210,
  REPLACE_WITH_CIPHER: 'aes-256-gcm',
  REPLACE_WITH_USERNAME: 'name"\\\n测试',
  REPLACE_WITH_PASSWORD: 'pw"\\\n测试',
};

function templateFile(mode) {
  return mode === 'ss' ? 'extension-ss.js' : 'extension-socks5.js';
}

// 按占位符填入参数；values 缺少的占位符保持原样，用于测试漏填。
function fill(script, values) {
  for (const [placeholder, value] of Object.entries(values)) {
    script = script.replace(`"${placeholder}"`, JSON.stringify(value));
  }
  return script;
}

function run(script, file) {
  const context = vm.createContext({});
  vm.runInContext(script, context, { filename: file });
  return context;
}

function load(mode, values = fullValues) {
  const file = templateFile(mode);
  const script = fs.readFileSync(path.join(assets, file), 'utf8');
  return run(fill(script, values), file);
}

function baseConfig() {
  return {
    proxies: [{ name: '机场节点', type: 'ss' }],
    'proxy-groups': [{ name: 'Final', type: 'select', proxies: ['机场节点', 'DIRECT'] }],
    rules: [...originalRules],
    dns: { enable: true },
  };
}

for (const mode of ['ss', 'socks5']) {
  test(`${mode}: AI 规则优先，原规则与其他配置保留`, () => {
    const context = load(mode);
    const input = baseConfig();
    const groups = input['proxy-groups'];
    const dns = input.dns;
    const output = context.main(input);

    assert.equal(output, input);
    assert.equal(output.proxies.length, 2);
    assert.equal(output.proxies[1].name, 'MyFixedProxy');
    assert.equal(output.proxies[1].type, mode);
    assert.equal(output.proxies[1].password, 'pw"\\\n测试');
    assert.equal(output['proxy-groups'], groups);
    assert.equal(output.dns, dns);
    assert.equal(output.rules.length, 13 + originalRules.length);
    assert.equal(output.rules[0], 'DOMAIN-SUFFIX,anthropic.com,MyFixedProxy');
    assert.equal(output.rules[12], 'DOMAIN-SUFFIX,generativelanguage.googleapis.com,MyFixedProxy');
    assert.equal(JSON.stringify(output.rules.slice(13)), JSON.stringify(originalRules));
    assert.equal(output.rules.at(-1), 'MATCH,Final');
  });

  test(`${mode}: 重复执行不会累加节点或规则`, () => {
    const context = load(mode);
    const output = context.main(baseConfig());
    const firstRules = JSON.stringify(output.rules);
    context.main(output);
    assert.equal(output.proxies.length, 2);
    assert.equal(JSON.stringify(output.rules), firstRules);
  });

  test(`${mode}: 同名节点或策略组冲突时停止`, () => {
    const context = load(mode);
    const nodeConflict = baseConfig();
    nodeConflict.proxies.push({ name: 'MyFixedProxy', type: 'direct' });
    assert.throws(() => context.main(nodeConflict), /冲突/);

    const groupConflict = baseConfig();
    groupConflict['proxy-groups'].push({ name: 'MyFixedProxy', type: 'select' });
    assert.throws(() => context.main(groupConflict), /冲突/);
  });

  test(`${mode}: 未填写参数或缺少原规则时停止`, () => {
    const source = fs.readFileSync(path.join(assets, templateFile(mode)), 'utf8');
    const context = vm.createContext({});
    vm.runInContext(source, context);
    assert.throws(() => context.main(baseConfig()), /请先填写/);
    assert.throws(() => load(mode).main({}), /rules/);
  });

  test(`${mode}: 端口未填写时停止`, () => {
    const { REPLACE_WITH_PORT, ...withoutPort } = fullValues;
    assert.throws(() => load(mode, withoutPort).main(baseConfig()), /请先填写/);
  });
}

test('ss: 加密方法未填写时停止', () => {
  const { REPLACE_WITH_CIPHER, ...withoutCipher } = fullValues;
  assert.throws(() => load('ss', withoutCipher).main(baseConfig()), /请先填写/);
});

test('socks5: 删除用户名和密码两行即为无认证节点', () => {
  const file = templateFile('socks5');
  const source = fs.readFileSync(path.join(assets, file), 'utf8');
  const noAuth = source
    .split('\n')
    .filter(line => !/^\s*(username|password):/.test(line))
    .join('\n');
  const { REPLACE_WITH_USERNAME, REPLACE_WITH_PASSWORD, ...values } = fullValues;
  const proxy = run(fill(noAuth, values), file).main(baseConfig()).proxies[1];
  assert.equal(proxy.type, 'socks5');
  assert.equal('username' in proxy, false);
  assert.equal('password' in proxy, false);
});

test('两种模板默认都不声称支持 UDP', () => {
  assert.equal(load('socks5').main(baseConfig()).proxies[1].udp, false);
  assert.equal(load('ss').main(baseConfig()).proxies[1].udp, false);
});
