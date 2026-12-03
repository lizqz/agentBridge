/**
 * 低版本浏览器兼容垫片。
 *
 * 基线见 vite.config.ts：Chrome/Edge 93+。该版本已原生支持 optional chaining、
 * 空值合并与赋值、Object.hasOwn、Array.prototype.at、String.replaceAll、
 * crypto.randomUUID、Intl.Segmenter、ResizeObserver 等，无需再补。
 * 仅剩 Array.prototype.findLast / findLastIndex（Chrome 97）需要垫片，
 * 代码预览（Monaco）会用到；主线程与 worker 都引入本文件。
 * 补丁先检测原生实现，现代浏览器上不会生效。
 */

function define(target: object, name: string, value: unknown) {
  if (name in target) return
  Object.defineProperty(target, name, { value, writable: true, configurable: true })
}

type ArrayPredicate = (value: never, index: number, array: never[]) => unknown

define(Array.prototype, 'findLast', function findLast(this: unknown[], predicate: ArrayPredicate) {
  for (let index = this.length - 1; index >= 0; index -= 1) {
    if (predicate(this[index] as never, index, this as never[])) return this[index]
  }
  return undefined
})

define(Array.prototype, 'findLastIndex', function findLastIndex(this: unknown[], predicate: ArrayPredicate) {
  for (let index = this.length - 1; index >= 0; index -= 1) {
    if (predicate(this[index] as never, index, this as never[])) return index
  }
  return -1
})
