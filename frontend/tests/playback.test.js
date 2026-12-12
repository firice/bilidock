import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'
import { findNext, setAutoplay, setRepeatMode, upNext } from '../src/composables/useUpNext.js'
import { getResumeTime, isHistoryComplete, shouldLoopMedia } from '../src/utils/playback.js'

const queue = [{ bvid: 'BV1' }, { bvid: 'BV2' }, { bvid: 'BV3' }]

beforeEach(() => {
  upNext.queue = queue.map((item) => ({ ...item }))
  upNext.current = 'BV1'
  upNext.repeatMode = 'all'
  upNext.autoplay = true
})

test('does not pick an unrelated queue item when the current video is absent', () => {
  upNext.current = ''
  assert.equal(findNext(), null)
  upNext.current = 'BV-not-in-queue'
  assert.equal(findNext(), null)
})

test('advances through the queue even when list wrapping is disabled', () => {
  setRepeatMode('off')
  assert.equal(findNext().bvid, 'BV2')
})

test('stops at the queue end unless list repeat is enabled', () => {
  upNext.current = 'BV3'
  setRepeatMode('off')
  assert.equal(findNext(), null)
  setRepeatMode('all')
  assert.equal(findNext().bvid, 'BV1')
})

test('repeat-one mode resolves to the current item', () => {
  upNext.current = 'BV2'
  setRepeatMode('one')
  assert.equal(findNext().bvid, 'BV2')
})

test('repeat mode does not change the independent autoplay preference', () => {
  setAutoplay(false)
  setRepeatMode('all')
  assert.equal(upNext.autoplay, false)
  setRepeatMode('off')
  assert.equal(upNext.autoplay, false)
  setAutoplay(true)
  setRepeatMode('off')
  assert.equal(upNext.autoplay, true)
})

test('completed history resumes from the beginning', () => {
  const completed = { progress: 93, duration: 100 }
  assert.equal(isHistoryComplete(completed), true)
  assert.equal(getResumeTime(completed), 0)
  assert.equal(isHistoryComplete({ progress: 92, duration: 100 }), false)
  assert.equal(getResumeTime({ progress: 45, duration: 100 }), 45)
})

test('native single loop is independent and sleep-after-track wins', () => {
  assert.equal(shouldLoopMedia(true, 0), true)
  assert.equal(shouldLoopMedia(true, 15), true)
  assert.equal(shouldLoopMedia(false, 0), false)
  assert.equal(shouldLoopMedia(true, -1), false)
})
