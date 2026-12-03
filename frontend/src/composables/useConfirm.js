import { reactive } from 'vue'

export function useConfirm() {
  const state = reactive({
    open: false,
    title: '确认操作',
    message: '',
    confirmText: '确定',
    cancelText: '取消',
    danger: false
  })

  let resolver = null

  function ask(options = {}) {
    return new Promise((resolve) => {
      resolver = resolve
      Object.assign(state, {
        title: '确认操作',
        message: '',
        confirmText: '确定',
        cancelText: '取消',
        danger: false,
        ...options
      })
      state.open = true
    })
  }

  function settle(value) {
    state.open = false
    const resolve = resolver
    resolver = null
    if (resolve) resolve(value)
  }

  return {
    state,
    ask,
    accept: () => settle(true),
    cancel: () => settle(false)
  }
}
