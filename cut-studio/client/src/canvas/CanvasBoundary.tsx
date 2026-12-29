import { Component, type ReactNode } from 'react'

export class CanvasBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed
      ? <p role="alert" style={{ padding: 24 }}>画布组件无法打开，请切到其他标签。已存画布可在重新加载后继续编辑。</p>
      : this.props.children
  }
}
