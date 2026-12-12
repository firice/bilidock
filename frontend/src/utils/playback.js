export function getNextQueueItem(queue, currentBvid, repeatMode = 'off') {
  if (!Array.isArray(queue) || queue.length === 0) return null
  const index = queue.findIndex((item) => item && item.bvid === currentBvid)
  if (index < 0) return null
  if (repeatMode === 'one') return queue[index]
  return queue[index + 1] || (repeatMode === 'all' ? queue[0] : null)
}

export function isHistoryComplete(history) {
  const duration = Number(history && history.duration) || 0
  const progress = Number(history && history.progress) || 0
  return duration > 0 && progress / duration > 0.92
}

export function getResumeTime(history) {
  if (!history || isHistoryComplete(history)) return 0
  return Math.max(0, Number(history.progress) || 0)
}

export function shouldLoopMedia(repeatCurrent, sleepMinutes) {
  return Boolean(repeatCurrent) && Number(sleepMinutes) !== -1
}
