// ESLint（flat config）。Vite の React テンプレートと同じ構成：
// 未定義の変数（no-undef）・未使用の変数・React のフックの規則を確認する。実行：npm run lint
// 未使用の変数はエラー。部品の中で部品を作る書き方（描くたびに作り直されて入力中の文字が消える）は禁止。
// Node.js の変数（process など）は設定ファイルだけ、テストの変数（describe・it・expect）はテストのファイルだけで使える
import js from '@eslint/js'
import globals from 'globals'
import react from 'eslint-plugin-react'
import reactHooks from 'eslint-plugin-react-hooks'

export default [
  { ignores: ['dist', 'node_modules'] },
  {
    files: ['**/*.{js,jsx}'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: { ...globals.browser },
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    settings: { react: { version: 'detect' } },
    plugins: { react, 'react-hooks': reactHooks },
    rules: {
      ...js.configs.recommended.rules,
      ...reactHooks.configs.recommended.rules,
      'react/jsx-uses-vars': 'error',
      'react/jsx-uses-react': 'off',
      'react/jsx-key': 'error',
      'react/no-unstable-nested-components': 'error',
      'no-unused-vars': ['error', { args: 'after-used', ignoreRestSiblings: true }],
      // 画面の文言の全角スペース（「　」）は意図したものなので、文字列・JSX の文言・コメントの中は対象外
      'no-irregular-whitespace': ['error', { skipStrings: true, skipTemplates: true, skipJSXText: true, skipComments: true }],
    },
  },
  {
    // 設定ファイル（Node.js で動く）
    files: ['eslint.config.js', 'vite.config.js', 'vite.*.config.js', 'vitest.config.js'],
    languageOptions: { globals: { ...globals.node } },
  },
  {
    // テスト（vitest。npm test）
    files: ['src/**/*.test.{js,jsx}'],
    languageOptions: { globals: { ...globals.vitest } },
  },
]
