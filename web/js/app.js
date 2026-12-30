import * as api from './api.js';

const $ = (id) => document.getElementById(id);
let C = {};                 // 後端常數
let columnOverrides = {};   // CSV 列覆寫
let boneOptions = [];       // 解析出的骨骼清單

// ---------------------------------------------------------------- 通用 UI
function showDialog(id, title, text) {
  const dlg = $(id);
  if (title) $('dlg-message-title').textContent = title;
  if (text !== undefined) $('dlg-message-text').textContent = text;
  dlg.showModal();
}
function showInfo(title, text) { showDialog('dlg-message', title, text); }
function openDlg(id) { $(id).showModal(); }
function closeDlg(id) { $(id).close(); }

document.querySelectorAll('[data-close]').forEach((btn) => {
  btn.addEventListener('click', () => closeDlg(btn.dataset.close));
});

function appendLog(viewId, level, message) {
  const box = $(viewId);
  const line = document.createElement('div');
  line.className = `log-line log-line--${level}`;
  line.textContent = `[${level.toUpperCase()}] ${message}`;
  box.appendChild(line);
  box.scrollTop = box.scrollHeight;
}
function makeLogger(viewId) {
  return (level, message) => appendLog(viewId, level, message);
}
function clearLog(viewId) { $(viewId).textContent = ''; }

function setBusy(button, busy) {
  button.disabled = busy;
  button.classList.toggle('ba-button--loading', busy);
  const label = button.dataset.label || button.textContent;
  button.dataset.label = label;
  button.textContent = busy ? '处理中…' : label;
}

function fillSelect(sel, entries, preferred) {
  sel.innerHTML = '';
  for (const [value, label] of entries) {
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = label;
    sel.appendChild(opt);
  }
  if (preferred !== undefined) sel.value = String(preferred);
}

// ---------------------------------------------------------------- 導航
const VIEWS = ['home', 'template', 'skin', 'weight', 'texture', 'clothes'];
function showView(name) {
  for (const v of VIEWS) $(`view-${v}`).hidden = v !== name;
  document.querySelectorAll('[data-go]').forEach((el) => {
    if (el.classList.contains('ba-bottom-nav__item')) {
      if (el.dataset.go === name) el.setAttribute('aria-current', 'page');
      else el.removeAttribute('aria-current');
    }
  });
  document.querySelector('.app-body').scrollTop = 0;
}
document.querySelectorAll('[data-go]').forEach((el) => {
  el.addEventListener('click', () => showView(el.dataset.go));
});

// ---------------------------------------------------------------- 檔案瀏覽
document.querySelectorAll('[data-browse]').forEach((btn) => {
  btn.addEventListener('click', async () => {
    const target = $(btn.dataset.target);
    const start = target.value.trim() || '';
    let path = '';
    if (btn.dataset.browse === 'dir') path = await api.browseDir('选择目录', start);
    else if (btn.dataset.browse === 'save') path = await api.browseSave('另存为', btn.dataset.filter || '所有文件 (*)', start);
    else path = await api.browseFile('选择文件', btn.dataset.filter || '所有文件 (*)', start);
    if (path) target.value = path;
  });
});

// ---------------------------------------------------------------- 頂欄設定
async function refreshSb3u() {
  const saved = await api.getSetting('sb3u');
  const found = await api.defaultSb3u();
  const path = saved || found;
  $('cl-sb3u').value = path;
  $('cl-sb3u').placeholder = saved ? '' : (found ? `未保存设置，自动检测到：${found}` : '未设置（点击右侧「设置...」选择 SB3UtilityScript.exe）');
}
$('btn-sb3u').addEventListener('click', async () => {
  $('sb3u-path').value = await api.getSetting('sb3u') || await api.defaultSb3u();
  openDlg('dlg-sb3u');
});
$('cl-sb3u-setting').addEventListener('click', () => $('btn-sb3u').click());
$('sb3u-save').addEventListener('click', async () => {
  const path = $('sb3u-path').value.trim();
  if (!path) { showInfo('路径无效', '请选择 SB3UtilityScript.exe'); return; }
  await api.setSetting('sb3u', path);
  closeDlg('dlg-sb3u');
  await refreshSb3u();
});

