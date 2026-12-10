import { describe, expect, it } from 'vitest'
import { buildBatches, createMoveSampler, createRageDetector, describeTarget, goalOf, isPrivateScreen, isReaction,
  normalizeApiPath, reactionRegion, scrollDepth } from '../lib/uxlog.js'

// 画面の部品の代わり（使うのは tagName・getAttribute・hasAttribute・parentElement・textContent・contains・nodeType だけ）
function el(tag, attrs = {}, text = '', parent = null) {
  const node = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    parentElement: parent,
    textContent: text,
    title: attrs.title ?? '',
    isContentEditable: attrs.contenteditable === 'true',
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    hasAttribute: (k) => k in attrs,
    contains: (n) => { for (let x = n; x; x = x.parentElement) if (x === node) return true; return false },
    querySelector: () => null,
  }
  return node
}

// 本人が書いた文の例（やること・習慣・ルーレット項目・予定・メモ・家計）
const USER_TEXTS = ['英語の長文読解', '歯医者 15:00', 'TOEIC 単語', '面接 ○○社', '12,000円 食費', 'メモの中身', 'secret']

describe('押した部品の見分け', () => {
  it('表示の文は読まない：クラスの短い道・タグ・押せるかだけ', () => {
    const card = el('div', { class: 'hds-card' })
    const btn = el('button', { class: 'hds-start big', 'aria-label': '英語の長文読解 を開始', title: 'TOEIC 単語' },
      '集中モードを始める（いまの勉強：英語の長文読解）', card)
    const icon = el('svg', {}, '', btn)
    const d = describeTarget(icon, 'home')
    expect(d).toEqual({ tag: 'button', ia: true, cls: 'div.hds-card > button.hds-start.big' })
  })

  it('本人が書いた文は、どこに出ていても記録に入らない', () => {
    for (const text of USER_TEXTS) {
      for (const screen of ['home', 'more', 'more/habits', 'more/roulette', 'money', 'life']) {
        const li = el('li', { class: 'hds-row' })
        const btn = el('button', { 'aria-label': text, title: text, class: 'hds-check' }, text, li)
        const span = el('span', {}, text, btn)
        for (const target of [span, btn, li, el('input', { value: text, type: 'password' }, text, li),
          el('div', { contenteditable: 'true' }, text)]) {
          expect(JSON.stringify(describeTarget(target, screen))).not.toContain(text)
        }
      }
    }
  })

  it('data-ux があればそれを使う（決まった文字の名前だけ）', () => {
    const btn = el('button', { 'data-ux': 'home.timer-start' }, '開始')
    expect(describeTarget(btn, 'home').ux).toBe('home.timer-start')
    const bad = el('button', { 'data-ux': 'やることの名前' }, 'x')
    expect(describeTarget(bad, 'home').ux).toBeUndefined()
    const inner = el('span', {}, 'x', el('a', { href: '#', 'data-ux': 'more.uxlog' }))
    expect(describeTarget(inner, 'more').ux).toBe('more.uxlog')
  })

  it('data-ux-private の範囲と private の画面には印を付ける', () => {
    const box = el('section', { 'data-ux-private': '' })
    expect(describeTarget(el('button', {}, 'x', box), 'home').priv).toBe(true)
    for (const s of ['money', 'cal', 'life', 'more/settings', 'review', 'daysetup', 'more/job']) {
      expect(isPrivateScreen(s)).toBe(true)
      expect(describeTarget(el('button', {}, 'x'), s).priv).toBe(true)
    }
    expect(isPrivateScreen('home')).toBe(false)
    expect(isPrivateScreen('more/habits')).toBe(false)
  })

  it('押せる部品ではない所は ia=false', () => {
    const span = el('span', { class: 'odw-title' }, '見出し')
    expect(describeTarget(span, 'more').ia).toBe(false)
    expect(describeTarget(span, 'more', 'pointer').ia).toBe(true)   // 指の形のカーソルなら押せる所
    expect(describeTarget(el('div', { role: 'button' }, 'x'), 'more').ia).toBe(true)
  })
})

