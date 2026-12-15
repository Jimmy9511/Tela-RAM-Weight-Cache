'use strict';
/**
 * Fake-DOM render test for the RAM weight panel (no browser, no Studio).
 *
 * Extracts the RAM panel <script> from patches/studio_index_panel.htmlfrag and
 * exercises the v22 family/envelope labels + notes:
 *   family ram_running, envelope-miss calibrating, family gate-failure
 *   calibrating, family ram_ok, exact not-fit.
 *
 * Run: node scripts\ram-weights-panel-selftest.js
 */
const fs = require('fs');
const path = require('path');
const root = path.resolve(__dirname, '..');
// Works in three layouts: installed Studio, local dev tree, release repo.
const candidates = [
  path.join(root, 'studio', 'static', 'index.html'),
  path.join(root, 'patches', 'studio_index_panel.htmlfrag'),
  path.join(root, 'patch', 'ram_panel.htmlfrag'),
];
const htmlPath = candidates.find((p) => fs.existsSync(p));
if (!htmlPath) { console.error('FAIL: RAM panel source not found in', candidates.join(', ')); process.exit(1); }
const html = fs.readFileSync(htmlPath, 'utf8');
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
const code = scripts.find((s) => s.includes("var API = '/api/ram-weights'"));
if (!code) { console.error('FAIL: RAM panel script missing in', htmlPath); process.exit(1); }

function mkEl(id) {
  return {
    id, style: {}, textContent: '', innerHTML: '', disabled: false, value: '', options: [],
    classList: {
      _s: new Set(),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      toggle(c) { this._s.has(c) ? this._s.delete(c) : this._s.add(c); },
      contains(c) { return this._s.has(c); },
    },
    _ev: {},
    addEventListener(ev, fn) { this._ev[ev] = fn; },
    click() { const f = this._ev.click; if (f) return f({ preventDefault() {} }); },
  };
}
const ids = ['rwChip', 'rwDot', 'rwChipTxt', 'rwPanel', 'rwBadge', 'rwRows', 'rwFiles', 'rwNote',
  'rwPlanSel', 'rwRootInput', 'rwReserveInput', 'rwEnableBtn', 'rwSaveBtn', 'rwUnloadBtn',
  'rwRefreshBtn', 'rwCloseBtn'];
const els = {};
for (const id of ids) els[id] = mkEl(id);
els.rwPlanSel.options = [{ value: 'auto' }, { value: 'both' }, { value: 'te' }, { value: 'dit' }];
els.rwPanel.classList.remove('rw-hidden'); // let refresh() paint without a chip click

global.document = {
  getElementById: (id) => els[id] || null,
  activeElement: null,
  readyState: 'complete',
  addEventListener() {},
};
global.setInterval = () => 0;
global.alert = (m) => console.log('ALERT', m);
global.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve(global.__STATUS) });
global.window = global;

