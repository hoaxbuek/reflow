const test = require('node:test');
const assert = require('node:assert/strict');
const { goldIntervals, goldMoments, goldSegments } = require('../src/lol_agent/app/web/timeline.js');

test('连续持平后反超使用完整区间，最大波动仍按相邻帧计算', () => {
  const frames = [10, 11, 12, 13].map(minute => ({ minute }));
  const deltas = [-100, 0, 0, 200];
  const reversals = goldMoments(frames, deltas).filter(item => item.reversal);
  assert.equal(reversals.length, 1);
  const { startIndex, index, before, after, change } = reversals[0];
  assert.deepEqual([startIndex, index, before, after, change], [0, 3, -100, 200, 300]);
  assert.deepEqual(goldIntervals(frames, deltas).map(item => item.change), [100, 0, 200]);
  assert.equal(goldMoments(frames, [100, 0, -100, 50]).filter(item => item.reversal).length, 2);
  assert.equal(goldMoments(frames, [100, 0, null, -100]).some(item => item.reversal), false);
  assert.equal(goldMoments(frames, [100, 0, 0, 100]).some(item => item.reversal), false);
  frames[3].minute = 15;
  assert.equal(goldMoments(frames, deltas).some(item => item.reversal), false);
});

test('缺帧区间不能成为反超或最大波动，折线也在此断开', () => {
  const frames = [10, 15, 16].map(minute => ({ minute, player_gold: minute * 100 }));
  assert.deepEqual(goldIntervals(frames.slice(0, 2), [-100, 200]), []);
  assert.deepEqual(goldIntervals(frames, [-100, 200, 180]), [
    { index: 2, before: 200, after: 180, change: -20, reversal: false },
  ]);
  assert.deepEqual(goldSegments(frames, 'player_gold'), [[0], [1, 2]]);
});

test('以实际时间戳为准，允许 65 秒，忽略重复、倒序及缺值', () => {
  const frames = [0, 65000, 130001, 130001, 129000, 189000, 249000].map(
    (timestamp_ms, minute) => ({ minute, timestamp_ms })
  );
  assert.deepEqual(goldIntervals(frames, [-7, 5, 1, 3, 4, null, 9]), [
    { index: 1, before: -7, after: 5, change: 12, reversal: true },
  ]);
  const values = [2, null, 0, 4];
  assert.deepEqual(goldSegments(values.map((gold, minute) => ({ minute, gold })), 'gold'), [[0], [2, 3]]);
});

const { areContinuousFrames, nearestFrameIndex } = require('../src/lol_agent/app/web/timeline.js');

test('连续性判定按 65 秒含端点，重复或倒序时间戳不算连续', () => {
  assert.equal(areContinuousFrames({ timestamp_ms: 60000 }, { timestamp_ms: 125000 }), true);
  assert.equal(areContinuousFrames({ timestamp_ms: 60000 }, { timestamp_ms: 125001 }), false);
  assert.equal(areContinuousFrames({ timestamp_ms: 60000 }, { timestamp_ms: 60000 }), false);
  assert.equal(areContinuousFrames({ timestamp_ms: 60000 }, { timestamp_ms: 59000 }), false);
});

test('最近帧索引忽略非有限时间，等距时保留靠前者，空帧返回 -1', () => {
  const frames = [10, 11, 12].map(minute => ({ minute, timestamp_ms: minute * 60000 }));
  assert.equal(nearestFrameIndex([], 10000), -1);
  assert.equal(nearestFrameIndex(frames, NaN), -1);
  assert.equal(nearestFrameIndex(frames, 10 * 60000 + 1), 0);
  assert.equal(nearestFrameIndex(frames, 11.5 * 60000), 1);
});