$('btn-font').addEventListener('click', async () => {
  const sizes = await api.getSetting('fontSizes');
  const box = $('font-fields');
  box.innerHTML = '';
  for (const [key, info] of Object.entries(C.fontParts)) {
    const label = document.createElement('label');
    label.className = 'ba-field';
    label.innerHTML = `<span>${info.label}</span>`;
    const input = document.createElement('input');
    input.className = 'ba-input';
    input.type = 'number';
    input.min = info.min; input.max = info.max;
    input.value = sizes[key] ?? info.default;
    input.dataset.fontKey = key;
    label.appendChild(input);
    box.appendChild(label);
  }
  openDlg('dlg-font');
});
$('font-reset').addEventListener('click', () => {
  document.querySelectorAll('#font-fields input').forEach((el) => {
    el.value = C.fontParts[el.dataset.fontKey].default;
  });
});
$('font-save').addEventListener('click', async () => {
  const sizes = {};
  document.querySelectorAll('#font-fields input').forEach((el) => {
    sizes[el.dataset.fontKey] = Number(el.value);
  });
  await api.setSetting('fontSizes', JSON.stringify(sizes));
  applyFontSizes(sizes);
  closeDlg('dlg-font');
});
function applyFontSizes(sizes) {
  const root = document.documentElement;
  const map = { base: 12, hero: 22, page_title: 17, card_title: 16, hint: 9, log: 9 };
  const px = (k) => `${sizes[k] ?? map[k]}px`;
  root.style.setProperty('--ba-ui-base', px('base'));
  document.querySelector('.ba-theme').style.fontSize = px('base');
  document.querySelectorAll('.view-title').forEach((el) => el.style.fontSize = px('page_title'));
  document.querySelectorAll('.home-card h2').forEach((el) => el.style.fontSize = px('card_title'));
  document.querySelectorAll('.ba-help').forEach((el) => el.style.fontSize = px('hint'));
  document.querySelectorAll('.log-box,.preview-box').forEach((el) => el.style.fontSize = px('log'));
}

$('btn-columns').addEventListener('click', () => {
  const box = $('column-fields');
  box.innerHTML = '';
  for (const key of C.columnKeys) {
    const label = document.createElement('label');
    label.className = 'ba-field';
    label.innerHTML = `<span>${key} 所在列</span>`;
    const input = document.createElement('input');
    input.className = 'ba-input';
    input.type = 'number'; input.min = 0; input.max = 50;
    input.value = columnOverrides[key] !== undefined ? columnOverrides[key] + 1 : 0;
    input.dataset.colKey = key;
    label.appendChild(input);
    box.appendChild(label);
  }
  openDlg('dlg-columns');
});
$('columns-save').addEventListener('click', () => {
  columnOverrides = {};
  document.querySelectorAll('#column-fields input').forEach((el) => {
    const v = Number(el.value);
    if (v > 0) columnOverrides[el.dataset.colKey] = v - 1;
  });
  closeDlg('dlg-columns');
  appendLog('tpl-log', 'info', `CSV 列设置已更新：${JSON.stringify(columnOverrides)}`);
});

$('btn-help').addEventListener('click', () => openDlg('dlg-help'));

