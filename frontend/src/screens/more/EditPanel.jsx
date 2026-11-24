// その他 › 気分転換の候補・目標の日付・勉強1回の長さ・勉強できる時間帯・ゲームブロック・背景画像のURL の各画面
// （views/dashboard.py の編集モードの移植。見出しと戻るは IosShell の SubHeader）
// 設定は PUT /api/settings で保存する。本体の返事を待ってから「保存しました」を出し、断られたとき（制限中の 423 など）は理由を出す
import { useEffect, useState } from 'react'
import * as api from '../../api.js'
import { DAY_NAMES, ymd } from '../../lib/format.js'
import { usePolicy } from '../../lib/sharedPoll.js'
import { runAction } from '../../lib/useAsyncAction.js'

const DEFAULT_ROUTINE_DAY = [{ start: '09:00', end: '22:00' }]

// ---- 抽選の候補の編集（edit_list_ui の移植。気分転換） ----
function EditList({ label, keyName, settings, save, showToast }) {
  const list = settings[keyName] ?? []
  const disabled = settings[`${keyName}_disabled`] ?? []
  const [newItem, setNewItem] = useState('')

  const rename = (i, nv) => {
    const lst = [...list]
    const old = lst[i]
    if (nv === old) return
    const dis = [...disabled]
    const di = dis.indexOf(old)
    if (di >= 0) dis[di] = nv
    lst[i] = nv
    save({ [keyName]: lst, [`${keyName}_disabled`]: dis })
  }

  const toggle = (item, active) => {
    let dis = [...disabled]
    if (active) dis = dis.filter((x) => x !== item)
    else if (!dis.includes(item)) dis.push(item)
    save({ [`${keyName}_disabled`]: dis })
  }

  const remove = (i) => {
    const lst = [...list]
    const item = lst[i]
    lst.splice(i, 1)
    const dis = disabled.filter((x) => x !== item)
    save({ [keyName]: lst, [`${keyName}_disabled`]: dis })
  }

  const add = async (e) => {
    e.preventDefault()
    const v = newItem.trim()
    if (!v) {
      showToast('⚠️ 空欄は追加できません')
      return
    }
    const r = await save({ [keyName]: [...list, v] }, `「${v}」を追加しました ✅`)
    if (r.ok) setNewItem('')
  }

  return (
    <div>
      <div className="caption u-mb8">
        スイッチをオフにすると『無効』になり、消さずに抽選から除外できます。🗑で削除。
      </div>
      {list.map((item, i) => (
        <div className="edit-row" key={`${i}_${item}`}>
          <input type="text" defaultValue={item} aria-label={`${label}の名前`} onBlur={(e) => rename(i, e.target.value)} />
          <input type="checkbox" title="有効/無効" aria-label={`${item} を有効にする`}
                 checked={!disabled.includes(item)} onChange={(e) => toggle(item, e.target.checked)} />
          <button type="button" className="icon" aria-label={`${item} を削除`} onClick={() => remove(i)}>🗑</button>
        </div>
      ))}
      <form onSubmit={add} className="edit-row">
        <input type="text" placeholder={`新しい${label}を入力してEnter…`} aria-label={`新しい${label}`}
               value={newItem} onChange={(e) => setNewItem(e.target.value)} />
        <button type="submit">➕ 追加</button>
      </form>
    </div>
  )
}