describe('押した反応の見分け', () => {
  const page = el('div', { class: 'tab-pane' })
  const list = el('section', { class: 'list' }, '', page)
  const card = el('div', { class: 'card' }, '', list)
  const row = el('div', { class: 'row' }, '', card)
  const btn = el('button', {}, '', row)
  const clockBox = el('div', { class: 'clock', 'data-ux-auto': '' }, '', page)
  const clockDigit = el('span', {}, '', clockBox)
  const far = el('div', { class: 'far' }, '', page)
  const region = reactionRegion(el('span', {}, '', btn))
  const added = (...nodes) => ({ type: 'childList', addedNodes: nodes, removedNodes: [] })

  it('押した部品から3段上まで（画面の入れ物は越えない）', () => {
    expect(region).toBe(list)
  })
  it('押した部品の近くの変化は反応', () => {
    expect(isReaction({ type: 'attributes', target: btn }, region)).toBe(true)
    expect(isReaction({ target: card, ...added(el('p', {})) }, region)).toBe(true)
  })
  it('時計など自分で動く所・遠くの変化は反応ではない', () => {
    expect(isReaction({ target: clockDigit, ...added(el('i', {})) }, region)).toBe(false)
    expect(isReaction({ type: 'attributes', target: clockDigit }, region)).toBe(false)
    expect(isReaction({ type: 'attributes', target: far }, region)).toBe(false)
    expect(isReaction({ target: far, ...added(el('p', {})) }, region)).toBe(false)
    expect(isReaction({ target: btn, type: 'childList', addedNodes: [{ nodeType: 3 }], removedNodes: [] }, region)).toBe(false)   // 文字だけの変化
  })
  it('どこに出ても、窓・お知らせは反応', () => {
    expect(isReaction({ target: far, ...added(el('div', { role: 'dialog' })) }, region)).toBe(true)
    expect(isReaction({ target: far, ...added(el('div', { class: 'toast' })) }, region)).toBe(true)
  })
  it('押した部品が消えた・すぐ上で並びが変わったのも反応', () => {
    expect(isReaction({ target: page, type: 'childList', addedNodes: [], removedNodes: [list] }, region)).toBe(true)
    expect(isReaction({ target: page, ...added(el('p', {})) }, region)).toBe(true)   // region（list）のすぐ上
  })
})

describe('連打の判定', () => {
  it('同じ所を短い間に続けて押すと数が増え、離れる・間があくと 1 に戻る', () => {
    const rage = createRageDetector({ windowMs: 700, radius: 30 })
    expect(rage(0, 100, 100, 'a')).toBe(1)
    expect(rage(300, 105, 102, 'a')).toBe(2)
    expect(rage(600, 98, 99, 'a')).toBe(3)
    expect(rage(900, 100, 100, 'a')).toBe(4)
    expect(rage(2000, 100, 100, 'a')).toBe(1)      // 間があいた
    expect(rage(2100, 300, 100, 'a')).toBe(1)      // 離れた所
    expect(rage(2200, 300, 100, 'b')).toBe(1)      // 別の部品
  })
})

describe('カーソルの間引き', () => {
  it('200ms ごと・動いたときだけ', () => {
    const keep = createMoveSampler({ intervalMs: 200, minDist: 4 })
    expect(keep(0, 10, 10)).toBe(true)
    expect(keep(100, 50, 50)).toBe(false)   // 早すぎる
    expect(keep(250, 11, 11)).toBe(false)   // 動いていない
    expect(keep(300, 60, 60)).toBe(true)
  })
})

describe('API の道', () => {
  it('中身（番号・名前）を含まない形にする', () => {
    expect(normalizeApiPath('/api/life/events/12/done')).toBe('/api/life/events/:x/done')
    expect(normalizeApiPath('/api/habits/%E8%8B%B1%E8%AA%9E?x=1')).toBe('/api/habits/:x')
    expect(normalizeApiPath('/bg/a.png')).toBe('')
  })
  it('よくある操作の名前', () => {
    expect(goalOf('POST', '/api/widget/start')).toBe('timer_start')
    expect(goalOf('POST', '/api/todo/check')).toBe('todo_check')
    expect(goalOf('POST', '/api/sheet/complete')).toBe('sheet_complete')
    expect(goalOf('POST', '/api/fatigue')).toBe('fatigue_mark')
    expect(goalOf('GET', '/api/widget/start')).toBe(null)
    expect(goalOf('POST', '/api/ux/events')).toBe(null)
  })
})

describe('スクロールの深さ', () => {
  it('見えている下の端の割合', () => {
    expect(scrollDepth(0, 500, 1000)).toBe(0.5)
    expect(scrollDepth(500, 500, 1000)).toBe(1)
    expect(scrollDepth(0, 500, 500)).toBe(null)   // スクロールできない
  })
})

describe('送るまとまり', () => {
  it('件数と大きさの上限で分ける', () => {
    const q = Array.from({ length: 450 }, (_, i) => ({ k: 'click', t: i }))
    const bs = buildBatches(q, 'sid123456', { maxEvents: 200, maxBytes: 60000 })
    expect(bs.map((b) => JSON.parse(b).events.length)).toEqual([200, 200, 50])
    expect(JSON.parse(bs[0]).sid).toBe('sid123456')
    const big = Array.from({ length: 10 }, () => ({ k: 'moves', pts: Array(500).fill([1000, 1000]) }))
    for (const b of buildBatches(big, 'sid123456', { maxEvents: 200, maxBytes: 20000 })) expect(b.length).toBeLessThanOrEqual(20000)
  })
})

describe('押した反応の見分け（開く部品）', () => {
  it('押した summary の details が開いた（すぐ上の属性の変化）は反応', () => {
    const list = el('div', { class: 'ios-list' })
    const details = el('details', {}, '', list)
    const summary = el('summary', { class: 'ios-row' }, '', details)
    expect(isReaction({ type: 'attributes', target: details }, summary)).toBe(true)
    expect(isReaction({ type: 'attributes', target: el('div', { role: 'status' }) }, summary)).toBe(false)
  })
})