// ---------------------------------------------------------------- 模板填寫
function refreshTemplateParams() {
  const kind = $('tpl-type').value;
  document.querySelector('[data-tpl-param="clothes"]').hidden = !(kind === 'clothes' || kind === 'bone_clothes');
  document.querySelector('[data-tpl-param="heels"]').hidden = kind !== 'heels';
  document.querySelector('[data-tpl-param="plain"]').hidden = (kind === 'clothes' || kind === 'bone_clothes' || kind === 'heels');
}
$('tpl-type').addEventListener('change', refreshTemplateParams);
$('tpl-addr').addEventListener('input', async () => {
  const addr = $('tpl-addr').value.trim();
  if (!addr) { $('tpl-preview').textContent = '选择模板地址后自动显示检测到的文件与 CSV 前几行'; return; }
  const r = await api.previewTemplate(addr);
  $('tpl-preview').textContent = r.ok ? r.preview : (r.error || '无法读取模板目录');
});
$('tpl-regen-id').addEventListener('click', async () => { $('tpl-heelid').value = await api.generateModId(); });
$('tpl-reset').addEventListener('click', () => {
  $('tpl-name').value = ''; $('tpl-addr').value = ''; $('tpl-backup').checked = false;
  $('tpl-type').selectedIndex = 0; refreshTemplateParams();
  $('tpl-preview').textContent = '选择模板地址后自动显示检测到的文件与 CSV 前几行';
  clearLog('tpl-log');
});
$('tpl-sample').addEventListener('click', async () => {
  const parent = await api.browseDir('选择示例模板的输出目录');
  if (!parent) return;
  const kind = $('tpl-type').value;
  const r = await api.createSample(parent, kind);
  if (!r.ok) { showInfo('创建失败', r.error); return; }
  $('tpl-addr').value = r.folder;
  if (!$('tpl-name').value.trim()) $('tpl-name').value = 'Sample' + kind.replace(/(^|_)([a-z])/g, (_, a, b) => b.toUpperCase());
  $('tpl-addr').dispatchEvent(new Event('input'));
  appendLog('tpl-log', 'ok', `已创建示例模板并填入表单：${r.folder}`);
});
$('form-template').addEventListener('submit', async (e) => {
  e.preventDefault();
  const name = $('tpl-name').value.trim(), addr = $('tpl-addr').value.trim();
  if (!name || !addr) { showInfo('输入不完整', '请填写 mod 名称与模板地址。'); return; }
  const kind = $('tpl-type').value;
  const data = {
    template_type: kind, mod_name: name, mod_address: addr,
    backup: $('tpl-backup').checked, csv_column_overrides: columnOverrides,
  };
  if (kind === 'clothes' || kind === 'bone_clothes') data.mod_type = Number($('tpl-clothes').value);
  else if (kind === 'heels') {
    data.heel_id = Number($('tpl-heelid').value) || null;
    data.foot01 = $('tpl-foot01').value.trim();
    data.foot02 = $('tpl-foot02').value.trim();
    data.toes01 = $('tpl-toes01').value.trim();
  }
  const btn = $('tpl-run'); setBusy(btn, true);
  try {
    const r = await api.runTask('template', data, makeLogger('tpl-log'));
    if (!r.ok) showInfo('填写失败', r.error || '未知错误');
  } finally { setBusy(btn, false); }
});
function fillAnglesToTemplate(fields) {
  showView('template');
  $('tpl-type').value = 'heels'; refreshTemplateParams();
  for (const role of ['foot01', 'foot02', 'toes01']) {
    if (fields[role] !== undefined) $(`tpl-${role}`).value = String(fields[role]);
  }
  appendLog('tpl-log', 'ok', `已从权重处理填入高跟鞋角度：foot01=${fields.foot01}，foot02=${fields.foot02}，toes01=${fields.toes01}`);
}

// ---------------------------------------------------------------- 蒙皮預處理
$('form-skin').addEventListener('submit', async (e) => {
  e.preventDefault();
  const data = {
    blender_exe: $('skin-blender').value.trim(), blend_file: $('skin-blend').value.trim(),
    targets: $('skin-targets').value, armature: $('skin-armature').value.trim(),
    body: $('skin-body').value.trim(), output_file: $('skin-output').value.trim(),
    max_influences: Number($('skin-maxinf').value), backup: $('skin-backup').checked,
    timeout_seconds: Number($('skin-timeout').value),
  };
  const btn = $('skin-run'); setBusy(btn, true);
  try {
    const r = await api.runTask('skin', data, makeLogger('skin-log'));
    if (r.ok) {
      const checks = r.report?.checks || {};
      const passed = Object.values(checks).filter(Boolean).length;
      showInfo('处理完成', `已完成姿态清理和权重传递。\n输出：${r.output_file}\n完整性检查：${passed}/${Object.keys(checks).length} 通过`);
    } else showInfo('处理失败', r.error || '未知错误');
  } finally { setBusy(btn, false); }
});

