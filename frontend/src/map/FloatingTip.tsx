import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'

interface Props {
  x: number
  y: number
  container: RefObject<HTMLElement | null>
  children: ReactNode
}

const GAP = 14
const EDGE = 8

/** Tooltip beside the pointer, flipped and clamped so it stays inside the container. */
export default function FloatingTip({ x, y, container, children }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ left: x + GAP, top: y + GAP })

  // No dependency list: the tooltip's size changes with its content, not only with the pointer.
  useLayoutEffect(() => {
    const tip = ref.current
    const box = container.current
    if (!tip || !box) return
    const w = tip.offsetWidth
    const h = tip.offsetHeight
    const place = (at: number, size: number, limit: number) => {
      const after = at + GAP
      const wanted = after + size > limit - EDGE ? at - GAP - size : after
      return Math.max(EDGE, Math.min(wanted, limit - size - EDGE))
    }
    const left = place(x, w, box.clientWidth)
    const top = place(y, h, box.clientHeight)
    setPos((old) => (old.left === left && old.top === top ? old : { left, top }))
  })

  return (
    <div
      ref={ref}
      className="pointer-events-none absolute z-10 w-max rounded-ctl bg-ink px-3 py-2 text-sm text-paper shadow-md"
      style={pos}
    >
      {children}
    </div>
  )
}