// ---- 曜日別の勉強できる時間帯 ----
function RoutineEditor({ settings, save }) {
  // 7 日分にそろえた写し（設定の値そのものは書き換えない）
  const routine = DAY_NAMES.map((_, i) => settings.daily_routine?.[i] ?? DEFAULT_ROUTINE_DAY)
  const edit = (fn) => {
    const r = routine.map((d) => d.map((iv) => ({ ...iv })))
    fn(r)
    save({ daily_routine: r })
  }
  const update = (di, ri, field, value) => edit((r) => { r[di][ri][field] = value })
  const removeIv = (di, ri) => edit((r) => { r[di].splice(ri, 1) })
  const addIv = (di) => edit((r) => { r[di].push({ start: '09:00', end: '12:00' }) })

  return (
    <div>
      <div className="caption u-mb8">
        曜日ごとに『勉強できる時間帯』を複数登録できます（大学・食事の時間は除いて登録）。
        ホームの『今日まだ勉強できる時間』に反映されます。
      </div>
      {DAY_NAMES.map((dn, di) => (
        <div key={dn} className="ios-day-block">
          <strong>{dn}曜日</strong>
          {routine[di].length === 0 && <div className="caption">（時間帯なし）</div>}
          {routine[di].map((iv, ri) => (
            <div className="edit-row" key={ri}>
              <input type="time" value={iv.start ?? '09:00'} aria-label={`${dn}曜日 ${ri + 1}つ目の開始`}
                     onChange={(e) => update(di, ri, 'start', e.target.value)} />
              〜
              <input type="time" value={iv.end ?? '22:00'} aria-label={`${dn}曜日 ${ri + 1}つ目の終了`}
                     onChange={(e) => update(di, ri, 'end', e.target.value)} />
              <button type="button" className="icon" aria-label={`${dn}曜日 ${ri + 1}つ目を削除`} onClick={() => removeIv(di, ri)}>🗑</button>
            </div>
          ))}
          <button type="button" className="small" onClick={() => addIv(di)}>➕ {dn}に時間帯を追加</button>
        </div>
      ))}
    </div>
  )
}

// ---- 目標の編集（名前・日付・1日の時間をまとめて1ページに） ----
function GoalsEditor({ settings, save, showToast }) {
  const goals = settings.goals ?? []
  const goalCap = usePolicy().goal_cap
  const change = (i, field, value) => {
    const gs = goals.map((x) => ({ ...x }))
    gs[i][field] = value
    save({ goals: gs })
  }
  return (
    <div>
      {goals.map((g, i) => (
        // key に名前を含める（削除で行がずれたとき、前の行の名前の入力欄（defaultValue）が残らないように）
        <div key={`${i}:${g.name}`} className="ios-goal-block">
          <div className="edit-row">
            <input type="text" defaultValue={g.name ?? ''} placeholder="目標の名前" aria-label="目標の名前"
                   onBlur={(e) => { if (e.target.value !== g.name) change(i, 'name', e.target.value) }} />
            <button type="button" className="icon" aria-label={`${g.name} を削除`} onClick={() => {
              if (goals.length <= 1) { showToast('⚠️ 目標は最低1つ必要です'); return }
              save({ goals: goals.filter((_, j) => j !== i) })
            }}>🗑</button>
          </div>
          <div className="edit-row">
            <input type="date" value={g.date ?? ''} aria-label="目標の日付" onChange={(e) => change(i, 'date', e.target.value)} />
            <label className="u-nowrap">
              1日{' '}
              <input type="number" min="1" max="24" value={parseInt(g.hours ?? 2, 10)}
                     style={{ width: 64 }}
                     onChange={(e) => change(i, 'hours', Math.max(1, Math.min(24, parseInt(e.target.value || 1, 10))))} />{' '}時間
            </label>
          </div>
        </div>
      ))}
      {goals.length < goalCap ? (
        <button type="button" className="small" onClick={() => {
          save({ goals: [...goals, { name: '新しい目標', date: ymd(), hours: 2 }] })
        }}>➕ 目標を追加</button>
      ) : (
        <div className="caption">見やすさのため目標は最大{goalCap}個までです。</div>
      )}
    </div>
  )
}

// ---- 勉強タスクの所要時間 ----
function DurationEditor({ settings, save }) {
  const [durMax, setDurMax] = useState(parseInt(settings.study_dur_max ?? 60, 10))
  const apply = (v) => {
    const nv = Math.max(30, Math.min(600, parseInt(v || 30, 10)))
    setDurMax(nv)
    save({ study_dur_min: 30, study_dur_max: nv })
  }
  return (
    <div>
      <div className="caption u-mb8">
        下限は30分で固定。上限はスライダー・±ボタン・直接入力（10刻み）で変更できます。
      </div>
      <input type="range" min="30" max="600" step="10" value={durMax} aria-label="勉強1回の長さの上限（分）"
             className="u-w100"
             onChange={(e) => setDurMax(parseInt(e.target.value, 10))}
             onMouseUp={(e) => apply(e.target.value)}
             onTouchEnd={(e) => apply(e.target.value)} />
      <div className="edit-row">
        <button type="button" className="small" onClick={() => apply(durMax - 30)}>−30</button>
        <button type="button" className="small" onClick={() => apply(durMax - 10)}>−10</button>
        <button type="button" className="small" onClick={() => apply(durMax + 10)}>＋10</button>
        <button type="button" className="small" onClick={() => apply(durMax + 30)}>＋30</button>
        <input type="number" min="30" step="10" value={durMax} style={{ width: 90 }} aria-label="上限（分）"
               onChange={(e) => setDurMax(parseInt(e.target.value || 30, 10))}
               onBlur={(e) => apply(e.target.value)} />
      </div>
      <div className="info-box">勉強タスクは 30分 〜 {durMax}分 の範囲でランダムになります。</div>
    </div>
  )
}

