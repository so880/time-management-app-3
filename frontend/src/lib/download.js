// ブラウザでファイルとして保存させる（a 要素の download 属性。設定とマネーで使う）
// URL はクリックの処理が終わってから解放する（すぐ解放すると保存が始まらないブラウザがある）
export function downloadBlob(blob, filename) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 0)
}
