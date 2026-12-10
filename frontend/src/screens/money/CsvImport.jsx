// 💰 利用明細 CSV の取り込み。MoneyIos.jsx から分けた
import { useState } from 'react'
import * as api from '../../api.js'
import { runAction } from '../../lib/useAsyncAction.js'
import { yen } from './logic.js'
import { autoDetectColumns, buildImportItems, decodeCSVBuffer, parseCSV } from './csv.js'
import { ToolPanel } from './parts.jsx'

/* ---------- CSV取り込み ---------- */
function CsvImport({ entries, cats, shopMap, onImported, showToast }) {
  const [state, setState] = useState(null) // {rows, cols, mapping, items}
  const [msg, setMsg] = useState('')

  const onFile = async (e) => {
    const input = e.target
    const f = input.files?.[0]
    if (!f) return
    try {
      const rows = parseCSV(decodeCSVBuffer(await f.arrayBuffer()))
      if (!rows.length) { setMsg('CSVを読み取れませんでした。'); setState(null); return }
      const det = autoDetectColumns(rows)
      if (det.date < 0) det.date = 0
      if (det.amount < 0) det.amount = Math.min(1, det.cols - 1)
      if (det.desc < 0) det.desc = Math.min(2, det.cols - 1)
      const mapping = { date: det.date, amount: det.amount, desc: det.desc }
      setState({ rows, cols: det.cols, mapping, items: buildImportItems(rows, mapping, entries, shopMap, cats) })
      setMsg('')
    } catch (err) {
      setMsg('CSVを読み取れませんでした：' + (err?.message ?? ''))
      setState(null)
    } finally {
      input.value = ''   // 同じファイルをもう一度選んでも読み直せるように（失敗したときも）
    }
  }

  const remap = (key, col) => {
    const mapping = { ...state.mapping, [key]: col }
    setState({ ...state, mapping, items: buildImportItems(state.rows, mapping, entries, shopMap, cats) })
  }

  const run = async () => {
    const chosen = state.items.filter((it) => it.include)
    // 返金・マイナスの行は登録しない（チェックしていても）。何件外したかを知らせる
    const items = chosen.filter((it) => it.amount > 0)
      .map((it) => ({ date: it.date, amount: it.amount, category: it.category, detail: it.desc }))
    const skipped = chosen.length - items.length
    await runAction(showToast, async () => {
      const res = await api.bulkAddMoneyEntries(items)
      setState(null)
      onImported()
      return res
    }, (res) => `${res.added}件を登録しました ✅（カテゴリの対応は次回に引き継がれます）`
      + (skipped > 0 ? `・返金・マイナスの ${skipped}件は登録していません` : ''))
  }

  const inc = state?.items.filter((it) => it.include).length ?? 0
  const dup = state?.items.filter((it) => it.dup).length ?? 0

  return (
    <ToolPanel label="利用明細の取り込み（CSV）">
      <div className="caption u-my6">
        三井住友カード（Vpass）やJCBデビット等の明細CSVをまとめて「通常の支出」として登録
        （Shift-JIS/UTF-8自動判別・列自動判定・店名からカテゴリ推定・登録済みは重複として除外）。
      </div>
      <input type="file" accept=".csv,text/csv" onChange={onFile} />
      {msg && <div className="warn-box">{msg}</div>}
      {state && (
        <>
          <div className="edit-row u-mt8">
            {[['date', '日付の列'], ['amount', '金額の列'], ['desc', '内容の列']].map(([k, l]) => (
              <label key={k}>{l}
                <select value={state.mapping[k]} onChange={(e) => remap(k, parseInt(e.target.value, 10))}>
                  {Array.from({ length: state.cols }, (_, c) => (
                    <option key={c} value={c}>{c + 1}列目</option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          <div className="caption u-my6">
            読み取り {state.items.length}件 ／ 登録対象 {inc}件
            {dup > 0 && `（重複の疑い ${dup}件は外してあります）`}
          </div>
          <div className="m-imp-wrap">
            {state.items.slice(0, 300).map((it, i) => (
              <div key={i} className={'edit-row' + (it.include ? '' : ' m-off')}>
                <input type="checkbox" checked={it.include}
                       onChange={(e) => {
                         const items = [...state.items]
                         items[i] = { ...it, include: e.target.checked }
                         setState({ ...state, items })
                       }} />
                <span className="life-time">{it.date}</span>
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {it.desc || '（内容なし）'}
                </span>
                <span className="hbar-val">{yen(it.amount)}</span>
                <select value={it.category}
                        onChange={(e) => {
                          const items = [...state.items]
                          items[i] = { ...it, category: e.target.value }
                          setState({ ...state, items })
                        }}>
                  {cats.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
                {it.dup && !it.dupMail && <span className="m-badge dup">登録済みの疑い</span>}
                {it.dupMail && <span className="m-badge dup">メール登録済みの疑い</span>}
                {it.amount < 0 && <span className="m-badge dup">返金・マイナス</span>}
              </div>
            ))}
          </div>
          <button type="button" className="w-action" onClick={run} disabled={inc === 0}>
            チェックした明細をまとめて登録
          </button>
        </>
      )}
    </ToolPanel>
  )
}

export default CsvImport