// ---------------------------------------------------------------- 權重處理
function weightData() {
  const bones = {};
  document.querySelectorAll('#w-bone-combos select').forEach((sel) => {
    if (sel.value) bones[sel.dataset.slot] = sel.value;
  });
  return {
    blender_exe: $('w-blender').value.trim(), blend_file: $('w-blend').value.trim(),
    armature: $('w-armature').value.trim(), body: $('w-body').value.trim(),
    normal_models: $('w-normal').value, heel_model: $('w-heel').value.trim(),
    output_file: $('w-output').value.trim(), backup: $('w-backup').checked,
    heel_bones: bones, max_influences: Number($('w-maxinf').value),
    angle_tolerance_deg: Number($('w-tol').value), timeout_seconds: Number($('w-timeout').value),
  };
}
function showWeightReport(report) {
  const resolved = report.resolved_bones || {};
  boneOptions = report.armature_bones || [];
  const box = $('w-bone-combos'); box.innerHTML = '';
  for (const slot of C.boneSlots) {
    const label = document.createElement('label'); label.className = 'ba-field';
    const span = document.createElement('span'); span.textContent = slot;
    const sel = document.createElement('select'); sel.className = 'ba-input'; sel.dataset.slot = slot;
    sel.disabled = !boneOptions.length;
    const auto = document.createElement('option'); auto.value = ''; auto.textContent = '自动匹配'; sel.appendChild(auto);
    for (const name of boneOptions) {
      const opt = document.createElement('option'); opt.value = name; opt.textContent = name; sel.appendChild(opt);
    }
    const actual = resolved[slot]?.actual || '';
    sel.value = boneOptions.includes(actual) ? actual : '';
    label.append(span, sel); box.appendChild(label);
  }
  const fields = report.manifest_fields || {};
  for (const role of ['foot01', 'foot02', 'toes01']) $(`w-a-${role}`).value = fields[role] ?? '';
}
$('w-analyze').addEventListener('click', async () => {
  const data = weightData();
  if (!data.heel_model) { showInfo('提示', '解析脚骨与角度需要先填写高跟鞋模型。'); return; }
  const btn = $('w-run'); setBusy(btn, true);
  try {
    const r = await api.runTask('weightAnalyze', data, makeLogger('w-log'));
    if (r.ok) { showWeightReport(r); appendLog('w-log', 'ok', '解析完成：脚骨与角度已显示，可在上方手工覆盖后执行。'); }
    else showInfo('解析失败', r.error || '未知错误');
  } finally { setBusy(btn, false); }
});
$('form-weight').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = $('w-run'); setBusy(btn, true);
  try {
    const r = await api.runTask('weight', weightData(), makeLogger('w-log'));
    if (r.ok) {
      if (r.manifest_fields) {
        for (const role of ['foot01', 'foot02', 'toes01']) $(`w-a-${role}`).value = r.manifest_fields[role] ?? '';
      }
      const checks = r.report?.checks || {};
      const passed = Object.values(checks).filter(Boolean).length;
      const angles = r.manifest_fields ? `\n角度：foot01=${r.manifest_fields.foot01}° foot02=${r.manifest_fields.foot02}° toes01=${r.manifest_fields.toes01}°` : '';
      showInfo('处理完成', `已完成权重处理。\n输出：${r.output_file}\n完整性检查：${passed}/${Object.keys(checks).length} 通过${angles}`);
    } else showInfo('处理失败', r.error || '未知错误');
  } finally { setBusy(btn, false); }
});
$('w-fill-angles').addEventListener('click', () => {
  const fields = {};
  for (const role of ['foot01', 'foot02', 'toes01']) fields[role] = $(`w-a-${role}`).value.trim();
  if (!Object.values(fields).some(Boolean)) { showInfo('提示', '请先「解析脚骨与角度」或执行一次权重处理。'); return; }
  fillAnglesToTemplate(fields);
});

