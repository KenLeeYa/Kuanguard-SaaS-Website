import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
const source = fs.readFileSync(new URL('../src/lib/report-quality.ts', import.meta.url), 'utf8');
const sandbox = { exports: {} };
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, sandbox);
const { reportQuality } = sandbox.exports;
test('report QA handles current manifest, legacy responses and missing evidence without false passes', () => {
  const qa = { structural: 'generated_and_reopened', production_ready: false };
  assert.equal(reportQuality({manifest:{qa}}), qa);
  assert.equal(reportQuality({qa}), qa);
  assert.equal(reportQuality({result:{qa}}), qa);
  assert.equal(reportQuality({manifest:{qa}, result:{}}), qa);
  assert.equal(reportQuality({manifest:{qa}, result:{qa:{production_ready:true}}}), qa);
  assert.equal(reportQuality({}), null);
  assert.equal(reportQuality({manifest:{qa:[]}, qa:false}), null);
});

const { reportChecks, reportStage } = sandbox.exports;
test('QA compares nested evidence without depending on JSON key order and never passes absent evidence', () => {
  const snapshot = { statistics: { count: 2, severity: { High: 2, Low: 0 } }, sources: [{ id: 'source', sha256: 'abc' }], template_version: 'v1', report_version: 3, scope_version: 2 };
  const manifest = { ...snapshot, statistics: { severity: { Low: 0, High: 2 }, count: 2 } };
  const checks = reportChecks({ snapshot, manifest });
  assert.equal(checks.find(c => c.label === '快照與產物統計').state, 'confirmed');
  assert.equal(checks.find(c => c.label === '必要章節與缺漏欄位').state, 'unknown');
  assert.equal(reportChecks({ snapshot, manifest: { ...manifest, report_version: 2 } }).find(c => c.label === '報告版本').state, 'mismatch');
  assert.ok(reportChecks({}).every(c => c.state === 'unknown'));
  assert.equal(reportChecks({ snapshot, manifest: { ...manifest, sources: [{ id: 'different' }] } }).find(c => c.label === '來源清單').state, 'mismatch');
});
test('report stage distinguishes retry queue, generated evidence and manual review without fake readiness', () => {
  assert.match(reportStage({ status: 'failed', queue_status: 'queued' }), /重新排隊/);
  assert.match(reportStage({ status: 'completed', manifest: { qa: { visual: 'requires_per_page_review' } } }), /待人工/);
  assert.match(reportStage({ status: 'processing' }), /尚未回報/);
  assert.match(reportStage({ status: 'completed' }), /確認發布檢核/);
  assert.match(reportStage({}), /尚未取得/);
});

test('empty QA evidence is not a confirmed check', () => { assert.equal(reportChecks({ manifest: { statistics: {} }, snapshot: { statistics: {} } })[0].state, 'unknown'); });

test('SQL UTC timestamps and explicit timezone timestamps represent the same scheduling instant', () => {
  const context = { exports: {} };
  const source = fs.readFileSync(new URL('../src/lib/datetime.ts', import.meta.url), 'utf8');
  vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, context);
  const { timestamp } = context.exports;
  assert.equal(timestamp('2026-09-23T01:00:00').getTime(), timestamp('2026-09-23T09:00:00+08:00').getTime());
  assert.equal(timestamp('2026-09-23T01:00:00.123').getTime(), timestamp('2026-09-23T01:00:00.123Z').getTime());
});

test('shared form status does not turn a successful read-only preview into a persistence claim', () => {
  const source = fs.readFileSync(new URL('../src/components/workspace-form-state.tsx', import.meta.url), 'utf8');
  let state = { dirty: 0, saving: 0, conflict: 0, saved: true };
  const context = { exports: {}, require: name => name === 'react' ? {
    useEffect() {}, useState: () => [state, () => {}],
  } : name === 'react/jsx-runtime' ? { jsx: (type, props) => ({ type, props }) } : { useDirtyForm() {} } };
  vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX } }).outputText, context);
  const message = () => context.exports.WorkspaceFormState().props.children;
  assert.doesNotMatch(message(), /已確認儲存|已儲存|已發布/);
  assert.match(message(), /操作.*完成|完成.*操作/);
  state = { ...state, saving: 1, saved: false };
  assert.doesNotMatch(message(), /正在儲存/);
  state = { ...state, saving: 0, dirty: 1 };
  assert.match(message(), /尚未儲存/);
  state = { ...state, dirty: 0, conflict: 1 };
  assert.match(message(), /版本衝突/);
});

test('SHC check status labels cover all five outcomes and never label other services', () => {
  const context = { exports: {} };
  const source = fs.readFileSync(new URL('../src/lib/check-status.ts', import.meta.url), 'utf8');
  vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, context);
  const { checkStatusLabel } = context.exports;
  assert.equal(checkStatusLabel('SHC', 'passed'), '檢核通過');
  assert.equal(checkStatusLabel('SHC', 'failed'), '檢核失敗');
  assert.equal(checkStatusLabel('SHC', 'not_applicable'), '不適用');
  assert.equal(checkStatusLabel('SHC', 'not_tested'), '未檢測');
  assert.equal(checkStatusLabel('SHC', 'insufficient'), '證據不足');
  assert.equal(checkStatusLabel('SHC', ''), '狀態待確認');
  assert.equal(checkStatusLabel('VA', 'failed'), null);
  assert.equal(checkStatusLabel('WVA', 'passed'), null);
  const workspace = fs.readFileSync(new URL('../src/components/findings-workspace.tsx', import.meta.url), 'utf8');
  assert.match(workspace, /key: "check_status", title: "檢核狀態"/);
  assert.match(workspace, /column:\$\{key\}/);
  assert.match(workspace, /selected\.service_code === "SHC"/);
  const customer = fs.readFileSync(new URL('../src/components/customer.tsx', import.meta.url), 'utf8');
  assert.match(customer, /key: "check_status", title: "檢核狀態"/);
  assert.match(customer, /f\.service_code === "SHC"/);
  const ui = fs.readFileSync(new URL('../src/components/ui.tsx', import.meta.url), 'utf8');
  assert.match(ui, /not_applicable: "不適用"/);
});
