/*
 * 时间线纯函数：帧连续性判定、经济区间与折线分段。
 * 浏览器里作为全局函数使用，Node 里通过 module.exports 供 tests/timeline.test.cjs 校验。
 */

function frameTimestamp(frame) {
  return frame.timestamp_ms ?? frame.minute * 60000;
}

function areContinuousFrames(previous, current) {
  const start = frameTimestamp(previous);
  const end = frameTimestamp(current);
  return end > start && end - start <= 65000;
}

function goldIntervals(frames, deltas) {
  const intervals = [];
  let lastNonzero = null;
  for (let index = 1; index < frames.length; index += 1) {
    const before = deltas[index - 1];
    const after = deltas[index];
    if (!Number.isFinite(before) || !Number.isFinite(after) || !areContinuousFrames(frames[index - 1], frames[index])) {
      lastNonzero = null;
      continue;
    }
    if (before !== 0) lastNonzero = index - 1;
    const reversal = lastNonzero !== null && deltas[lastNonzero] * after < 0;
    const interval = { index, before, after, change: after - before, reversal };
    // 最大波动只计算相邻帧，反超卡片还需要持平前的起点。
    if (reversal && before === 0) interval.reversalStart = lastNonzero;
    intervals.push(interval);
  }
  return intervals;
}

function goldMoments(frames, deltas) {
  return goldIntervals(frames, deltas).filter(item => item.change !== 0).map(item => {
    const startIndex = item.reversalStart ?? item.index - 1;
    const before = deltas[startIndex];
    return { ...item, startIndex, before, change: item.after - before };
  });
}

function goldSegments(frames, field) {
  const segments = [];
  frames.forEach((frame, index) => {
    if (!Number.isFinite(frame[field])) return;
    if (!index || !Number.isFinite(frames[index - 1][field]) || !areContinuousFrames(frames[index - 1], frame)) {
      segments.push([]);
    }
    segments.at(-1).push(index);
  });
  return segments;
}

function nearestFrameIndex(frames, timestamp) {
  if (!frames.length || !Number.isFinite(timestamp)) return -1;
  return frames.reduce((nearest, frame, index) => (
    Math.abs(frameTimestamp(frame) - timestamp) < Math.abs(frameTimestamp(frames[nearest]) - timestamp)
      ? index : nearest
  ), 0);
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { areContinuousFrames, frameTimestamp, goldIntervals, goldMoments, goldSegments, nearestFrameIndex };
}
