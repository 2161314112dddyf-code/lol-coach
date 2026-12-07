const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../lol_coach/web_classroom/listen.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const notice = '位置或命令不能证明技能命中、走到目标点或获得某笔收益。';

function chapters() {
  if (process.env.LOL_LISTEN_TIMELINE) {
    const real = JSON.parse(fs.readFileSync(process.env.LOL_LISTEN_TIMELINE, 'utf8')).chapters;
    // Keep the real timings and phrases from stops 12–15.
    return real.slice(11, 15);
  }
  return Array.from({ length: 4 }, (_, i) => {
    const start = 20 * i;
    return { step: i + 1, at: start, start, cues: [
      { start, end: start + 12, phase: 'decision', text: '先看女警。' },
      { start: start + 12, end: start + 15, phase: 'retrospective', text: '这里没有技能命中记录。' },
      { start: start + 15, end: start + 20, phase: 'retrospective', text: notice },
    ] };
  });
}

async function openPlayer(rows, ranges = []) {
  const elements = new Map(), boundaries = [], seeks = [];
  function element(id) {
    if (!elements.has(id)) elements.set(id, { checked: true, add() {} });
    return elements.get(id);
  }
  const media = element('audio');
  let time = 0;
  Object.assign(media, {
    paused: false, seeking: false, volume: 1, muted: false,
    played: { get length() { return ranges.length; }, start: i => ranges[i][0], end: i => ranges[i][1] },
    addTextTrack() { return { addCue: cue => boundaries.push(cue) }; },
  });
  Object.defineProperty(media, 'currentTime', {
    get: () => time, set(to) { time = to; seeks.push(to); },
  });
  class Cue { constructor(start, end) { this.start = start; this.end = end; } }
  await vm.runInNewContext(script, {
    document: { getElementById: element }, fetch: async () => ({ ok: true, json: async () => ({ chapters: rows }) }),
    Option: class {}, VTTCue: Cue, window: { VTTCue: Cue },
  });
  function move(to) { time = to; media.ontimeupdate(); }
  function finishSeek() { media.seeking = true; media.onseeking(); media.seeking = false; media.onseeked(); }
  function drag(to) { time = to; finishSeek(); }
  function enter(i) {
    time = rows[i].cues.at(-1).start;
    boundaries.find(cue => cue.start === time)?.onenter();
    media.ontimeupdate();
  }
  return { media, enter, drag, move, finishSeek, ranges, seeks, element };
}

test('完整听过一次，后续相同提示可连续略过，专门的判断仍播放', async () => {
  const rows = chapters(), ends = rows.map(row => row.cues.at(-1));
  assert.ok(ends.every(cue => cue.text === notice));
  const p = await openPlayer(rows);
  p.enter(0);
  assert.deepEqual(p.seeks, []);
  p.ranges.push([ends[0].start, ends[0].end]);
  p.move(rows[1].cues.at(-2).start);
  assert.deepEqual(p.seeks, []);
  for (const i of [1, 2]) {
    p.enter(i);
    assert.equal(p.seeks.at(-1), ends[i].end);
    p.finishSeek();
  }
  rows[3].cues.at(-1).text = '这个停点没有塔姆的技能冷却。';
  const different = await openPlayer(rows, p.ranges);
  different.enter(3);
  assert.deepEqual(different.seeks, []);
});

test('手动选章、拖动、重新打开或仅听过半句后，重新朗读完整提示', async () => {
  const rows = chapters(), ends = rows.map(row => row.cues.at(-1));
  for (const mode of ['menu', 'next', 'drag', 'partial', 'reopen']) {
    const p = await openPlayer(rows);
    if (mode !== 'reopen') p.ranges.push([ends[0].start + (mode === 'partial' ? 1 : 0), ends[0].end]);
    if (mode === 'menu') { p.element('stops').value = 1; p.element('stops').onchange(); p.finishSeek(); }
    if (mode === 'next') { p.element('next').onclick(); p.finishSeek(); }
    if (mode === 'drag') p.drag(ends[1].start - 1);
    const count = p.seeks.length;
    p.enter(1);
    assert.equal(p.seeks.length, count, mode);
    p.ranges.push([ends[1].start, ends[1].end]);
    p.enter(2);
    assert.equal(p.seeks.at(-1), ends[2].end, mode);
  }
});

test('关闭选项、暂停及静音均不触发跳转', async () => {
  const rows = chapters(), before = rows[0].cues.at(-1);
  for (const mode of ['off', 'pause', 'mute']) {
    const p = await openPlayer(rows, [[before.start, before.end]]);
    if (mode === 'off') p.element('skip-repeat').checked = false;
    if (mode === 'pause') p.media.paused = true;
    if (mode === 'mute') { p.media.muted = true; p.media.onvolumechange(); }
    p.enter(1);
    assert.deepEqual(p.seeks, [], mode);
  }
});

test('静音时跳回前章，解除静音后仍能完整听到提示', async () => {
  const rows = chapters(), before = rows[0].cues.at(-1);
  const p = await openPlayer(rows);
  p.media.muted = true;
  p.media.onvolumechange();
  p.drag(before.start - 1);
  p.ranges.push([before.start, before.end]);
  p.move(before.end + 1);
  p.media.muted = false;
  p.media.onvolumechange();
  p.enter(1);
  assert.deepEqual(p.seeks, []);
});
