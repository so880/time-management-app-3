// 📷 在席判定・カメラ
// 上から：いまの状態 → カメラの映り方を確かめる → 調整 → 今日の在席（帯＋習慣ごとの数え方）→ 直近7日
//        → 習慣ごとの設定（画角外・カメラ停止・記録だけ）
// 画像は保存せず、PC の外に出ない（時刻入り静止画の記録は 2026-11-19 に廃止）。在席判定は「顔が映っているか」だけで、何をしているかは見ない。
// 在席の確かめ（2026-11-10）：習慣の完了・ゲームの勉強目標に数えるのは、タイマーの分のうちカメラで席にいた分だけ
import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../../api.js'
import { usePolling } from '../../lib/usePolling.js'
import { hmToMin } from '../../lib/format.js'
import { gameWindowText } from '../../lib/constants.js'
import { usePolicy } from '../../lib/sharedPoll.js'
import { errorText, useAsyncAction } from '../../lib/useAsyncAction.js'
import { MINUTE_LABEL, habitCountText, statusTone } from '../../lib/presence.js'
import PresencePreview from './PresencePreview.jsx'
import PresenceCalibration from './PresenceCalibration.jsx'
import PresenceActivity from './PresenceActivity.jsx'

const SEG_CLASS = { P: 'present', A: 'absent', D: 'dark', N: 'unavail', L: 'photo', X: 'notstudy' }
// 監視する時間帯は本体の MONITOR_WINDOW（＝ゲームの時間帯。/api/policy の game_window）

// 監視する時間帯（win。既定 07:00〜21:00）の帯（席にいた＝緑、いなかった＝灰、暗い・カメラなし・写真の疑い、授業＝青）
function PresenceBar({ day, win }) {
  const start = hmToMin(win.start) ?? 0
  const span = (hmToMin(win.end) ?? 1440) - start || 1
  // 帯の左からの位置（%）。時刻でない値は左端
  const pos = (hm) => {
    const m = hmToMin(hm)
    return m == null ? 0 : Math.max(0, Math.min(100, ((m - start) / span) * 100))
  }
  return (
    <div className="pr-bar" role="img" aria-label="今日の在席の帯">
      {(day.classes ?? []).map((c, i) => (
        <div key={'c' + i} className="pr-seg class" title={`授業 ${c.start}〜${c.end} ${c.title}`}
             style={{ left: `${pos(c.start)}%`, width: `${Math.max(0.5, pos(c.end) - pos(c.start))}%` }} />
      ))}
      {(day.blocks ?? []).map((b, i) => (
        <div key={i} className={'pr-seg ' + (SEG_CLASS[b.status] ?? 'absent')}
             title={`${MINUTE_LABEL[b.status] ?? b.status} ${b.start}〜${b.end}（${b.minutes}分）`}
             style={{ left: `${pos(b.start)}%`, width: `${Math.max(0.5, pos(b.end) - pos(b.start))}%` }} />
      ))}
      {(day.habits ?? []).map((h, i) => (
        <div key={'h' + i} className="pr-habit" title={`${h.title} ${h.start}〜${h.end}`}
             style={{ left: `${pos(h.start)}%`, width: `${Math.max(0.5, pos(h.end) - pos(h.start))}%` }} />
      ))}
      <div className="pr-ticks">{['7', '10', '13', '16', '19', '21'].map((t) => <span key={t}>{t}時</span>)}</div>
    </div>
  )
}

// 📷 「使うカメラ」の選択肢：確認で見つかった一覧（無ければ 0〜4）。いまの設定値が一覧に無くても必ず入れる
function cameraChoices(cfg) {
  const found = cfg.camera?.last?.found
  const base = found && found.length
    ? found.map((f) => ({ index: f.index, label: `番号 ${f.index}（${f.width}×${f.height}）` }))
    : [0, 1, 2, 3, 4].map((i) => ({ index: i, label: `番号 ${i}` }))
  const cur = Number(cfg.camera_index ?? 0)
  if (!base.some((c) => c.index === cur)) base.push({ index: cur, label: `番号 ${cur}（いまの設定）` })
  return base.sort((a, b) => a.index - b.index)
}

