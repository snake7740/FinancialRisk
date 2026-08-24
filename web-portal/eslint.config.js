// ESLint 9 扁平配置（vue3 推荐 + prettier 配合）
import pluginVue from 'eslint-plugin-vue'
import prettier from '@vue/eslint-config-prettier'

export default [
  { ignores: ['dist/**', 'node_modules/**'] },
  ...pluginVue.configs['flat/recommended'],
  prettier,
  {
    files: ['src/**/*.{js,vue}'],
    rules: {
      // 项目契约纪律：api.js 函数名与 openapi operationId 对齐，禁用未使用变量
      'no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
      'vue/multi-word-component-names': 'off', // 单文件视图命名与路由对齐
      'vue/no-v-html': 'off',                  // 知识条目渲染（内容为已发布白名单）
    },
  },
]
