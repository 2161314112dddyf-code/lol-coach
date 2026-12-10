'use strict';
const $ = (id) => document.getElementById(id);
const names = {
  Pantheon: '潘森',
  Caitlyn: '女警',
  KogMaw: '大嘴',
  TahmKench: '塔姆',
  Aatrox: '剑魔',
  Jayce: '杰斯',
  TwistedFate: '卡牌',
  Yone: '永恩',
  MasterYi: '剑圣',
  Katarina: '卡特琳娜',
  Darius: '诺手',
  Amumu: '阿木木',
  Ahri: '阿狸',
  Jhin: '烬',
  Karma: '卡尔玛',
  Nautilus: '泰坦',
  Ezreal: '伊泽瑞尔'
};
const roles = {
  TOP: '上单',
  JUNGLE: '打野',
  MIDDLE: '中单',
  MID: '中单',
  BOTTOM: '下路',
  UTILITY: '辅助',
  SUPPORT: '辅助'
};
const camps = {
  blue: '蓝 buff',
  red: '红 buff',
  gromp: '魔沼蛙',
  wolves: '暗影狼',
  raptors: '锋喙鸟',
  krugs: '石甲虫',
  dragon: '小龙',
  baron: '大龙',
  scuttle: '河蟹'
};
const colors = {
  self: '#e7bb77',
  ally: '#63c7ba',
  enemy: '#e78075',
  minion: '#87b5b0',
  ward: '#96eee1',
  camp: '#d0b077',
  campBase: '#a6aaa9'
};
const filters = {
  self: true,
  ally: true,
  enemy: true,
  minion: true,
  ward: true,
  camp: true,
  campBase: false,
  fog: true
};
let mapTime = null,
  mapOverride = null,
  mapRequest = 0,
  scrubTimer = 0;