function PresenceIos({ showToast }) {
  const [cfg, setCfg] = useState(null)
  const [day, setDay] = useState(null)
  const [week, setWeek] = useState(null)
  const [opts, setOpts] = useState([])
  const [run, busy] = useAsyncAction(showToast)
  const policy = usePolicy()
  const monitorText = gameWindowText(policy)
  const [testing, setTesting] = useState(false)   // 📷 カメラ確認の結果待ち（最長約25秒）
  // 画面を閉じたら、カメラ確認の待ち（3 秒ごとの読み込み）をやめる
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  // 裏の読み込み（失敗しても知らせない。前の表示のまま）
  const load = useCallback(async () => {
    try {
      const [c, d, w, o] = await Promise.all([
        api.getPresenceConfig(), api.getPresenceDay(), api.getPresenceWeek(), api.getHabitOptions(),
      ])
      if (!alive.current) return
      setCfg(c); setDay(d); setWeek(w); setOpts(o)
    } catch { /* 次の読み込みで直る */ }
  }, [])
  // 30秒ごとに読み直す
  usePolling(load, 30000, [load])

  // 📷 カメラを確認：ワーカーに1回撮らせて、明るさ・顔の数を表示する（結果が来るまで3秒ごとに読む）
  const testCamera = async () => {
    if (testing) return
    setTesting(true)
    try {
      await api.requestCameraTest()
      for (let i = 0; i < 12 && alive.current; i++) {
        await new Promise((r) => setTimeout(r, 3000))
        if (!alive.current) break
        const c = await api.getPresenceConfig()
        if (!alive.current) break
        setCfg(c)
        if (c.camera?.last && !c.camera.test_pending) break
      }
    } catch (e) { if (alive.current) showToast?.(errorText(e)) }
    finally { if (alive.current) setTesting(false) }
  }

  const save = (body) => run(async () => { setCfg(await api.setPresenceConfig(body)); await load() })
  // 試運転に戻す（数える分が増える＝弱める変更：制限中は本体が 423 で断る・翌日から）
  const stopEnforce = () => {
    if (!window.confirm('在席判定を明日から試運転に戻しますか？（席にいなかった時間も数えるようになります）')) return
    run(async () => { setCfg(await api.stopPresenceEnforce()); await load() })
  }

  const saveOpt = async (o, offCamera, minMinutes, recordOnly = !!o.record_only, cameraOff = !!o.camera_off) => {
    try {
      const r = await api.setHabitOption(o.title, offCamera, minMinutes, recordOnly, cameraOff)
      showToast?.(r.pending ? `「${o.title}」の変更は明日（${r.since}）から有効になります` : `「${o.title}」を保存しました`)
      await load()
    } catch (e) { showToast?.(errorText(e)) }
  }

  if (!cfg) return <div className="caption">読み込み中…</div>
  const st = cfg.status ?? {}
  const dark = cfg.thresholds?.dark ?? 10
  const lastOk = cfg.camera?.last && cfg.camera.last.ok && (cfg.camera.last.brightness ?? 0) >= dark && cfg.camera.last.faces > 0

  return (
    <div className="presence-page">
      {/* いまの状態 */}
      <div className="ios-widget">
        <div className="w-label">いまの状態</div>
        <div className="lock-row">
          <span>在席判定</span>
          <label className="switch-row">
            <span className="caption">{cfg.enabled ? 'オン' : 'オフ'}</span>
            <input type="checkbox" checked={!!cfg.enabled} disabled={busy}
                   onChange={(e) => save({ presence_enabled: e.target.checked })} />
          </label>
        </div>
        {cfg.enabled_pending === false && <div className="caption">{cfg.enabled_since} からオフになります（オフにする変更は翌日から）</div>}
        {cfg.enabled && (
          <div className="lock-row">
            <span>数え方</span>
            <span className={'pr-mode ' + (cfg.mode === 'on' ? 'on' : 'trial')}>{cfg.mode === 'on' ? '本番' : '試運転中'}</span>
          </div>
        )}
        {cfg.enabled && <div className="caption">{cfg.mode_label}</div>}
        {cfg.enabled && (cfg.mode === 'on' || cfg.trial_until) && !cfg.enforce_stop_from && (
          <div className="edit-row u-mt4">
            <button type="button" className="small" disabled={busy} onClick={stopEnforce}>試運転に戻す</button>
            <span className="caption">明日から試運転になります（制限中はできません）。本番にするには、もう一度調整を終えてください</span>
          </div>
        )}
        {cfg.enabled && <div className={'pv-status ' + statusTone(st.code)} role="status">{st.label}</div>}
        <div className="caption u-mt4">
          {cfg.enabled
            ? `いま：${cfg.label}`
            : `オンにすると、${monitorText}（授業・面接の特例を除く）の間だけ Webカメラで「顔が映っているか」を判定します。`}
        </div>
        <div className="caption">
          本番になると、習慣の完了とゲームの勉強目標には、タイマーで計測した時間のうち、カメラで席にいた分だけを数えます（席にいた時間）。
          試運転中は判定して表示するだけで、タイマーの時間をそのまま数えます。下の「調整」を終えると、翌日から本番になります。
          1分ごとに判定し、半分以上の時間で顔が映っていれば席にいた分です。席を離れても2分までなら数えます。
          暗い（カバー）・カメラが使えない・写真の疑い（5分間まったく動かず操作も無い）の分は数えません。
          授業・面接の前後・特例の時間はカメラを使わないので、その間のタイマーの分も数えません。
          在席判定をオフにする変更は、制限中はできず、翌日から有効です。
        </div>
        {(cfg.camera_off_windows ?? []).length > 0 && (
          <div className="caption">今日カメラを止める時間（タイマーの分は数えません）：{cfg.camera_off_windows.map((w) => `${w.start}〜${w.end} ${w.title}`).join('、')}</div>
        )}
        <div className="caption">画像は保存・送信しません。何をしているかは判定しません。</div>
        <div className="edit-row u-mt8">
          <button type="button" className="small" disabled={testing} onClick={testCamera}>
            {testing ? '確認中…（最長25秒）' : 'カメラを確認する'}
          </button>
          <span className="caption">カメラを1回開いて、映っているか・顔が検出できるかを調べます</span>
        </div>
        {cfg.camera?.last && (
          <div className={'info-box' + (lastOk ? '' : ' warn')} style={{ marginTop: 6 }}>
            {cfg.camera.last.at}：{cfg.camera.last.ok
              // 大きさ・方式が取れなかったときは「?×?（-）」と出さずに省く（壊れた表示に見えるため）
              ? [cfg.camera.last.width && cfg.camera.last.height ? `映像 ${cfg.camera.last.width}×${cfg.camera.last.height}${cfg.camera.last.backend ? `（${cfg.camera.last.backend}）` : ''}` : '映像の大きさは不明',
                 cfg.camera.last.brightness != null ? `明るさ ${cfg.camera.last.brightness}/255` : '', `顔 ${cfg.camera.last.faces ?? 0} 人`].filter(Boolean).join('・')
              : `失敗：${cfg.camera.last.error || ''}`}
            <div className="caption u-mt4">{cfg.camera.note}</div>
          </div>
        )}
        {!cfg.camera?.last && cfg.camera?.test_pending && <div className="caption u-mt6">ワーカーの返事を待っています…</div>}
        {/* 使うカメラの番号（settings.camera_index）。「カメラを確認する」で見つかった一覧から選ぶ */}
        <div className="lock-row u-mt8">
          <span>使うカメラ</span>
          <select value={cfg.camera_index ?? 0} disabled={busy}
                  onChange={(e) => save({ camera_index: Number(e.target.value) })}>
            {cameraChoices(cfg).map((c) => (
              <option key={c.index} value={c.index}>{c.label}</option>
            ))}
          </select>
        </div>
        {cfg.camera?.last?.found && (
          <div className="caption">
            {cfg.camera.last.found.length
              ? `見つかったカメラ：${cfg.camera.last.found.map((f) => `番号 ${f.index}（${f.width}×${f.height}・${f.backend || '-'}）`).join('、')}`
              : '番号 0〜4 に開けるカメラが見つかりませんでした'}
          </div>
        )}
        <div className="caption">番号を変えたあとは、次の確認（最長20秒）から新しいカメラを使います。環境変数 FC_CAMERA_INDEX が設定されているときはそちらが優先されます。</div>
      </div>

      <PresencePreview showToast={showToast} />

      <PresenceCalibration showToast={showToast} onApplied={load} />

      <PresenceActivity showToast={showToast} />

      {/* 今日の在席 */}
      <div className="ios-widget">
        <div className="w-label">今日の在席</div>
        {day && day.monitored_min === 0 && <div className="caption">まだ記録がありません{cfg.enabled ? '（監視時間になると自動で始まります）' : ''}</div>}
        {day && day.monitored_min > 0 && (
          <>
            <div className="pr-summary">
              <span className="w-big">{day.rate}<span className="w-unit">%</span></span>
              <span className="w-sub">
                席にいた {day.present_min}分 ／ いなかった {day.absent_min}分
                {day.dark_min > 0 && ` ／ 暗い ${day.dark_min}分`}
                {day.unavailable_min > 0 && ` ／ カメラが使えない ${day.unavailable_min}分`}
                {day.photo_min > 0 && ` ／ 写真の疑い ${day.photo_min}分`}
              </span>
            </div>
            <PresenceBar day={day} win={policy.game_window} />
            <div className="pr-legend">
              <span><i className="present" />席にいた</span><span><i className="absent" />いなかった</span>
              <span><i className="dark" />暗い・カメラなし</span><span><i className="photo" />写真の疑い</span>
              <span><i className="notstudy" />勉強ではない（本番の判定）</span>
              <span><i className="class" />授業（監視しない）</span><span><i className="habit" />習慣の時間帯</span>
            </div>
          </>
        )}
        {day?.study && (
          <div className="lock-row u-mt8">
            <span>今日の勉強（ゲームの目標に数える分）</span>
            <span><strong>{day.study.counted}分</strong><span className="caption">（席にいた時間。計測 {day.study.measured}分）</span></span>
          </div>
        )}
        {day && (day.habits ?? []).length > 0 && (
          <div className="pr-habits">
            {day.habits.map((h) => (
              <div key={h.title} className="pr-habit-row">
                <span className="pr-habit-name">{h.done ? '完了' : '未完了'}・{h.title}<span className="caption">　{h.start}〜{h.end}</span>{h.record_only && <span className="brief-chip">記録のみ</span>}</span>
                <span className="caption">{habitCountText(h)}</span>
              </div>
            ))}
          </div>
        )}
        <div className="caption u-mt6">いなかった＝サボりとは限りません（トイレ・来客・画角外の作業など）。2分までの離席は数えます。</div>
      </div>

      {/* 直近7日 */}
      {week && (
        <div className="ios-widget">
          <div className="w-label">直近7日の在席率</div>
          <div className="week-bars">
            {week.days.map((d) => (
              <div className="wb-col" key={d.date}>
                <div className="wb-val">{d.rate != null ? `${d.rate}%` : ''}</div>
                <div className="wb-bar" style={{ height: `${Math.max(6, ((d.rate ?? 0) / 100) * 56)}px`,
                                                 background: d.rate == null ? 'var(--chart-grid)' : d.rate >= 50 ? 'var(--rate-ok)' : 'var(--rate-mid)' }} />
                <div className="wb-day">{d.label}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 習慣ごとの設定 */}
      <div className="ios-widget">
        <div className="w-label">習慣ごとの完了のしかた</div>
        <div className="caption u-mb6">
          ふつうの習慣：タイマーで計測した時間のうち、カメラで席にいた時間（今日の合計）が時間帯の長さに達すると完了。
          画角外の習慣（筋トレなど）：小窓のタイマーで「最低時間」以上やったときに完了（カメラは使いません）。
          「カメラ停止」：その時間帯はカメラを開かず（AI面接の練習など）、タイマーだけで数えます。
          面接・面談・選考などの予定（Google とアプリの予定）の前後60分も自動でカメラを止めます（その間のタイマーの分は数えません）。
          「記録のみ」の習慣：解放条件（ゲーム・サイト制限の解除）に入れず、全画面ロックも出しません。チェックで記録できます。
          タイマーだけで数える方向の変更（画角外・カメラ停止・記録のみにする、最低時間を短くする）は、制限中はできず、翌日から有効です。
        </div>
        {opts.length === 0 && <div className="caption">習慣がまだありません（その他 › 習慣 で登録）</div>}
        {opts.map((o) => (
          <div key={o.title} className="pr-opt-row">
            <span className="pr-opt-name">{o.title}<span className="caption">　{o.start && o.end ? `${o.start}〜${o.end}` : '時間帯なし'}（{o.window_minutes}分）</span>{o.record_only && <span className="brief-chip">記録のみ</span>}</span>
            <label className="pr-opt-ctl">
              <input type="checkbox" checked={!!o.record_only}
                     onChange={(e) => saveOpt(o, false, 0, e.target.checked)} />
              記録のみ
            </label>
            {!o.record_only && (
              <label className="pr-opt-ctl">
                <input type="checkbox" checked={!!o.off_camera}
                       onChange={(e) => saveOpt(o, e.target.checked, e.target.checked ? (o.min_minutes || Math.min(o.window_minutes, 20)) : 0)} />
                画角外
              </label>
            )}
            {o.start && o.end && (
              <label className="pr-opt-ctl" title="この時間帯はカメラを開きません（AI面接の練習など、他のアプリがカメラを使うとき）。完了はタイマーだけで数えます">
                <input type="checkbox" checked={!!o.camera_off}
                       onChange={(e) => saveOpt(o, !!o.off_camera, o.min_minutes || 0, !!o.record_only, e.target.checked)} />
                カメラ停止
              </label>
            )}
            {o.off_camera && (
              <label className="pr-opt-ctl">
                最低
                <input type="number" min="10" max={o.window_minutes} step="5" defaultValue={o.min_minutes || o.window_minutes}
                       style={{ width: 70 }} aria-label="最低時間（分）"
                       onBlur={(e) => { const v = parseInt(e.target.value, 10); if (v && v !== o.min_minutes) saveOpt(o, true, v) }} />
                分
              </label>
            )}
            {o.pending && <span className="caption">→ {o.since} から {o.pending.record_only ? '記録のみ' : o.pending.off_camera ? `画角外・${o.pending.min_minutes}分` : o.pending.timer_only ? 'タイマーだけで数える' : 'ふつう'}</span>}
          </div>
        ))}
      </div>
    </div>
  )
}

export default PresenceIos