// ---------------------------------------------------------------- 貼圖替換
$('tex-detect').addEventListener('click', async () => {
  const bundle = $('tex-bundle').value.trim();
  if (!bundle) { showInfo('提示', '请先填写源 .unity3d 文件。'); return; }
  const previous = $('tex-combo').value;
  try {
    const r = await api.runTask('inspectBundle', { bundle }, makeLogger('tex-log'));
    if (!r.ok) { showInfo('检测失败', r.error); return; }
    const sel = $('tex-combo'); sel.innerHTML = '';
    const auto = document.createElement('option'); auto.value = ''; auto.textContent = '（自动：第一个 Texture2D）'; sel.appendChild(auto);
    for (const item of r.textures || []) {
      const opt = document.createElement('option');
      opt.value = `#${item.index + 1}`;
      opt.textContent = `#${item.index + 1} ${item.name}（${item.width}x${item.height} ${item.format}，mip ${item.mipmap_count}）`;
      sel.appendChild(opt);
    }
    if (previous && [...sel.options].some((o) => o.value === previous)) sel.value = previous;
    appendLog('tex-log', 'ok', `检测完成：发现 ${(r.textures || []).length} 个 Texture2D，可在下拉框选择目标。`);
  } catch (err) { showInfo('检测失败', String(err)); }
});
$('form-texture').addEventListener('submit', async (e) => {
  e.preventDefault();
  const data = {
    src_bundle: $('tex-bundle').value.trim(), src_png: $('tex-png').value.trim(),
    output_file: $('tex-output').value.trim(), texture: $('tex-combo').value,
    mipmap_count: Number($('tex-mip').value), backup: $('tex-backup').checked,
  };
  const btn = $('tex-run'); setBusy(btn, true);
  try {
    const r = await api.runTask('texture', data, makeLogger('tex-log'));
    if (r.ok) {
      const tex = r.report?.texture || {}, replaced = tex.replaced || {}, checks = r.report?.checks || {};
      const passed = Object.values(checks).filter(Boolean).length;
      showInfo('处理完成', `贴图替换完成。\n输出：${r.output_file}\n目标贴图：#${tex.index} ${tex.name}\n新贴图：${replaced.width}x${replaced.height} ${replaced.format}，mip ${replaced.mipmap_count}\n回读校验：${passed}/${Object.keys(checks).length} 通过`);
    } else showInfo('处理失败', r.error || '未知错误');
  } finally { setBusy(btn, false); }
});