const state = {
  session: null,
  frame: null,
  step: 0,
  seq: 0,
  tab: 'before',
  review: null,
  reviewing: 0,
  zoom: false,
  playing: 0,
  waiting: false,
  history: [],
  posting: false,
  speech: null,
  map: null,
  coach: new Map(),
  ratings: new Map(),
  coachEdition: null
};
const gameName = (id) => names[id] || id || '未知';
const actionNames = {
  continue_action: '继续当前行动', change_action: '换一种走法',
  leave_now: '立即离开', help_then_leave: '支援后离开', clear_then_leave: '清完再走'
};
const refList = String.raw`[FC]\d{2,3}(?:\s*[、，,和与及]\s*[FC]\d{2,3})*`;
const evidenceNote = new RegExp('[（(【\\[]\\s*(?:(?:证据|依据|事实)(?:编号)?[：:\\s]*)?' + refList + '\\s*[）)】\\]]', 'g');
const evidenceId = new RegExp('(?<![a-zA-Z0-9_])' + refList + '(?![a-zA-Z0-9_])', 'g');
const onlyIds = new RegExp('^\\s*' + refList + '\\s*$');
const keyContext = /(?:按|按住|按下|点击|敲|快捷键|功能键|键盘|热键)\s*[（(【\[]?\s*$/;
function studentText(value) {
  const raw = String(value || '');
  if (onlyIds.test(raw)) return '';
  return raw.replace(/\b(?:continue_action|change_action|leave_now|help_then_leave|clear_then_leave)\b/g,
      (id) => actionNames[id])
    .replace(/[A-Za-z0-9_]+/g, (id) => Object.hasOwn(names, id) ? names[id] : id)
    .replace(evidenceNote, (id, at, full) => keyContext.test(full.slice(0, at)) ? id : '')
    .replace(evidenceId, (id, at, full) => {
      const before = full.slice(0, at), after = full.slice(at + id.length);
      if (keyContext.test(before) || /^\s*(?:键|快捷键)/.test(after)) return id;
      if (/(?:记录|变化|证据|起点|采样)\s*$/.test(before)) return '';
      if (id.slice(1).match(/[FC]/)) return '这些记录';
      return id[0] === 'C' ? '这项变化' : '这条记录';
    }).trim();
}
function displayObservation(text) {
  const match = /^本队在你附近新采到 ([A-Za-z][A-Za-z0-9]*) 的可见位置(。?)$/.exec(text);
  return match && Object.hasOwn(names, match[1])
    ? '己方视野刚看到你附近的' + names[match[1]] + match[2]
    : studentText(text);
}
const sideName = (team) => (Number(team) === 100 ? '蓝方' : Number(team) === 200 ? '红方' : '本人');
const clock = (at) =>
  Number.isFinite(at)
    ? String(Math.floor(at / 60)).padStart(2, '0') + ':' + String(Math.floor(at) % 60).padStart(2, '0')
    : '--:--';
const face = (id) => '/assets/champions/' + encodeURIComponent(id) + '.png';
const apiStep = (n, suffix = '') => '/api/steps/' + n + suffix;
function el(tag, text, cls) {
  const item = document.createElement(tag);
  if (text !== undefined && text !== null) item.textContent = text;
  if (cls) item.className = cls;
  return item;
}
function iconButton(id, symbol) {
  $(id)
    .querySelector('use')
    .setAttribute('href', '#i-' + symbol);
}
function notify(message) {
  $('notice').textContent = message;
  $('notice').hidden = !message;
}
async function api(path, options, timeout = 20000) {
  const abort = new AbortController(),
    timer = setTimeout(() => abort.abort(), timeout);
  let response;
  try {
    response = await fetch(path, { ...options, signal: abort.signal });
  } catch (error) {
    throw new Error(
      error.name === 'AbortError' ? '课堂服务响应超时，请稍后重试。' : '连不上本机课堂服务，请确认课堂窗口没有关闭后刷新页面。'
    );
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || error.message || '请求失败（' + response.status + '）');
  }
  return response.json();
}
function jsonRequest(method, body) {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}
function dialog(title, content) {
  $('dialog-title').textContent = title;
  $('dialog-content').replaceChildren(content);
  if (!$('dialog').open) $('dialog').showModal();
}
function overview() {
  if (!state.session) return;
  const s = state.session,
    content = el('div');
  content.append(
    el('p', '召唤师峡谷  ·  ' + (s.build || '版本未知') + '  ·  对局 ' + (s.match_id || '未知'), 'empty')
  );
  const roster = el('div', null, 'roster');
  for (const team of [100, 200]) {
    const col = el('div');
    col.append(el('h3', sideName(team)));
    for (const who of (s.roster || []).filter((w) => Number(w.team) === team)) {
      const row = el('p'),
        img = el('img');
      img.alt = '';
      img.src = face(who.champion);
      img.onerror = () => (img.hidden = true);
      row.append(
        img,
        document.createTextNode(gameName(who.champion) + ' · ' + (roles[who.role] || who.role || ''))
      );
      col.append(row);
    }
    roster.append(col);
  }
  content.append(roster);
  dialog('对局概览', content);
  if (s.coach_edition) diagnosis(content);
}
async function diagnosis(content) {
  try {
    state.coachEdition ??= await api('/api/coach-edition');
  } catch (error) {
    content.append(el('p', '整局诊断读取失败。' + error.message, 'empty'));
    return;
  }
  const d = state.coachEdition.diagnosis;
  if (!d || !content.isConnected) return;
  const box = el('section', null, 'coach-diagnosis');
  box.append(el('h3', '整局诊断'));
  const list = el('ol');
  for (const p of d.problems) {
    const item = el('li');
    item.append(el('strong', p.title));
    const where = el('p', null, 'coach-stops');
    for (const step of p.stops) {
      const row = state.session.stops.find((r) => r.step === step);
      if (!row) continue;
      const link = el('button', row.clock || clock(row.at), 'coach-stop');
      link.type = 'button';
      link.title = '打开第 ' + step + ' 停的教练版';
      link.onclick = () => {
        $('dialog').close();
        select(step).then(() => showCoach());
      };
      where.append(link);
    }
    item.append(where, el('p', p.evidence), callout('为什么要紧', p.why_it_matters), callout('下局怎么练', p.drill));
    list.append(item);
  }
  box.append(list);
  if (d.strengths?.length) box.append(callout('做得好的地方', d.strengths.map((x) => x.point).join(' ')));
  if (d.next_game_focus) box.append(callout('下一局只记一句', d.next_game_focus));
  content.append(box);
}
function shortcuts() {
  const box = el('div');
  for (const [action, key] of [
    ['上一个暂停点', '←'],
    ['下一个暂停点', '→'],
    ['开始或停止逐回合浏览', '空格'],
    ['在本回合提问', '/'],
    ['关闭浮层', 'Esc']
  ]) {
    const row = el('div', null, 'keys-row');
    row.append(el('span', action), el('kbd', key));
    box.append(row);
  }
  dialog('键盘快捷键', box);
}
function matchHeader() {
  const s = state.session;
  const listen = $('listen-course');
  if (s.narration_url && window.top === window) {
    listen.hidden = false;
    listen.onclick = () => window.location.assign(s.narration_url);
  }
  $('match-title').textContent = gameName(s.champion) + ' · 对局复盘';
  $('role').textContent = roles[s.role] || '';
  $('perspective').textContent = sideName(s.team) + '个人视角';
  $('duration').textContent = '覆盖至 ' + clock(s.duration);
  $('duration').hidden = !s.stops.length;
  const coverage = s.coverage;
  $('stop-count').textContent = coverage && coverage.available !== coverage.total
    ? '可看 ' + coverage.available + ' / ' + coverage.total + ' 个停点'
    : s.stops.length + ' 个暂停点';
  $('side-map').textContent = sideName(s.team) + '视野';
  $('end-clock').textContent = clock(s.duration);
  const img = $('hero-img');
  img.onload = () => {
    img.hidden = false;
    $('hero-fallback').hidden = true;
  };
  img.onerror = () => {
    img.hidden = true;
    $('hero-fallback').hidden = false;
  };
  img.src = face(s.champion);
  const splash = $('splash');
  splash.onload = () => ($('match-art').hidden = false);
  splash.onerror = () => ($('match-art').hidden = true);
  splash.src = '/assets/splashes/' + encodeURIComponent(s.champion) + '.jpg';
  const rail = $('stops'),
    ticks = $('ticks');
  rail.replaceChildren();
  ticks.replaceChildren();
  for (const stop of s.stops) {
    const btn = el('button', null, 'stop');
    btn.dataset.step = stop.step;
    btn.append(el('i', null, 'pin'));
    const txt = el('span');
    txt.style.minWidth = '0';
    const title = displayObservation(stop.title || '个人回合');
    txt.append(el('time', stop.clock || clock(stop.at)), el('span', title, 'title'));
    btn.title = title;
    btn.append(txt);
    btn.onclick = () => select(stop.step);
    rail.append(btn);
    const tick = el('i');
    tick.style.left = (100 * stop.at) / (s.duration || 1) + '%';
    ticks.append(tick);
  }
  $('scrub').max = String(Math.max(1, s.duration));
}
function navigate(offset, auto = false) {
  const stops = state.session?.stops || [],
    index = stops.findIndex((s) => s.step === state.step);
  if (stops[index + offset]) return select(stops[index + offset].step, auto);
  stopPlay();
}
function stopPlay() {
  clearInterval(state.playing);
  state.playing = 0;
  iconButton('play', 'play');
  $('play').setAttribute('aria-label', state.session?.map_clock ? '逐秒播放小地图' : '自动浏览暂停点');
}
function togglePlay() {
  if (state.playing) {
    stopPlay();
    return;
  }
  if (!state.session?.stops.length) return;
  if (state.session.map_clock) {
    if (!state.frame) return;
    const end = state.session.duration;
    const start = mapTime >= end ? 0 : (mapTime ?? state.frame.at);
    const started = performance.now();
    const advance = async () => {
      const elapsed = (performance.now() - started) / 1000;
      const next = start + elapsed >= end ? end : Math.floor(start + elapsed);
      const timer = state.playing;
      await seekMap(next);
      if (state.playing !== timer || !timer) return;
      if (next >= end) {
        stopPlay();
        return;
      }
      const due = started + (Math.min(end, next + 1) - start) * 1000;
      state.playing = setTimeout(advance, Math.max(16, due - performance.now()));
    };
    state.playing = setTimeout(advance, mapTime >= end ? 0 : 1000);
    iconButton('play', 'pause');
    $('play').setAttribute('aria-label', '暂停小地图');
    return;
  }
  if (state.step === state.session.stops.at(-1).step) select(state.session.stops[0].step, true);
  state.playing = setInterval(() => navigate(1, true), 6500);
  iconButton('play', 'pause');
  $('play').setAttribute('aria-label', '暂停逐回合浏览');
}
async function select(step, auto = false) {
  if (!auto) stopPlay();
  clearTimeout(scrubTimer);
  ++mapRequest;
  if (state.step === step && state.frame && mapTime === state.frame.at) return;
  mapOverride = null;
  mapTime = null;
  const serial = ++state.seq;
  cancelVoice();
  state.step = step;
  state.frame = null;
  state.review = null;
  const keepCoach = state.tab === 'coach';
  state.tab = 'before';
  state.waiting = false;
  state.history = [];
  state.zoom = false;
  state.reviewing = 0;
  $('question').value = '';
  $('question').disabled = true;
  $('send').disabled = true;
  $('chat-log').replaceChildren();
  $('suggestions').replaceChildren();
  $('send-state').textContent = '';
  $('choices').replaceChildren();
  $('teaching').replaceChildren(el('p', '读取当前回合…', 'empty'));
  $('markers').replaceChildren();
  $('vision-mask').hidden = true;
  $('lane-counts').textContent = '';
  $('camp-counts').textContent = '';
  $('fog-key').textContent = '';
  $('map-info').hidden = true;
  $('map-world').style.transform = 'none';
  notify('');
  const stops = state.session.stops,
    ix = stops.findIndex((row) => row.step === step),
    chosen = stops[ix];
  for (const btn of $('stops').children) {
    const active = Number(btn.dataset.step) === step;
    btn.classList.toggle('active', active);
    if (active) {
      btn.setAttribute('aria-current', 'step');
      const rail = $('stops');
      if (rail.scrollWidth > rail.clientWidth + 2)
        rail.scrollLeft = btn.offsetLeft - rail.offsetLeft - 35;
      else if (
        btn.offsetTop < rail.offsetTop + rail.scrollTop ||
        btn.offsetTop + btn.offsetHeight > rail.offsetTop + rail.scrollTop + rail.clientHeight
      )
        rail.scrollTop = btn.offsetTop - rail.offsetTop - rail.clientHeight / 3;
    } else btn.removeAttribute('aria-current');
  }
  $('rail-count').textContent = ix + 1 + ' / ' + stops.length;
  $('lesson-heading').textContent = displayObservation(chosen.title || '当前回合');
  for (const key of ['play-clock', 'map-clock', 'choice-time', 'turn-clock', 'lesson-clock'])
    $(key).textContent = chosen.clock || clock(chosen.at);
  $('scrub').value = String(chosen.at);
  $('scrub').setAttribute('aria-valuetext', chosen.clock || clock(chosen.at));
  $('progress').style.width = (100 * chosen.at) / (state.session.duration || 1) + '%';
  $('prev').disabled = ix === 0;
  $('next').disabled = ix === stops.length - 1;
  const location = new URL(window.location.href);
  location.searchParams.set('step', step);
  location.searchParams.delete('t');
  window.history.replaceState(null, '', location);
  try {
    const frame = await api(apiStep(step));
    if (serial !== state.seq) return;
    state.frame = frame;
    mapTime = frame.at;
    renderMap();
    teaching();
    choices();
    if (keepCoach) showCoach(true);
    await loadHistory(serial);
  } catch (error) {
    if (serial === state.seq) notify('无法读取这个回合。' + error.message);
  }
}
async function seekMap(at) {
  const request = ++mapRequest;
  try {
    const result = await api('/api/map-at?t=' + encodeURIComponent(at));
    if (request !== mapRequest) return;
    mapOverride = result.map;
    mapTime = result.at;
    const location = new URL(window.location.href);
    location.searchParams.set('t', String(mapTime));
    window.history.replaceState(null, '', location);
    $('play-clock').textContent = $('map-clock').textContent = clock(mapTime);
    $('scrub').value = mapTime;
    $('scrub').setAttribute('aria-valuetext', clock(mapTime));
    $('progress').style.width = (100 * mapTime) / (state.session.duration || 1) + '%';
    renderMap();
  } catch (error) {
    if (request === mapRequest) {
      stopPlay();
      notify('此刻地图读取失败。' + error.message);
    }
  }
}
function minionPacks(minions, pixels, heroes) {
  const packs = [];
  for (const unit of minions) {
    const [x, y] = pixels(unit);
    let pack = packs.find((p) => p.lane === unit.lane && Math.hypot(p.cx - x, p.cy - y) < 15);
    if (!pack) {
      pack = { type: 'minion', lane: unit.lane, cx: x, cy: y, x: unit.x, z: unit.z, members: [] };
      packs.push(pack);
    }
    const n = pack.members.length + 1;
    pack.x += (unit.x - pack.x) / n;
    pack.z += (unit.z - pack.z) / n;
    pack.cx += (x - pack.cx) / n;
    pack.cy += (y - pack.cy) / n;
    pack.members.push(unit);
  }
  for (const pack of packs)
    pack.nearHero = heroes.some((h) => {
      const [x, y] = pixels(h);
      return Math.hypot(pack.cx - x, pack.cy - y) < 23;
    });
  return packs;
}
function drawVision(map, px, py) {
  const canvas = $('vision-mask'),
    vision = map.vision;
  canvas.hidden = !filters.fog || !vision;
  if (canvas.hidden) {
    $('fog-key').textContent = '';
    return;
  }
  const n = vision.resolution;
  const size = 512;
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = 'rgba(4,9,16,0.65)';
  ctx.fillRect(0, 0, size, size);
  for (const [row, left, right] of vision.estimated_runs || []) {
    ctx.clearRect((left * size) / n, (row * size) / n, ((right - left) * size) / n, size / n);
  }
  for (const point of vision.probes || []) {
    if (typeof point.visible !== 'boolean') continue;
    const x = (px(point) * size) / 100,
      y = (py(point) * size) / 100;
    ctx.fillStyle = point.visible ? '#a4ead0' : '#111725';
    ctx.fillRect(x - 2, y - 2, 4, 4);
  }
  $('fog-key').textContent = vision.estimated_runs?.length
    ? '亮区为本方视野估算，暗区缺少覆盖证据。'
    : '此刻缺少可绘制的区域视野，暗区表示未知。';
}
const laneNames = { top: '上', mid: '中', bot: '下' };

function markerTitle(row) {
  if (row.type === 'camp' || row.type === 'campBase') {
    const states = {
      alive: '已观测在场',
      engaged: '已观测交战',
      cleared: '已清空',
      unknown: '当前状态未知'
    };
    const side = row.locator?.startsWith('Order')
      ? '蓝方野区'
      : row.locator?.startsWith('Chaos')
        ? '红方野区'
        : '';
    const parts = [
      [side, camps[row.kind] || row.kind].filter(Boolean).join(' '),
      states[row.status] || states.unknown
    ];
    const last = row.last_observation;
    if (last) {
      const detail = last.state === row.status ? '' : ' ' + (states[last.state] || '');
      parts.push('最近记录 ' + clock(last.at) + detail);
    }
    if (row.status === 'cleared' && Number.isFinite(row.respawn_at))
      parts.push(clock(row.respawn_at) + ' 后需再次确认');
    return parts.join(' · ');
  }
  if (row.type === 'ward') {
    const family = row.family === 'control_ward' ? '控制守卫' : '侦查守卫';
    return '本方' + family + ' · ' + clock(row.placed_at) + ' 放置';
  }
  if (row.type === 'minion') {
    const estimated = row.members.filter((p) => p.status === 'estimated').length;
    return (
      laneNames[row.lane] + '路己方兵 ' + row.members.length + ' 只，' + estimated + ' 只按移动路径估算'
    );
  }
  const relation = { self: '本人', ally: '队友', enemy: '本方可见对手' };
  return [gameName(row.champion), relation[row.type], clock(row.at)].join(' · ');
}

function renderMap() {
  const f = state.frame;
  if (!f) return;
  const map = mapOverride || f.map || {},
    wrapper = $('markers');
  wrapper.replaceChildren();
  $('map-info').hidden = true;
  const world = $('map-world'),
    self = (map.units || []).find((unit) => unit.relation === 'self');
  const [xMin, zMin, xMax, zMax] = map.extent || state.map?.extent || [0, 0, 14850, 14850];
  const px = (p) => (100 * (p.x - xMin)) / (xMax - xMin),
    py = (p) => (100 * (zMax - p.z)) / (zMax - zMin);
  drawVision(map, px, py);
  const heroes = map.units || [],
    scale = (world.clientWidth * (state.zoom ? 1.85 : 1)) / 100;
  const rows = (map.resources || [])
    .map((row) => ({
      ...row,
      type: row.status === 'engaged' || row.status === 'alive' ? 'camp' : 'campBase'
    }))
    .concat(
      (map.vision?.wards || []).map((row) => ({ ...row, type: 'ward' })),
      minionPacks(map.minions || [], (p) => [px(p) * scale, py(p) * scale], heroes),
      heroes.map((row) => ({ ...row, type: row.relation }))
    );
  const counts = map.wave_counts || {};
  const tally = Object.values(counts).reduce((sum, c) => sum + c.estimated, 0);
  const missing = Object.values(counts).reduce((sum, c) => sum + c.unlocated + c.last_seen, 0);
  const resources = map.resources || [];
  const present = resources.filter((p) => p.status === 'alive' || p.status === 'engaged').length;
  const cleared = resources.filter((p) => p.status === 'cleared').length;
  $('camp-counts').textContent = resources.length
    ? '营地 · 已知在场 ' +
      present +
      ' / 已清空 ' +
      cleared +
      ' / 未知 ' +
      (resources.length - present - cleared)
    : '此刻缺少营地记录';
  $('lane-counts').textContent = Object.keys(counts).length
    ? '己方兵 · ' +
      Object.entries(laneNames)
        .map(([key, label]) => label + ' ' + (counts[key]?.registered ?? '未知'))
        .join(' / ') +
      '　已定位 ' +
      (map.minions || []).length +
      '，其中路径估算 ' +
      tally +
      (missing ? '，另有 ' + missing + ' 只位置未定' : '')
    : '本时刻缺少己方兵记录';
  $('map-mode').textContent = state.session.map_clock ? '回放地图' : '回合快照';
  $('return-clock').hidden = mapTime === f.at || !state.session.map_clock;
  for (const row of rows) {
    if (!filters[row.type] || !Number.isFinite(row.x) || !Number.isFinite(row.z)) continue;
    const champion = ['self', 'ally', 'enemy'].includes(row.type);
    const title = markerTitle(row);
    const m = el('button', null, 'marker');
    m.setAttribute('aria-label', title);
    if (row.type === 'minion') {
      m.textContent = row.members.length;
      m.classList.add('pack');
      m.dataset.count = row.members.length;
      m.classList.toggle(
        'estimated',
        row.members.some((p) => p.status === 'estimated')
      );
      m.classList.toggle('near-hero', row.nearHero);
    }
    m.dataset.kind = row.type;
    if (row.type === 'campBase') m.dataset.state = row.status;
    m.style.setProperty('--tone', colors[row.type]);
    m.style.left = px(row) + '%';
    m.style.top = py(row) + '%';
    m.title = title;
    if (champion) {
      m.setAttribute('aria-label', title);
      const img = el('img');
      img.alt = '';
      img.src = face(row.champion);
      img.onerror = () => {
        img.remove();
        m.textContent = gameName(row.champion).slice(0, 1);
      };
      m.append(img);
      if (row.type === 'self') {
        const badge = el('span', gameName(row.champion), 'self-tag');
        if (px(row) > 70) badge.classList.add('to-left');
        m.append(badge);
      }
    }
    m.onclick = () => {
      $('map-info').textContent = title;
      $('map-info').hidden = false;
    };
    wrapper.append(m);
  }
  $('focus').disabled = !self;
  $('focus').setAttribute('aria-pressed', String(Boolean(self && state.zoom)));
  world.classList.toggle('zoom', Boolean(self && state.zoom));
  if (self && state.zoom) {
    world.style.transformOrigin = px(self) + '% ' + py(self) + '%';
    world.style.transform = 'scale(1.85)';
  } else world.style.transform = 'none';
}
function layers() {
  const box = $('layers');
  box.replaceChildren();
  for (const [id, name] of Object.entries({
    self: '本人',
    ally: '队友',
    enemy: '当前可见对手',
    minion: '己方兵线',
    ward: '己方眼位',
    camp: '已知在场野怪',
    campBase: '营地参考位置及最后记录',
    fog: '本方视野估算'
  })) {
    const label = el('label'),
      input = el('input');
    input.type = 'checkbox';
    input.checked = filters[id];
    input.onchange = () => {
      filters[id] = input.checked;
      renderMap();
    };
    label.append(input, document.createTextNode(name));
    box.append(label);
  }
}
function choices() {
  const content = $('choices');
  content.replaceChildren();
  const opts = state.frame?.lesson?.options || [];
  if (!opts.length) {
    content.append(el('p', '这个停点只记录一手行动。可以直接向教练提问。', 'empty'));
    return;
  }
  for (const [i, o] of opts.slice(0, 2).entries()) {
    const button = el('button', null, 'choice');
    button.append(el('strong', i === 0 ? '走法一' : '走法二'), el('span', studentText(o.action)));
    button.title = '把这条走法带入对话';
    button.onclick = () => draft('我想这样走：' + studentText(o.action) + ' 你怎么看？');
    content.append(button);
  }
}
function teaching() {
  const content = $('teaching');
  content.replaceChildren();
  const after = state.tab === 'after';
  $('before').setAttribute('aria-pressed', String(state.tab === 'before'));
  $('after').setAttribute('aria-pressed', String(after));
  $('coach').setAttribute('aria-pressed', String(state.tab === 'coach'));
  const stop = state.session?.stops.find((row) => row.step === state.step),
    coached = state.tab === 'coach' && state.coach.get(state.step);
  if (stop) $('lesson-heading').textContent = coached ? coached.title : displayObservation(stop.title || '当前回合');
  if (state.tab === 'coach') {
    coachView(content);
  } else if (after) {
    const r = state.review;
    if (!r) {
      content.append(el('p', '读取事后记录…', 'empty'));
      return;
    }
    if (!r.available) {
      content.append(el('p', r.empty_reason || '这个停点没有已核验的后续实况。', 'empty'));
      return;
    }
    if (r.observed) content.append(el('h3', '回放里发生了什么'), el('p', studentText(r.observed)));
    if (r.tradeoff) content.append(el('p', studentText(r.tradeoff)));
    if (r.lesson) content.append(callout('下次可以留意', r.lesson));
    const gaps = (r.unknowns || []).join(' ');
    if (gaps) content.append(callout('仍无法确认', gaps));
    originalNotes(content, [r.observed, r.tradeoff, r.lesson, gaps]);
  } else if (state.frame) {
    const l = state.frame.lesson || {};
    if (l.first_step) content.append(el('h3', displayObservation(l.first_step)));
    if (l.why && l.why !== l.first_step) content.append(el('p', displayObservation(l.why)));
    const conditions = Array.isArray(l.switch_if) ? l.switch_if.join(' ') : l.switch_if;
    if (conditions) content.append(callout('何时换手', conditions));
    originalNotes(content, [l.first_step, l.why, conditions, ...(l.options || []).map(o => o.action)]);
    if (!content.children.length) content.append(el('p', '这个时刻的讲解没有可显示的内容。', 'empty'));
  }
  if (content.querySelector(':scope > :not(.empty)')) ratingBar(content);
  content.scrollTop = 0;
}
const RATING_CHOICES = ['讲得对', '太保守', '判断错', '没用'];
function redrawKeepingScroll() {
  const top = $('teaching').scrollTop;
  teaching();
  $('teaching').scrollTop = top;
}
function ratingBar(content) {
  const step = state.step,
    part = state.tab,
    rated = state.ratings.get(step);
  const box = el('form', null, 'rating');
  box.append(el('span', '这段讲得：', 'rating-label'));
  const current = rated?.[part];
  const note = el('input');
  note.type = 'text';
  note.maxLength = 500;
  note.placeholder = '可选：一句话说哪里不对';
  note.value = current?.note || '';
  const status = el('span', current ? '已记下：' + current.rating : '', 'rating-status');
  for (const choice of RATING_CHOICES) {
    const b = el('button', choice);
    b.type = 'button';
    b.setAttribute('aria-pressed', String(current?.rating === choice));
    b.onclick = () => saveRating(step, part, choice, note.value);
    box.append(b);
  }
  box.onsubmit = (event) => {
    event.preventDefault();
    const chosen = state.ratings.get(step)?.[part]?.rating;
    if (chosen) saveRating(step, part, chosen, note.value);
    else status.textContent = '先选一个评价';
  };
  box.append(note, status);
  content.append(box);
  if (rated === undefined) loadRatings(step);
}
async function loadRatings(step) {
  state.ratings.set(step, null);
  try {
    const body = await api(apiStep(step, '/rating'));
    state.ratings.set(step, body.ratings);
    if (step === state.step && Object.keys(body.ratings).length) redrawKeepingScroll();
  } catch {
    state.ratings.delete(step);
  }
}
async function saveRating(step, part, rating, note) {
  try {
    const body = await api(apiStep(step, '/rating'), jsonRequest('POST', { part, rating, note: note.trim() }));
    state.ratings.set(step, body.ratings);
    if (step === state.step && state.tab === part) redrawKeepingScroll();
  } catch (e) {
    notify('评价没有保存：' + e.message);
  }
}
function originalNotes(content, entries) {
  const annotated = [...new Set(entries.filter(t => t && studentText(t) !== t.trim()))];
  if (!annotated.length) return;
  const detail = el('details', null, 'original-notes');
  detail.append(el('summary', '核对原始依据'));
  for (const source of annotated) detail.append(el('p', source));
  content.append(detail);
}
function callout(label, body) {
  const c = el('div', null, 'switch');
  c.append(el('strong', label), document.createTextNode(studentText(body)));
  return c;
}
function coachView(content) {
  const c = state.coach.get(state.step);
  if (c === undefined) {
    content.append(el('p', '读取教练版…', 'empty'));
    return;
  }
  if (c === null) {
    content.append(el('p', '这一停没有通过校验的教练版讲稿。', 'empty'));
    return;
  }
  content.append(el('h3', c.call), el('p', c.situation));
  const why = el('ul', null, 'coach-list');
  for (const line of c.why) why.append(el('li', line));
  content.append(el('h4', '为什么'), why);
  if (c.matchup_note) content.append(callout('对位提示', c.matchup_note));
  const branches = el('ul', null, 'coach-list');
  for (const x of c.if_then) branches.append(el('li', '看到' + x.see.replace(/^看到/, '') + ' → ' + x.do));
  content.append(el('h4', '怎么变'), branches, callout('下一眼先看', c.next_look));
  if (c.plan_ahead?.length) {
    const plan = el('ol', null, 'coach-list');
    for (const line of c.plan_ahead) plan.append(el('li', line));
    content.append(el('h4', '接下来怎么打'), plan);
  }
  if (c.common_mistake) content.append(callout('常见错误', c.common_mistake));
  if (c.attack_window) {
    const w = c.attack_window;
    content.append(el('h4', '进攻窗口：' + w.verdict));
    const items = el('ul', null, 'coach-list');
    for (const [label, text] of [['什么时候', w.when], ['怎么打', w.how], ['风险', w.risk]])
      items.append(el('li', label + '：' + text));
    content.append(items);
  }
  if (c.review) {
    content.append(el('h4', '你实际怎么做的'), el('p', c.review.what_you_did));
    content.append(callout('点评：' + c.review.verdict_label, c.review.verdict), callout('下次记住', c.review.takeaway));
  }
  if (c.limits) content.append(el('p', '证据边界：' + c.limits.replace(/^(?:证据边界[：:]\s*)+/, ''), 'coach-limits'));
}
async function showCoach(keepPlaying = false) {
  if (!state.frame || !state.session?.coach_edition) return;
  if (keepPlaying !== true) stopPlay();
  cancelVoice();
  state.tab = 'coach';
  teaching();
  if (state.coach.has(state.step)) return;
  const serial = state.seq,
    step = state.step;
  try {
    const chapter = await api(apiStep(step, '/coach'));
    state.coach.set(step, chapter);
  } catch {
    state.coach.set(step, null);
  }
  if (serial === state.seq && state.tab === 'coach') teaching();
}
async function showReview() {
  if (!state.frame) return;
  stopPlay();
  cancelVoice();
  state.tab = 'after';
  teaching();
  if (state.review || state.reviewing === state.seq) return;
  const serial = state.seq;
  state.reviewing = serial;
  try {
    const r = await api(apiStep(state.step, '/review'));
    if (serial === state.seq) {
      state.review = r;
      if (state.tab === 'after') teaching();
    }
  } catch (e) {
    if (serial === state.seq) {
      $('teaching').textContent = '读取失败。' + e.message;
    }
  } finally {
    if (state.reviewing === serial) state.reviewing = 0;
  }
}

function draft(value) {
  if (!state.frame || state.waiting) return;
  $('question').value = value;
  $('question').focus();
  $('question').dispatchEvent(new Event('input'));
}
function chatView(turns) {
  const log = $('chat-log'),
    sig = JSON.stringify(turns);
  const changed = log.dataset.sig !== sig;
  log.dataset.sig = sig;
  state.history = turns;
  const pending = turns.find((t) => t.teacher === null);
  state.waiting = Boolean(pending);
  if (changed || !log.childNodes.length) {
    log.replaceChildren();
    if (!turns.length) {
      const hint = el('p', '你会怎么走？可以先说你的判断，也可以问教练为什么。', 'empty chat-empty');
      log.append(hint);
    }
    for (const turn of turns) {
      const player = el('div', null, 'bubble student');
      player.append(el('small', '你'), el('p', turn.student));
      log.append(player);
      if (turn.teacher !== null) {
        const teacher = el('div', null, 'bubble teacher');
        teacher.append(el('small', '教练'), el('p', studentText(turn.teacher)));
        originalNotes(teacher, [turn.teacher]);
        log.append(teacher);
      }
    }
    log.scrollTop = log.scrollHeight;
  }
  $('question').disabled = Boolean(pending) || state.posting;
  $('send').disabled = Boolean(pending) || state.posting || !$('question').value.trim();
  $('suggestions').replaceChildren();
  $('send-state').replaceChildren();
  if (pending) {
    const messages = {
      running: '教练正在查看这一刻的证据。',
      waiting: '问题已保存，可以继续请求教练回答。',
      service_error: '模型服务暂时未能作答，问题已保存。',
      invalid_reply: '答复没有通过本题证据校验，可以重新请求。'
    };
    $('send-state').append(document.createTextNode(pending.api_detail || messages[pending.api_status] || '已保存，等待主模型回答。'));
    if (pending.api_status && pending.api_status !== 'running') {
      const retry = el('button', '重新请求');
      retry.type = 'button';
      retry.onclick = () => postQuestion(null, pending.request_id);
      $('suggestions').append(retry);
    }
    const cancel = el('button', '撤回', 'withdraw');
    cancel.type = 'button';
    cancel.onclick = () => postQuestion(pending.request_id);
    $('suggestions').append(cancel);
    const copy = el('button', '复制给 Codex');
    copy.type = 'button';
    copy.onclick = async () => {
      const at = state.frame.clock,
        question = pending.student;
      try {
        await navigator.clipboard.writeText(
          '请回答当前课堂 ' +
            state.session.match_id +
            '（' +
            gameName(state.session.champion) +
            '）' +
            at +
            ' 的待答提问：' +
            question
        );
        notify('已复制，可粘贴到本项目的 Codex 聊天。');
      } catch {
        notify('可以直接在本项目聊天里说“回答 ' + at + ' 的课堂提问”。');
      }
    };
    $('suggestions').append(copy);
  } else {
    for (const text of turns.length
      ? ['条件变了怎么办？', '下一眼该看哪里？']
      : ['为什么选这一步？', '另一种走法呢？']) {
      const button = el('button', text);
      button.type = 'button';
      button.onclick = () => draft(text);
      $('suggestions').append(button);
    }
  }
}
async function loadHistory(serial = state.seq) {
  const step = state.step;
  try {
    const data = await api(apiStep(step, '/dialogue'));
    if (serial === state.seq && !state.posting) chatView(data.turns);
  } catch (e) {
    if (serial === state.seq) $('send-state').textContent = '对话读取失败。' + e.message;
  }
}
async function postQuestion(cancelId = null, retryId = null) {
  const serial = state.seq,
    step = state.step,
    q = $('question').value;
  if (!state.frame || state.posting || (!cancelId && !retryId && (!q.trim() || state.waiting))) return;
  const url = apiStep(step, retryId ? '/dialogue/retry' : '/dialogue');
  state.posting = true;
  $('send').disabled = true;
  try {
    const payload = cancelId || retryId ? { request_id: cancelId || retryId } : { question: q };
    const result = await api(url, jsonRequest(cancelId ? 'DELETE' : 'POST', payload));
    if (serial === state.seq) {
      if (!cancelId) $('question').value = '';
      state.posting = false;
      chatView(result.turns);
    }
  } catch (e) {
    if (serial === state.seq) notify('对话更新失败。' + e.message);
  } finally {
    state.posting = false;
    await loadHistory();
  }
}
let audio = null,
  voiceVersion = 0;
function cancelVoice() {
  ++voiceVersion;
  if (state.speech && window.speechSynthesis) window.speechSynthesis.cancel();
  state.speech = null;
  if (audio) {
    audio.pause();
    audio = null;
  }
  $('speak').querySelector('span').textContent = '朗读讲解';
}
async function speak() {
  if (!state.frame) return;
  stopPlay();
  if (state.speech || audio) {
    cancelVoice();
    return;
  }
  const content = [...$('teaching').children].filter(child => child.tagName !== 'DETAILS')
      .map(child => child.innerText).join('\n').trim(),
    serial = state.seq;
  if (!content || (state.tab === 'after' && !state.review?.available)) return;
  const version = ++voiceVersion,
    syn = window.speechSynthesis;
  const voices = syn?.getVoices().filter((v) => v.localService && /^zh|^cmn/i.test(v.lang)) || [];
  const label = $('speak').querySelector('span');
  const retry = async () => {
    if (serial !== state.seq || version !== voiceVersion) return;
    state.speech = null;
    label.textContent = '停止朗读';
    const player = new Audio(apiStep(state.step, '/voice') + '?phase=' + state.tab);
    audio = player;
    player.onended = () => {
      if (audio === player) cancelVoice();
    };
    try {
      await player.play();
    } catch {
      if (audio === player) {
        cancelVoice();
        notify('当前未能播放这段本地中文朗读。可继续阅读本回合讲解。');
      }
    }
  };
  if (!voices.length) {
    await retry();
    return;
  }
  const utterance = new SpeechSynthesisUtterance(content);
  utterance.voice = voices[0];
  utterance.lang = voices[0].lang;
  state.speech = utterance;
  utterance.onend = () => {
    if (state.speech === utterance) cancelVoice();
  };
  utterance.onerror = () => {
    if (state.speech === utterance) retry();
  };
  label.textContent = '停止朗读';
  syn.speak(utterance);
}
function bind() {
  $('overview').onclick = overview;
  $('class-tab').onclick = () => $('dialog').close();
  $('keys').onclick = shortcuts;
  $('close').onclick = () => $('dialog').close();
  $('dialog').onclick = (e) => {
    if (e.target === $('dialog')) $('dialog').close();
  };
  $('prev').onclick = () => navigate(-1);
  $('next').onclick = () => navigate(1);
  $('play').onclick = togglePlay;
  $('scrub').oninput = () => {
    const at = Number($('scrub').value),
      stops = state.session?.stops || [];
    if (state.session?.map_clock && state.frame) {
      stopPlay();
      clearTimeout(scrubTimer);
      ++mapRequest;
      scrubTimer = setTimeout(() => seekMap(at), 75);
      return;
    }
    if (stops.length) {
      const closest = stops.reduce((a, b) => (Math.abs(a.at - at) <= Math.abs(b.at - at) ? a : b));
      select(closest.step);
    }
  };
  $('scrub').onchange = () => {
    if (state.frame && !state.session.map_clock) $('scrub').value = state.frame.at;
  };
  $('before').onclick = () => {
    if (state.frame) {
      cancelVoice();
      state.tab = 'before';
      teaching();
    }
  };
  $('after').onclick = showReview;
  $('coach').onclick = showCoach;
  $('speak').onclick = speak;
  $('focus').onclick = () => {
    state.zoom = !state.zoom;
    renderMap();
  };
  $('return-clock').onclick = () => select(state.step);
  $('layers-btn').onclick = () => {
    const show = $('layers').hidden;
    $('layers').hidden = !show;
    $('layers-btn').setAttribute('aria-expanded', String(show));
  };
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.layers-wrap')) {
      $('layers').hidden = true;
      $('layers-btn').setAttribute('aria-expanded', 'false');
    }
  });
  $('chat-form').onsubmit = (e) => {
    e.preventDefault();
    postQuestion();
  };
  $('question').onfocus = stopPlay;
  $('question').oninput = () => {
    stopPlay();
    $('send').disabled = state.posting || state.waiting || !$('question').value.trim();
  };
  $('question').onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
      e.preventDefault();
      postQuestion();
    }
  };
  document.addEventListener('keydown', (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return;
    if (e.key === 'Escape') {
      $('layers').hidden = true;
      $('layers-btn').setAttribute('aria-expanded', 'false');
      $('map-info').hidden = true;
      return;
    }
    if ($('dialog').open || e.target.matches('input,textarea,select') || !state.session) return;
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      navigate(-1);
    }
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      navigate(1);
    }
    if (e.key === ' ' && !e.target.closest('button,a')) {
      e.preventDefault();
      togglePlay();
    }
    if (e.key === '/') {
      e.preventDefault();
      $('question').focus();
    }
  });
  window.addEventListener('pagehide', () => {
    stopPlay();
    cancelVoice();
  });
  setInterval(() => {
    if (state.waiting && !state.posting && !document.hidden) loadHistory();
  }, 2800);
  $('rift').onerror = () => {
    $('rift').hidden = true;
    $('map-error').textContent = '本机未找到与本局版本匹配的地图底图';
    $('map-error').hidden = false;
  };
  window.speechSynthesis?.getVoices();
}
async function start() {
  bind();
  layers();
  try {
    state.session = await api('/api/session');
    const provider = state.session.dialogue_provider;
    if (provider === 'deepseek' || provider === 'sealed_local') {
      const label = $('dialogue-provider');
      if (provider === 'sealed_local') {
        label.textContent = '本机答疑。可以问这一停为什么这样走、什么时候换手，或核对当时的记录。';
      }
      label.hidden = false;
      $('question').setAttribute('aria-describedby', 'dialogue-provider');
    }
    if (state.session.map_clock) {
      $('play-mode').textContent = '逐秒地图';
      $('play').title = '逐秒播放小地图';
      $('scrub').setAttribute('aria-label', '地图游戏时钟');
    }
    $('coach').hidden = !state.session.coach_edition;
    state.map = await api('/api/map').catch(() => null);
    $('rift').src = '/assets/map11.png';
    matchHeader();
    if (!state.session.stops.length) {
      notify('这场对局还没有可交付的讲解停点。');
      document.querySelector('.layout').hidden = true;
      document.querySelector('.jump').hidden = true;
      $('speak').disabled = true;
      return;
    }
    const s = state.session,
      params = new URLSearchParams(window.location.search),
      param = Number(params.get('step')),
      requestedTime = params.get('t');
    const first =
      s.stops.find((row) => row.step === param) ||
      s.stops[0];
    await select(first.step);
    if (params.get('phase') === 'after' && first.step === param) await showReview();
    if (
      s.map_clock &&
      requestedTime?.trim() &&
      state.frame?.step === first.step &&
      mapTime === state.frame.at
    ) {
      const at = Number(requestedTime);
      if (Number.isFinite(at) && at >= 0 && at <= s.duration) await seekMap(at);
    }
    if (params.has('step') && first.step !== param && state.frame?.step === first.step)
      notify('所选停点暂无可读讲解，已打开 ' + (first.clock || clock(first.at)) + '。');
  } catch (e) {
    notify('课堂未能打开。' + e.message);
  }
}
start();
