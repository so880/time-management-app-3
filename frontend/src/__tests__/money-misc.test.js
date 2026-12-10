// 家計（csv・logic・amazon）・大事な予定（important）・設定の CSV（SettingsIos.toCsv）・週単位の入力（HabitPanel.parsePeriodic）
// 「今月」を使う関数は vi.setSystemTime で日時を固定する（現地時刻の Date で作るのでタイムゾーンに左右されない）
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { buildImportItems, normalizeDate, parseAmountCell, parseCSV } from '../screens/money/csv.js'
import { buildInsights, monthlyUsageSeries, seriesForPeriod } from '../screens/money/logic.js'
import { matchAmazonOrders, parseAmazonOrders } from '../screens/money/amazon.js'
import { importantOf, meetPattern, pickDefault } from '../screens/shared/important.js'
import { toCsv } from '../screens/settings/SettingsIos.jsx'
import { parsePeriodic } from '../screens/more/HabitPanel.jsx'

describe('money/csv', () => {
  it('parseCSV："" の引用・中の改行とカンマ・CR・空行', () => {
    expect(parseCSV('a,"b,c","d""e"\r\n1,"x\ny",3\n\n,,\n')).toEqual([['a', 'b,c', 'd"e'], ['1', 'x\ny', '3']])
  })
  it('normalizeDate：いろいろな書き方。その月に無い日は外す', () => {
    expect(normalizeDate('2026/6/5')).toBe('2026-06-05')
    expect(normalizeDate('2026年6月5日 12:00')).toBe('2026-06-05')
    expect(normalizeDate('2026.12.31')).toBe('2026-12-31')
    expect(normalizeDate('2026/2/31')).toBeNull()
    expect(normalizeDate('2026/4/31')).toBeNull()
    expect(normalizeDate('2028/2/29')).toBe('2028-02-29')
    expect(normalizeDate('2026/13/1')).toBeNull()
    expect(normalizeDate('合計')).toBeNull()
  })
  it('parseAmountCell：¥・カンマ・全角・円・マイナス', () => {
    expect(parseAmountCell('¥1,234')).toBe(1234)
    expect(parseAmountCell('１２３円')).toBe(123)
    expect(parseAmountCell('-500')).toBe(-500)
    expect(parseAmountCell('abc')).toBeNull()
    expect(parseAmountCell('')).toBeNull()
  })
  it('buildImportItems：重複の疑い・メール由来の記録・カテゴリの推定', () => {
    const rows = [['日付', '金額', '内容'], ['2026/11/01', '500', 'セブンイレブン'], ['2026/11/02', '1,200', 'えきねっと'],
      ['2026/11/03', '800', 'カード会社'], ['2026/11/04', '-300', '返金']]
    const entries = [
      { kind: 'spend', date: '2026-11-01', amount: 500, detail: 'セブンイレブン' },
      { kind: 'spend', date: '2026-11-04', amount: 800, detail: '利用通知', source: 'mail' },
    ]
    const items = buildImportItems(rows, { date: 0, amount: 1, desc: 2 }, entries, {}, ['食費', '交通', 'その他'])
    expect(items.map((i) => [i.date, i.amount, i.category, i.dup, i.include])).toEqual([
      ['2026-11-01', 500, '食費', true, false],
      ['2026-11-02', 1200, '交通', false, true],
      ['2026-11-03', 800, 'その他', true, false],
      ['2026-11-04', -300, 'その他', false, false],
    ])
  })
})

describe('money/logic', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(2026, 10, 15, 12, 0)) })
  afterEach(() => { vi.useRealTimers() })
  const entries = [
    { kind: 'spend', date: '2026-11-02', amount: 3000, category: '外食' },
    { kind: 'spend', date: '2026-11-03', amount: 1000, category: '食費', validity: 'high', satisfaction: 1, detail: '高い弁当' },
    { kind: 'spend', date: '2026-10-10', amount: 1000, category: '食費' },
    { kind: 'sub', date: '2026-10-01', amount: 1200, planMonths: 12, usage: 'rare', category: '固定費', detail: '動画' },
  ]
  it('seriesForPeriod：今月は日ごと・今年は月ごと', () => {
    const m = seriesForPeriod(entries, 'month')
    expect(m.labels).toHaveLength(30)
    expect(m.values[1]).toBe(3000)
    expect(m.values[2]).toBe(1000)
    const y = seriesForPeriod(entries, 'year')
    expect(y.labels).toHaveLength(11)
    expect(y.values.slice(9)).toEqual([1000, 4000])
    const all = seriesForPeriod(entries, 'all')
    expect(all.labels).toEqual(['2026/10', '2026/11'])
  })
  it('monthlyUsageSeries：固定費は契約月数で割って配る', () => {
    const u = monthlyUsageSeries(entries, '10000')
    expect(u.months.map((o) => [o.ym, o.spend, o.sub])).toEqual([['2026-10', 1000, 100], ['2026-11', 4000, 100]])
    expect(u.months[1].pct).toBeCloseTo(41)
    expect(monthlyUsageSeries(entries, '').months[0].pct).toBeNull()
  })
  it('buildInsights：先月より増えた・高いのに満足が低い・使っていないサブスク', () => {
    const types = buildInsights(entries, 3000).map((x) => x.text.slice(0, 6))
    expect(types).toEqual(['今月は仕送り', '今月の通常支', '今月は「外食', '金額が高めな', '使用頻度や満'])
    expect(buildInsights([], null)).toEqual([expect.objectContaining({ type: 'good' })])
  })
})

