import { ArrowClockwise, WarningCircle } from '@phosphor-icons/react'
import { Component, type ErrorInfo, type ReactNode } from 'react'

type AppErrorBoundaryProps = {
  children: ReactNode
}

type AppErrorBoundaryState = {
  failed: boolean
}

export class AppErrorBoundary extends Component<AppErrorBoundaryProps, AppErrorBoundaryState> {
  state: AppErrorBoundaryState = { failed: false }

  static getDerivedStateFromError(): AppErrorBoundaryState {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('AgentBridge render failed', error, info.componentStack)
  }

  render() {
    if (!this.state.failed) return this.props.children

    return (
      <main className="app-error-screen" role="alert" aria-labelledby="app-error-title">
        <section>
          <WarningCircle size={30} weight="fill" aria-hidden="true" />
          <div>
            <h1 id="app-error-title">当前页面显示异常</h1>
            <p>本次选择尚未写入，重新加载后可继续操作。</p>
          </div>
          <button className="primary-button" type="button" onClick={() => window.location.reload()}>
            <ArrowClockwise size={18} aria-hidden="true" />重新加载
          </button>
        </section>
      </main>
    )
  }
}