// ---------------------------------------------------------------- 衣物 Mod 生成
$('cl-source').addEventListener('change', () => {
  const blend = $('cl-source').value === 'blend';
  $('cl-direct').hidden = blend; $('cl-blend').hidden = !blend;
});
$('cl-scan').addEventListener('click', async () => {
  const blend = $('cl-blendfile').value.trim();
  if (!blend) { showInfo('提示', '请先选择 .blend 工程。'); return; }
  const btn = $('cl-scan'); btn.disabled = true;
  try {
    const r = await api.runTask('scanGarments', { blend_file: blend, blender_exe: $('cl-blender').value.trim() }, makeLogger('cl-log'));
    if (!r.ok) { showInfo('扫描失败', r.error); return; }
    const current = $('cl-garment').value.trim();
    const list = $('cl-garment-list'); list.innerHTML = '';
    for (const cand of r.candidates || []) {
      const opt = document.createElement('option');
      opt.value = cand.name;
      opt.label = `${cand.name} [${cand.armature} · ${cand.vertices} 顶点 · ${(cand.materials_used || []).join('、') || '无材质'}]`;
      list.appendChild(opt);
    }
    if (!current && r.candidates?.length) $('cl-garment').value = r.candidates[0].name;
    appendLog('cl-log', 'ok', `扫描到 ${(r.candidates || []).length} 个带骨架的网格对象，可在「衣物名称」选择或手工输入。`);
  } finally { btn.disabled = false; }
});
$('cl-reset').addEventListener('click', () => {
  for (const id of ['cl-name', 'cl-output', 'cl-preview', 'cl-fbx', 'cl-texture', 'cl-blendfile', 'cl-garment']) $(id).value = '';
  $('cl-garment-list').innerHTML = ''; $('cl-source').value = 'direct';
  $('cl-direct').hidden = false; $('cl-blend').hidden = true;
  $('cl-type').value = String(C.defaultModType);
  clearLog('cl-log');
});
$('form-clothes').addEventListener('submit', async (e) => {
  e.preventDefault();
  const sb3u = $('cl-sb3u').value.trim();
  if (!sb3u) { showInfo('输入有误', '尚未设置 SB3U 工具地址：请点击「设置...」选择 SB3UtilityScript.exe'); $('btn-sb3u').click(); return; }
  const blendMode = $('cl-source').value === 'blend';
  const data = {
    mod_name: $('cl-name').value.trim(), output_dir: $('cl-output').value.trim(),
    preview_image: $('cl-preview').value.trim(), sb3u_exe: sb3u,
    mod_type: Number($('cl-type').value),
    fbx_file: blendMode ? '' : $('cl-fbx').value.trim(),
    texture_file: blendMode ? '' : $('cl-texture').value.trim(),
    blend_file: blendMode ? $('cl-blendfile').value.trim() : '',
    garment_name: blendMode ? $('cl-garment').value.trim() : '',
    blender_exe: blendMode ? $('cl-blender').value.trim() : '',
  };
  const btn = $('cl-run'); setBusy(btn, true);
  try {
    const r = await api.runTask('clothes', data, makeLogger('cl-log'));
    if (r.ok) {
      const report = r.report || {};
      const renderers = report.renderers || [report.renderer || {}];
      const meshes = report.meshes || [report.mesh || {}];
      const materials = report.materials || [report.material || {}];
      const textures = report.textures || [report.texture || {}];
      const be = report.blender_extract || {};
      const extractLine = be ? `Blender 提取：${be.object}（${be.material_count ?? textures.length} 个材质：${(be.materials || [be.material || '']).join('、')}）\n` : '';
      const slots = renderers.map((rd, i) => {
        const m = meshes[i] || {}, mt = materials[i] || {}, tx = textures[i] || {};
        return `B/${i + 1}：${m.name}（${m.vertices} 顶点，${m.submeshes} 子网格）｜${mt.name}｜贴图 ${tx.name} ${tx.width}x${tx.height}｜骨骼 ${rd.bones} 根`;
      }).join('\n');
      showInfo('生成完成',
        `衣物 mod 已生成并通过回读校验。\n\nzipmod：${r.zipmod_path}\n${extractLine}` +
        `AssetBundle 内部名：${report.assetbundle_name}\n网格/材质/贴图数量：${report.mesh_count ?? renderers.length} / ${report.material_count ?? materials.length} / ${report.texture_count ?? textures.length}\n` +
        `${slots}\nrendCheckVisible 已指向：${report.cmpclothes?.rendCheckVisible}`);
    } else showInfo('生成失败', r.error || '未知错误');
  } finally { setBusy(btn, false); }
});

// ---------------------------------------------------------------- 啟動
async function boot() {
  await api.initBridge();
  C = await api.constants();
  fillSelect($('tpl-type'), Object.entries(C.templateLabels));
  fillSelect($('tpl-clothes'), Object.entries(C.clothesTypes).map(([k, v]) => [k, `${v}（${k}）`]), C.defaultModType);
  fillSelect($('cl-type'), Object.entries(C.clothesTypes).map(([k, v]) => [k, `${v}（${k}）`]), C.defaultModType);
  $('tpl-heelid').value = await api.generateModId();
  $('skin-blender').value = await api.defaultBlender();
  $('w-blender').value = await api.defaultBlender();
  $('cl-blender').value = await api.defaultBlender();
  $('tex-mip').min = C.minMipmap; $('tex-mip').max = C.maxMipmap; $('tex-mip').value = C.defaultMipmap;
  await refreshSb3u();
  refreshTemplateParams();
  const sizes = await api.getSetting('fontSizes');
  applyFontSizes(sizes);
  showView('home');
}
boot();
