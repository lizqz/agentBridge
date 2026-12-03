// Monaco 的 worker 是独立运行环境，不会继承主线程的垫片，因此在这里先补齐再启动 worker。
import './polyfills'
import 'monaco-editor/editor/editor.worker'
