import vue from 'eslint-plugin-vue'
import ts from 'typescript-eslint'
import vueParser from 'vue-eslint-parser'
export default [
  { ignores: ['dist/**','node_modules/**'] },
  ...vue.configs['flat/essential'],
  ...ts.configs.recommended,
  { files: ['**/*.vue'], languageOptions: { parser: vueParser, parserOptions: { parser: ts.parser } } },
  { rules: { '@typescript-eslint/no-explicit-any':'off', 'vue/multi-word-component-names':'off' } },
]