const GIB = 2 ** 30;
const base = {
  ok: true, enabled: true, plan: 'auto', reserve_gb: 7.99, reserve_source: 'auto', mount_root: '',
  provider: { kind: 'managed', available: true },
  host: { available: 48.3 * GIB, total: 63.9 * GIB, commit_available: 140 * GIB },
  working_set: {
    present: true, valid: true, plan_mode: 'both', volume_bytes: 25.17 * GIB, root: 'V:\\',
    files: [
      { role: 'checkpoint', name: 'ckpt.safetensors', size: 10.9 * GIB, valid: true },
      { role: 'text_encoder', name: 'te.safetensors', size: 13.7 * GIB, valid: true },
    ],
  },
  history_current: 5, history_legacy: 8, history_families: 1, history_exact_only: 3,
  measurements: [{
    private_ws_peak: 14.3 * GIB, commit_peak: 28.7 * GIB, shared_ws_peak: 15.6 * GIB,
    samples: 20265, note: 'disk', signature_version: 2,
    payload_summary: '158f · 1.49MP · 像素帧 235M · audio=forced',
  }],
  busy: true, last_error: '',
  last_decision: {
    at: 1, mode: 'both', state: 'ram_running', match: 'family',
    why: '沿用同模型族 1 组基线（保守峰值 14.30 GiB；同族包络 158f · 1.49MP · 像素帧 235M；本次负载 141f · 1.51MP · 像素帧 214M · audio=forced）',
    family: {
      baselines: 1, peak: 14.3 * GIB, envelope_summary: '158f · 1.49MP · 像素帧 235M',
      current_summary: '141f · 1.51MP · 像素帧 214M · audio=forced',
    },
    memory: {
      volume: 25.17 * GIB, peak: 14.3 * GIB, reserve: 8.0 * GIB, required: 47.47 * GIB,
      available: 48.3 * GIB, available_after: 23.1 * GIB, rejected: [],
    },
  },
};
const noWs = { present: false, valid: false, files: [] };
const cases = [
  {
    name: 'family ram running labels',
    status: base,
    check: (h) => h.includes('同模型族复用（1 组') && h.includes('同模型族复用 · RAM both（运行中）')
      && h.includes('5 组可复用') && h.includes('1 个模型族') && h.includes('3 组仅精确匹配')
      && h.includes('158f · 1.49MP') && h.includes('audio=forced'),
  },
  {
    name: 'envelope miss labels',
    status: {
      ...base, busy: true, working_set: noWs,
      last_decision: {
        at: 1, mode: 'calibrate', state: 'calibrating', match: 'none',
        why: '同模型族已有 2 组基线，但本次负载超出已校准包络（本次 200f；同族已覆盖 158f）；先磁盘校准并记录',
        family: {
          baselines: 0, same_family: 2, envelope_summary: '158f · 1.49MP · 像素帧 235M',
          current_summary: '200f · 1.51MP · 像素帧 303M · audio=forced',
        },
      },
    },
    check: (h, n) => h.includes('新负载超出同族包络 · 磁盘校准（进行中）')
      && h.includes('同族 2 组，本次未覆盖') && n.includes('本次负载超出同族已校准包络'),
  },
  {
    name: 'family gate failure labels',
    status: {
      ...base, working_set: noWs,
      last_decision: {
        at: 1, mode: 'calibrate', state: 'calibrating', match: 'family',
        why: '同模型族已有 1 组覆盖本次负载的基线，但本次未通过内存/Commit 门控；先磁盘校准本配置',
        family: {
          baselines: 1, same_family: 2, peak: 14.3 * GIB,
          envelope_summary: '158f · 1.49MP · 像素帧 235M',
          current_summary: '141f · 1.51MP · 像素帧 214M',
        },
        memory: {
          volume: 25.17 * GIB, peak: 14.3 * GIB, reserve: 8.0 * GIB, required: 47.47 * GIB,
          available: 46.9 * GIB, shortfall: 0.57 * GIB,
          rejected: [{ mode: 'both', why: '可用 46.9 GiB < 卷 25.2 + 峰值 14.3 + 保留 8.0' }],
        },
      },
    },
    check: (h, n) => h.includes('同族基线未通过门控 · 磁盘校准（进行中）')
      && h.includes('内存账') && h.includes('差 0.57 GiB')
      && n.includes('同模型族基线存在，但本次未通过内存/Commit 门控'),
  },
  {
    name: 'family ram ok labels',
    status: { ...base, busy: false, last_decision: { ...base.last_decision, state: 'ram_ok' } },
    check: (h, n) => h.includes('同模型族复用 · RAM both（已生效）')
      && n.includes('本次沿用同模型族已校准包络'),
  },
  {
    name: 'stage sibling ram ok labels',
    status: {
      ...base, busy: false,
      last_decision: {
        at: 1, mode: 'both', state: 'ram_ok', match: 'stage',
        why: '沿用同权重族跨一采/二采基线 1 组（保守峰值 9.41 GiB；含二采安全余量 ×1.8）',
        family: {
          baselines: 1, peak: 9.41 * GIB, stage_uplift: true, stage_factor: 1.8,
          envelope_summary: '141f · 0.11MP · 像素帧 16M · audio=generate',
          current_summary: '141f · 0.11MP · 像素帧 16M · audio=generate · 二采×1.5',
        },
        memory: {
          volume: 25.17 * GIB, peak: 9.41 * GIB, reserve: 6.0 * GIB,
          required: 40.58 * GIB, available: 48.3 * GIB, available_after: 23.1 * GIB,
          rejected: [],
        },
      },
    },
    check: (h, n) => h.includes('同权重族阶段复用 · RAM both（已生效）')
      && h.includes('同权重族跨阶段复用（1 组') && h.includes('二采余量 ×1.8')
      && n.includes('本次沿用同权重族跨一采/二采基线估算峰值'),
  },
  {
    name: 'exact not fit labels',
    status: {
      ...base, busy: false, working_set: noWs,
      last_decision: {
        at: 1, mode: 'disk', state: 'not_fit', match: 'exact', why: '没有健康的 RAM 方案',
        family: { same_family: 2, envelope_summary: '158f · 1.49MP', current_summary: '141f · 1.51MP' },
        memory: {
          volume: 25.17 * GIB, peak: 14.3 * GIB, reserve: 8.0 * GIB, required: 47.47 * GIB,
          available: 45.0 * GIB, shortfall: 2.47 * GIB, rejected: [],
        },
      },
    },
    check: (h, n) => h.includes('已有基线，但本次未装载') && h.includes('同配置精确命中')
      && h.includes('> 可用') && n.includes('内存/健康门控'),
  },
];

let pass = 0;
let fail = 0;
global.__STATUS = cases[0].status;
eval(code);
(async () => {
  for (const item of cases) {
    global.__STATUS = item.status;
    els.rwRefreshBtn.click();
    await new Promise((r) => setTimeout(r, 15));
    const h = els.rwRows.innerHTML;
    const n = els.rwNote.textContent;
    const ok = item.check(h, n);
    if (ok) { pass += 1; console.log('PASS', item.name); }
    else { fail += 1; console.log('FAIL', item.name, h.slice(0, 300) + ' | ' + n); }
  }
  console.log(`\n${pass} PASS, ${fail} FAIL`);
  process.exit(fail ? 1 : 0);
})();
