// 「今日」タブの 1 日の形（起きている時間・予定のかたまり・空き時間）と色
// LifeIos.jsx が 1 回だけ計算して、予定（FreeDay）・記録（RecordDay）・まとめ（DaySummary）に同じものを渡す
import { useLayoutEffect, useState } from 'react'
import { hmToMin } from '../../lib/format.js'
import { isRecord, itemSpans } from '../../lib/schedule.js'

// 色：tokens.css の --tl-*（黒・白それぞれでコントラストを確かめた値。Apple のカレンダーと同じ「薄い面＋濃い棒＋読める文字」）。
// 種類：fixed＝時間割（授業・生活）／event＝予定・Google／habit＝習慣／rec＝記録（実績・勉強）／sheet＝シート（Google スプレッドシート）／空き＝free
export const KIND_COLOR = {
  fixed: 'var(--tl-fixed)', event: 'var(--tl-event)', habit: 'var(--tl-habit)', rec: 'var(--tl-rec)',
  sheet: 'var(--tl-sheet)', free: 'var(--tl-free)',
}
export const KIND_TEXT = {
  fixed: 'var(--tl-fixed-text)', event: 'var(--tl-event-text)', habit: 'var(--tl-habit-text)', rec: 'var(--tl-rec-text)',
  sheet: 'var(--tl-sheet-text)', free: 'var(--tl-free-text)',
}
export const kindOf = (it) => (it.category === '習慣' ? 'habit' : isRecord(it) ? 'rec' : it.kind === 'sheet' ? 'sheet'
  : it.kind === 'schedule' ? 'fixed' : 'event')
export const colorOf = (it) => KIND_COLOR[kindOf(it)]
export const textColorOf = (it) => KIND_TEXT[kindOf(it)]

const MIN_GAP = 15

// items：lib/schedule.normalizeDayItems の一覧。isToday・nowMin：今日なら「いま／次の空き」を選ぶ
export function dayModel(items, isToday, nowMin) {
  let wake = 6 * 60
  let bed = 24 * 60
  for (const it of items) {
    if (it.category !== '睡眠' || !it.start || !it.end) continue
    const s = hmToMin(it.start); const e = hmToMin(it.end)
    if (s == null || e == null) continue
    if (e < s) { wake = Math.max(0, Math.min(e, 12 * 60)); bed = Math.max(s, 18 * 60) } else if (s < 12 * 60) wake = e; else bed = s
  }
  const busy = []
  for (const it of items) {
    if (it.cancelled || it.category === '睡眠') continue
    for (const [s, e] of itemSpans(it)) {
      const a = Math.max(s, wake); const b = Math.min(e, bed)
      if (b > a) busy.push({ s: a, e: b, it })
    }
  }
  busy.sort((x, y) => x.s - y.s || y.e - x.e)
  // 重なっている予定のかたまりごとに段を分ける（重ならない予定は横幅いっぱい）
  let cluster = []
  let clusterEnd = -1
  let laneEnds = []
  const close = () => { for (const c of cluster) c.lanes = Math.max(1, laneEnds.length); cluster = []; laneEnds = [] }
  for (const b of busy) {
    if (b.s >= clusterEnd) { close(); clusterEnd = b.e } else clusterEnd = Math.max(clusterEnd, b.e)
    let k = laneEnds.findIndex((end) => end <= b.s)
    if (k < 0) { k = laneEnds.length; laneEnds.push(0) }
    laneEnds[k] = b.e
    b.lane = k
    cluster.push(b)
  }
  close()
  const gaps = []
  let cur = wake
  for (const b of busy) {
    if (b.s - cur >= MIN_GAP) gaps.push({ s: cur, e: b.s })
    cur = Math.max(cur, b.e)
  }
  if (bed - cur >= MIN_GAP) gaps.push({ s: cur, e: bed })
  const freeTotal = gaps.reduce((a, g) => a + (g.e - g.s), 0)
  let focus = null
  if (isToday) {
    const inGap = gaps.find((g) => g.s <= nowMin && nowMin < g.e)
    if (inGap) focus = { ...inGap, mode: 'now' }
    else {
      const next = gaps.find((g) => g.s > nowMin)
      if (next) focus = { ...next, mode: 'next' }
    }
  } else if (gaps.length) {
    focus = { ...gaps.reduce((a, g) => (g.e - g.s > a.e - a.s ? g : a)), mode: 'longest' }
  }
  return { wake, bed, busy, gaps, freeTotal, focus }
}

// 縦の時間軸の横に書く名前の置き場所：上から順に重ならないよう下へずらし、はみ出したら下から押し上げる
// labels：[{ at（置きたい上端 px）, … }]。top を書き込んで返す
export function stackLabels(labels, H, lh) {
  labels.sort((a, b) => a.at - b.at)
  let last = -Infinity
  for (const l of labels) { l.top = Math.max(l.at, last + lh); last = l.top }
  let limit = H - lh
  for (let i = labels.length - 1; i >= 0; i--) { if (labels[i].top > limit) labels[i].top = limit; limit = labels[i].top - lh }
  return labels
}

// 要素の中の高さ（px）。大きさが変わったら描き直す（測る前は null）
export function useElementHeight(ref) {
  const [h, setH] = useState(null)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return undefined
    const measure = () => setH(el.clientHeight)
    measure()
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null
    ro?.observe(el)
    return () => ro?.disconnect()
  }, [ref])
  return h
}