describe('money/amazon', () => {
  it('注文履歴の貼り付け → 合計の金額と商品名。カードの記録と同額・±5 日で 1 対 1', () => {
    const text = [
      '注文日', '2026年11月1日', '合計', '￥1,980', '[プロテイン 1kg](https://www.amazon.co.jp/dp/B000)',
      '注文日 2026年11月3日', '合計 ￥500', 'USB Type-C ケーブル 1m',
      '注文日 2026年11月4日', '[読めない注文](https://www.amazon.co.jp/dp/B001)',
    ].join('\n')
    const orders = parseAmazonOrders(text)
    expect(orders).toEqual([
      { date: '2026-11-01', amount: 1980, title: 'プロテイン 1kg', items: 1 },
      { date: '2026-11-03', amount: 500, title: 'USB Type-C ケーブル 1m', items: 1 },
    ])
    const entries = [
      { id: 1, kind: 'spend', date: '2026-11-03', amount: 1980, detail: 'AMAZON.CO.JP' },
      { id: 2, kind: 'spend', date: '2026-11-20', amount: 500, detail: 'AMAZON.CO.JP' },
      { id: 3, kind: 'spend', date: '2026-11-03', amount: 500, detail: 'コンビニ' },
    ]
    const r = matchAmazonOrders(orders, entries)
    expect(r.matches.map((m) => [m.order.amount, m.entry.id])).toEqual([[1980, 1]])
    expect(r.unmatched.map((o) => o.amount)).toEqual([500])
    expect(r.candidates).toBe(2)
  })
})

describe('important（大事な予定）', () => {
  const day = {
    date: '2026-11-10',
    assignments: [{ id: 1, title: 'レポート', category: '大学', done: false }],
    events: [
      { id: 2, title: '一次面接', start: '14:00', category: '予定' },
      { id: 3, title: '昼食', start: '12:00' },
      { id: 4, title: '美容室', start: '18:00' },
      { id: 5, title: '期末試験', start: '10:00' },
    ],
    google: [{ id: 'g', title: '【大学】統計', start: '09:00' }, { id: 'h', title: '【就活】説明会 → 完了済み', start: '16:00' }],
    sheet: [{ id: 'E1', kind: 'event', title: '昼食', category: '', start: '12:00' }],
    jobs: [],
  }
  it('種類分け：締切・人と会う・予約・単発。決まりきった予定と授業は外す', () => {
    const out = importantOf(day)
    expect(out.map((x) => [x.key, x.type, x.done])).toEqual([
      ['a1', 'due', false], ['e5', 'meet', false], ['e2', 'meet', false], ['gh', 'meet', true], ['e4', 'resv', false],
    ])
  })
  it('「人と会う」の言葉は本体の特例の種類から作る', () => {
    const re = meetPattern(['面接'])
    expect(importantOf(day, re).find((x) => x.key === 'e5').type).toBe('once')
    expect(meetPattern(['a.b']).test('axb')).toBe(false)   // 記号はそのままの文字として扱う
  })
  it('シートの締切は締切、予定タブの行は名前で見分ける（決まりきった予定は外す）', () => {
    const d = { ...day, assignments: [], events: [], google: [],
                sheet: [{ id: 'T9', kind: 'due', title: 'ES 提出', category: '就活', start: '', allday: true },
                        { id: 'E2', kind: 'event', title: '一次面接', category: '就活', start: '15:00' },
                        { id: 'E3', kind: 'event', title: '夕食', category: '', start: '19:00' }] }
    const out = importantOf(d)
    expect(out.map((x) => [x.type, x.title, x.src])).toEqual([['due', 'ES 提出', 'sheet'], ['meet', '一次面接', 'sheet']])
  })
  it('pickDefault：今日以降で最初に大事な予定がある日', () => {
    const days = [{ date: '2026-11-08', assignments: [], events: [] }, { date: '2026-11-09', assignments: [], events: [] }, day]
    expect(pickDefault(days, '2026-11-08')).toBe('2026-11-10')
    expect(pickDefault(days.slice(0, 2), '2026-11-08')).toBe('2026-11-08')
    expect(pickDefault(days, '2026-12-01')).toBe('2026-11-10')
  })
})

describe('設定・習慣の入力', () => {
  it('toCsv：, " 改行を含む値は囲む', () => {
    const csv = toCsv([{ '日付': '2026-11-08', 'カテゴリ': '勉強', '内容': 'a,"b"', 'メモ': '1\n2' }])
    const [head, row] = [csv.split('\n')[0], csv.slice(csv.indexOf('\n') + 1)]
    expect(head.startsWith('日付,カテゴリ,内容')).toBe(true)
    expect(row).toBe('2026-11-08,勉強,"a,""b""",,,,,,,"1\n2"')
  })
  it('parsePeriodic：「タイトル,日数」。日数が無い・不正なら 0', () => {
    expect(parsePeriodic('洗濯,7\n 掃除 \n買い物,x\n,3\nA,B,-2')).toEqual([
      { title: '洗濯', every_days: 7 }, { title: '掃除', every_days: 0 }, { title: '買い物', every_days: 0 }, { title: 'A,B', every_days: 0 },
    ])
  })
})
