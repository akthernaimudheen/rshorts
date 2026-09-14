import js from '@eslint/js'
import globals from 'globals'
import react from 'eslint-plugin-react'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{js,jsx}'],
    extends: [
      js.configs.recommended,
      reactHooks.configs['recommended-latest'],
      reactRefresh.configs.vite,
    ],
    plugins: { react },
    settings: { react: { version: 'detect' } },
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
      parserOptions: {
        ecmaVersion: 'latest',
        ecmaFeatures: { jsx: true },
        sourceType: 'module',
      },
    },
    rules: {
      // Core ESLint cannot see JSX. Without these two rules it was blind in
      // BOTH directions: `<motion.div>` did not count as a use of `motion`, so
      // no-unused-vars reported a used import as unused - and deleting it to
      // make lint pass crashed the Studio for every creator with
      // `ReferenceError: motion is not defined`, while no-undef stayed silent
      // about the now-undefined identifier. Only these two rules are enabled on
      // purpose; the full react preset would flood unrelated files.
      'react/jsx-uses-vars': 'error',
      'react/jsx-no-undef': 'error',
      // `catch (e)` / `catch (_)` with the error deliberately ignored is the
      // house style for best-effort localStorage and fetch calls.
      'no-unused-vars': ['error', {
        varsIgnorePattern: '^[A-Z_]', argsIgnorePattern: '^_', caughtErrors: 'none',
      }],
      // Contexts and modals export a hook or a constant next to the component.
      'react-refresh/only-export-components': ['error', { allowConstantExport: true }],
    },
  },
  {
    // The entry point mounts a few one-off components; nothing here hot-reloads.
    files: ['src/main.jsx'],
    rules: { 'react-refresh/only-export-components': 'off' },
  },
  {
    files: ['vite.config.js', 'vite-plugin-seo.js', 'seo/**/*.js'],
    languageOptions: { globals: { ...globals.node } },
  },
])