// ---- ゲームブロック ----
function GameBlockEditor({ settings, save }) {
  const [game, setGame] = useState(null)
  const [blockTxt, setBlockTxt] = useState((settings.block_process_list ?? []).join('\n'))
  const [blockOn, setBlockOn] = useState(!!settings.block_enabled)
  useEffect(() => {
    api.getGameStatus().then(setGame).catch(() => {})
  }, [])
  return (
    <div>
      {game && (game.unlocked ? (
        <div className="success-box">現在: 🔓 解除中（ゲームはブロックされません）</div>
      ) : (
        <div className="warn-box">現在: 🔒 未解放（対象ゲームは起動しても終了させられます）</div>
      ))}
      <div className="caption">
        ブロックしたいゲームの実行ファイル名を1行に1つ入力（例: ShadowverseWB.exe）。
        名前は タスクマネージャー(Ctrl+Shift+Esc) の『詳細』タブで確認できます。大文字小文字は区別しません。
      </div>
      <textarea style={{ width: '100%', minHeight: 110, margin: '8px 0' }} aria-label="止めるゲームの実行ファイル名（1行に1つ）"
                value={blockTxt} onChange={(e) => setBlockTxt(e.target.value)} />
      <label style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
        <input type="checkbox" checked={blockOn}
               onChange={(e) => setBlockOn(e.target.checked)} /> ブロックを有効にする
      </label>
      {/* 制限中に一覧から外す・オフにする変更は本体が 423 で断る（その理由を出す） */}
      <button type="button" onClick={() => save({
        block_process_list: blockTxt.split('\n').map((x) => x.trim()).filter(Boolean),
        block_enabled: blockOn,
      }, 'ゲームブロック設定を保存しました ✅')}>💾 保存</button>
    </div>
  )
}

// ---- 背景画像URL ----
function BgUrlEditor({ settings, save }) {
  const [bgUrl, setBgUrl] = useState(settings.bg_url ?? '')
  return (
    <div>
      <div className="caption u-mb8">
        「カフェ画像」モードで使う背景画像のURL（画像アドレス）を設定します。
      </div>
      <input type="text" style={{ width: '100%', marginBottom: 8 }} aria-label="背景画像のURL"
             value={bgUrl} onChange={(e) => setBgUrl(e.target.value)}
             placeholder="https://…（画像のアドレス）" />
      <button type="button" onClick={() => save({ bg_url: bgUrl }, '保存しました ✅')}>💾 保存</button>
    </div>
  )
}

const EDITORS = {
  refresh: (p) => <EditList label="気分転換" keyName="refresh_list" {...p} />,
  goals: (p) => <GoalsEditor {...p} />,
  duration: (p) => <DurationEditor {...p} />,
  routine: (p) => <RoutineEditor {...p} />,
  gameblock: (p) => <GameBlockEditor {...p} />,
  bgurl: (p) => <BgUrlEditor {...p} />,
}

// only：どの画面か（IosShell.renderSub が渡す）
function EditPanel({ settings, onSettingsChange, showToast, only }) {
  // 保存：本体の返事を待ってから知らせる（success が空なら成功は知らせない）。戻り値は runAction と同じ
  const save = (changes, success) =>
    runAction(showToast, async () => onSettingsChange(await api.updateSettings(changes)), success)
  const render = EDITORS[only]
  if (!render) return null
  return <div className="ios-section-body">{render({ settings, save, showToast })}</div>
}

export default EditPanel
