// 定期読み込みのフック：fn を「すぐ1回」＋「intervalMs ごと」に呼ぶ。
// 各画面に同じ形（let alive = true … setInterval … return () => { alive = false; clearInterval(id) }）が
// 何か所もあったので1つにまとめた。
//   - fn には isAlive() を渡す。画面を閉じた（アンマウントした）あとに届いた結果で state を書き換えないよう、
//     非同期の結果を反映する前に isAlive() を確かめる
//   - deps が変わったら、タイマーを張り直してすぐ1回読み直す（useEffect の依存配列と同じ意味）
//   - fn は ref で最新のものを呼ぶので、呼び出し側で useCallback にしなくてよい
//   - opts.refreshOn：このイベント（window）が来たらすぐ読み直す（例：['fc-todo-changed', 'focus']）
//   - opts.onVisible：画面が見えるようになったら（タブを戻したら）すぐ読み直す
//   - 裏の読み込みなので、失敗しても知らせない（呼び出し側で .catch(() => {})）
// 使い方：usePolling((isAlive) => api.getX().then((x) => { if (isAlive()) setX(x) }).catch(() => {}), 60000, [])
import { useEffect, useRef } from 'react'

export function usePolling(fn, intervalMs, deps = [], { refreshOn = [], onVisible = false } = {}) {
  const fnRef = useRef(fn)
  // 描画のたびに最新の fn を覚えておく（下のタイマーより先に実行されるよう、こちらを先に書く）
  useEffect(() => {
    fnRef.current = fn
  })

  const eventsKey = refreshOn.join(',')
  useEffect(() => {
    let alive = true
    const isAlive = () => alive
    const run = () => fnRef.current(isAlive)
    const onVis = () => { if (document.visibilityState === 'visible') run() }
    run()
    const id = setInterval(run, intervalMs)
    const events = eventsKey ? eventsKey.split(',') : []
    events.forEach((e) => window.addEventListener(e, run))
    if (onVisible) document.addEventListener('visibilitychange', onVis)
    return () => {
      alive = false
      clearInterval(id)
      events.forEach((e) => window.removeEventListener(e, run))
      if (onVisible) document.removeEventListener('visibilitychange', onVis)
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- 張り直す条件は呼び出し側が deps で決める（useEffect と同じ）
  }, [intervalMs, eventsKey, onVisible, ...deps])
}
