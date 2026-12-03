import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { cancelCompare, COMPARE_ROLES, type CompareRole, type CompareView as CompareData, type FrameInfo, type SeatCounts } from '../api/client'
import { download, recordingMime, recordReplay, type ExportSnapshot } from '../lib/exportVideo'
import { cachedFrame, loadFrame, onFrameLoaded, prefetch } from '../lib/frameCache'
import { formatCount } from '../lib/format'
import type { LiveFrame } from '../lib/live'
import { paintFrame } from '../lib/framePaint'
import { pickIndex, sampleFrames, stepAt } from '../lib/replay'
import { useCompare } from '../state/useCompare'
import { useHexes } from '../state/useHexes'
import { usePanelBorders } from '../state/usePanelBorders'
import { usePlayback } from '../state/usePlayback'
import { useStates } from '../state/useStates'
import CompareMaps, { type MapPanel, type Rect } from './CompareMaps'
import PanelHeader, { INDIA_INK, NDA_INK, ROLE_TITLE, seatsOf } from './PanelHeader'
import RecentCompares from './RecentCompares'
import ReplayBar from './ReplayBar'
import ViewSwitch from './ViewSwitch'

/** One replay, start to end, takes this long. A run of any length plays in the same time. */
const REPLAY_MS = 16_000
const NOTICE = 'Synthetic data — not real demographics or results.'
const TERMINAL = ['done', 'failed', 'cancelled']

let paintVersion = 0

export default function CompareView({ id }: { id: number | null }) {
  return (
    <div className="flex h-dvh min-w-0 flex-col bg-paper text-ink">
      {id === null ? (
        <>
          <TopBar />
          <RecentCompares />
        </>
      ) : (
        <Comparison id={id} />
      )}
    </div>
  )
}

function TopBar({ children }: { children?: React.ReactNode }) {
  return (
    <div className="flex min-h-16 shrink-0 items-center gap-6 border-b border-rule px-6 py-2">
      <h1 className="text-xl font-semibold tracking-tight">Hexmander</h1>
      <ViewSwitch current="compare" />
      {children}
    </div>
  )
}

function startWords(view: CompareData): string {
  const plan = view.initial_plan
  if (plan.kind === 'baseline') return plan.level === 'AC' ? 'the real assembly constituencies' : 'the real Lok Sabha seats'
  if (plan.kind === 'run') return `the plan of run ${plan.run_id}`
  return `a random plan (seed ${view.seed})`
}

function setupLine(view: CompareData): string {
  const seats =
    view.new_seats > 0 ? `${formatCount(view.base_seats)} seats plus ${formatCount(view.new_seats)} new` : `${formatCount(view.base_seats)} seats`
  const parts = [
    `${seats} from ${startWords(view)}`,
    `scenario ${view.scenario_id}`,
    view.steps ? `${formatCount(view.steps)} steps` : null,
    `seed ${view.seed}`,
    view.tolerance === null ? null : `population within ±${Math.round(view.tolerance * 100)}%`,
  ]
  return parts.filter(Boolean).join(', ')
}

const countsText = (c: SeatCounts) => `NDA ${c.NDA} – ${c.INDIA} INDIA`

function usePanel(ids: readonly string[] | null, frame: LiveFrame | null, live: boolean) {
  const paint = useMemo(() => (frame ? { colors: paintFrame(frame), version: ++paintVersion } : null), [frame])
  const borders = usePanelBorders(ids, frame, live)
  return { paint, borders }
}

function Comparison({ id }: { id: number }) {
  const data = useCompare(id)
  const [statesResult] = useStates()
  const { view } = data
  const [hexes, retryHexes] = useHexes(useMemo(() => (view ? [view.state] : []), [view?.state]), view?.res)
  const hexEntry = view ? hexes[view.state] : undefined
  const hexSet = hexEntry?.status === 'ready' ? hexEntry.data : null
  const playback = usePlayback(REPLAY_MS, 1)
  const [, bump] = useState(0)
  const [cancelling, setCancelling] = useState(false)
  const [exportState, setExportState] = useState({ busy: false, progress: 0, error: null as string | null })
  const slotsRef = useRef<Rect[]>([])
  const hostRef = useRef<HTMLDivElement>(null)

  useEffect(() => onFrameLoaded(() => bump((n) => n + 1)), [])

  const steps = view?.steps ?? null
  const stateName = (view && statesResult.status === 'ready' && statesResult.states.find((s) => s.code === view.state)?.name) || view?.state || ''

  // The replay of each run: its stored frames, thinned to a bounded number.
  const sampled = useMemo(
    () => Object.fromEntries(COMPARE_ROLES.map((role) => [role, data.lists[role] ? sampleFrames(data.lists[role]!) : null])) as Record<CompareRole, FrameInfo[] | null>,
    [data.lists],
  )
  const ended = view ? COMPARE_ROLES.every((r) => TERMINAL.includes(view.runs[r].status)) : false
  const replayRoles = COMPARE_ROLES.filter((r) => (sampled[r]?.length ?? 0) > 1)
  const ready = ended && COMPARE_ROLES.every((r) => view!.runs[r].status === 'failed' || sampled[r] !== null) && replayRoles.length > 0

  // Fetch every frame the replay will need, once the runs have ended, so playing and scrubbing never wait.
  const runIds = view ? COMPARE_ROLES.map((r) => view.runs[r].id).join(',') : ''
  useEffect(() => {
    if (!ready || !view) return
    const controller = new AbortController()
    for (const role of replayRoles) {
      void prefetch(view.runs[role].id, sampled[role]!.map((f) => f.seq), controller.signal, () => {})
    }
    return () => controller.abort()
    // `ready` and the run ids say which frames; the lists themselves are new objects on every poll
  }, [ready, runIds])

  const needed = replayRoles.reduce((n, r) => n + sampled[r]!.length, 0)
  const loaded = view ? replayRoles.reduce((n, r) => n + sampled[r]!.filter((f) => cachedFrame(view.runs[r].id, f.seq)).length, 0) : 0

  // The frame each panel shows: the live frame while its run goes, then the stored frame at the slider's position.
  const last = useRef<Partial<Record<CompareRole, LiveFrame>>>({})
  const position = playback.position
  const picks = COMPARE_ROLES.map((r) => (sampled[r] ? sampled[r]![pickIndex(sampled[r]!, position, steps)]?.seq ?? -1 : -1)).join(',')
  const shown = useMemo(() => {
    const out: Partial<Record<CompareRole, LiveFrame>> = {}
    COMPARE_ROLES.forEach((role, i) => {
      const run = view?.runs[role]
      const seq = Number(picks.split(',')[i])
      let frame: LiveFrame | undefined
      if (run && seq >= 0 && sampled[role]) {
        frame = cachedFrame(run.id, seq)
        if (!frame) {
          void loadFrame(run.id, seq).catch(() => {})
          frame = last.current[role] ?? data.frames[role]
        }
      } else {
        frame = data.frames[role]
      }
      if (frame) {
        out[role] = frame
        last.current[role] = frame
      }
    })
    return out
    // `bump` re-renders when a frame arrives; `picks` says which frame each panel wants
  }, [picks, data.frames, view, sampled, loaded])

  const ids = hexSet?.ids ?? null
  const anyLive = view ? COMPARE_ROLES.some((r) => !TERMINAL.includes(view.runs[r].status)) : false
  const a = usePanel(ids, shown.favour_nda ?? null, anyLive || playback.playing)
  const b = usePanel(ids, shown.fair ?? null, anyLive || playback.playing)
  const c = usePanel(ids, shown.favour_india ?? null, anyLive || playback.playing)
  const painted = { favour_nda: a, fair: b, favour_india: c }

  const start: SeatCounts | null = useMemo(() => {
    if (view?.start) return view.start.seats
    for (const role of COMPARE_ROLES) {
      const s = shown[role]?.header.initial_seats
      if (s) return s
    }
    return null
  }, [view?.start, shown])

  const panels: MapPanel[] = useMemo(
    () =>
      COMPARE_ROLES.map((role) => {
        const seats = view ? seatsOf(shown[role] ?? null, view.runs[role]) : null
        return {
          role,
          colors: painted[role].paint?.colors ?? null,
          version: painted[role].paint?.version ?? 0,
          borders: painted[role].borders,
          label: `${ROLE_TITLE[role]} plan${seats ? `: NDA ${seats.NDA}, INDIA ${seats.INDIA}` : ''}`,
        }
      }),
    [a.paint, a.borders, b.paint, b.borders, c.paint, c.borders, view, shown],
  )

  // Only a real (baseline) start is 'the real map'; a random plan or another run's plan is just the starting plan.
  const realStart = view?.initial_plan.kind === 'baseline'
  const startName = realStart ? 'the real map' : 'the starting plan'
  const stepLabel =
    position <= 0 ? (realStart ? 'The real map' : 'The starting plan') : position >= 1 ? `Final plans${steps ? `, step ${formatCount(steps)}` : ''}` : `Step ${formatCount(stepAt(position, steps) ?? 0)} of ${formatCount(steps ?? 0)}`

  const snapshot = useCallback((): ExportSnapshot => {
    return {
      heading: `${stateName}: one start, three goals`,
      detail: view ? setupLine(view) : '',
      realMap: start ? countsText(start) : '',
      realMapNote: realStart ? 'Real map, the start of every run' : 'Starting plan of every run',
      roles: COMPARE_ROLES.map((role) => {
        const frame = shown[role]
        const run = view!.runs[role]
        const seats = seatsOf(frame ?? null, run)
        const m = frame?.header.metrics ?? run.metrics
        const eg = m?.efficiency_gap
        const delta = seats && start ? seats.NDA - start.NDA : null
        return {
          title: ROLE_TITLE[role],
          seats,
          delta: delta === null ? '' : delta === 0 ? `Same NDA seats as ${startName}` : `${delta < 0 ? '−' : '+'}${Math.abs(delta)} NDA seats against ${startName}`,
          metrics: m
            ? [
                `Efficiency gap ${eg === null || eg === undefined ? 'n/a' : `${eg < 0 ? '−' : '+'}${(Math.abs(eg) * 100).toFixed(1)}%`}`,
                `Competitive seats ${m.competitive_seats}`,
              ]
            : [],
        }
      }),
      stepLabel,
      progress: playback.position,
      notice: NOTICE,
    }
  }, [stateName, view, start, shown, stepLabel, playback.position])
  const snapshotRef = useRef(snapshot)
  snapshotRef.current = snapshot
  const playingRef = useRef({ position, playing: playback.playing })
  playingRef.current = { position, playing: playback.playing }

  const abortExport = useRef<AbortController | null>(null)
  useEffect(() => () => abortExport.current?.abort(), [])
  const onExport = async () => {
    const host = hostRef.current
    // Deck makes its canvas after its GL device is ready, and a second small one for the device; the maps are on the larger.
    const canvas = host && [...host.querySelectorAll('canvas')].sort((p, q) => q.width * q.height - p.width * p.height)[0]
    if (!canvas || !host) return
    const controller = (abortExport.current = new AbortController())
    setExportState({ busy: true, progress: 0, error: null })
    try {
      const blob = await recordReplay({
        canvas,
        hostWidth: host.getBoundingClientRect().width,
        slots: slotsRef.current,
        snapshot: () => snapshotRef.current(),
        start: () => {
          playback.seek(0)
          window.setTimeout(playback.toggle, 150)
        },
        finished: () => playingRef.current.position >= 1 && !playingRef.current.playing,
        onProgress: (p) => setExportState((s) => ({ ...s, progress: p })),
        signal: controller.signal,
      })
      download(blob, `hexmander-compare-${id}.webm`)
      setExportState({ busy: false, progress: 1, error: null })
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError')) setExportState({ busy: false, progress: 0, error: (e as Error).message })
    }
  }

  const waiting = !view
    ? 'Loading…'
    : !ended
      ? 'Replay opens when all three finish.'
      : replayRoles.length === 0
        ? 'These runs stored no frames to replay.'
        : 'Loading the stored frames…'

  return (
    <>
      <TopBar>
        <div className="min-w-0 flex-1">
          {view ? (
            <>
              <p className="truncate text-base font-semibold">{`${stateName}: one start, three goals`}</p>
              <p className="truncate text-sm text-ink-muted" title={setupLine(view)}>
                {setupLine(view)}
              </p>
            </>
          ) : (
            <p role="status" className="text-sm text-ink-muted">
              {data.error ? '' : `Loading compare ${id}…`}
            </p>
          )}
        </div>
        {start && (
          <div className="shrink-0 text-right">
            <p className="text-sm text-ink-muted">{realStart ? 'Real map, the start' : 'Starting plan'}</p>
            <p className="text-base font-semibold tabular-nums">
              <span style={{ color: NDA_INK }}>{`NDA ${start.NDA}`}</span>
              {' – '}
              <span style={{ color: INDIA_INK }}>{`${start.INDIA} INDIA`}</span>
            </p>
          </div>
        )}
        {view && !ended && (
          <button
            type="button"
            disabled={cancelling}
            onClick={() => {
              setCancelling(true)
              void cancelCompare(id).finally(() => setCancelling(false))
            }}
            className="min-h-11 shrink-0 rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20 disabled:border-rule disabled:text-ink-muted disabled:hover:bg-transparent"
          >
            {cancelling ? 'Cancelling…' : 'Cancel all three'}
          </button>
        )}
      </TopBar>

      {data.error && !view && (
        <div role="alert" className="mx-6 mt-6 max-w-xl rounded-ctl border border-alert p-3 text-sm">
          <p className="font-semibold text-alert">{`Could not load compare ${id}`}</p>
          <p className="mt-1">{data.error}</p>
          <div className="mt-2 flex gap-2">
            <button type="button" onClick={data.retry} className="min-h-11 rounded-ctl border border-ink px-4 transition-colors hover:bg-ink/10 active:bg-ink/20">
              Retry
            </button>
            <a href="#/compare" className="flex min-h-11 items-center rounded-ctl border border-ink px-4 transition-colors hover:bg-ink/10 active:bg-ink/20">
              Open another compare
            </a>
          </div>
        </div>
      )}
      {data.error && view && (
        <p role="alert" className="mx-6 mt-2 text-sm text-alert">{`Lost contact with the API: ${data.error}. Trying again.`}</p>
      )}

      {view && (
        <div ref={hostRef} className="flex min-h-0 flex-1 flex-col px-0">
          <div className="grid shrink-0 grid-cols-3 gap-x-6 px-6 pt-4">
            {COMPARE_ROLES.map((role) => (
              <PanelHeader key={role} role={role} run={view.runs[role]} frame={shown[role] ?? null} start={start} startName={startName} steps={steps} />
            ))}
          </div>
          {hexSet ? (
            <CompareMaps ids={hexSet.ids} bounds={hexSet.bounds} panels={panels} slotsRef={slotsRef} />
          ) : (
            <div className="min-h-0 flex-1 px-6 py-4">
              {hexEntry?.status === 'error' ? (
                <div role="alert" className="max-w-xl rounded-ctl border border-alert p-3 text-sm">
                  <p className="font-semibold text-alert">Could not load the hex grid</p>
                  <p className="mt-1">{hexEntry.message}</p>
                  <button type="button" onClick={retryHexes} className="mt-2 min-h-11 rounded-ctl border border-ink px-4 transition-colors hover:bg-ink/10 active:bg-ink/20">
                    Retry
                  </button>
                </div>
              ) : (
                <p role="status" className="text-sm text-ink-muted">
                  Loading the hex grid…
                </p>
              )}
            </div>
          )}
        </div>
      )}
      {!view && <div className="flex-1" />}

      <footer className="shrink-0 border-t border-rule px-6 pt-2 pb-3">
        <ReplayBar
          position={position}
          playing={playback.playing}
          onSeek={playback.seek}
          onToggle={playback.toggle}
          ready={ready}
          waiting={waiting}
          loaded={loaded}
          needed={needed}
          label={stepLabel}
          steps={steps}
          exporter={{
            supported: recordingMime() !== null,
            busy: exportState.busy,
            progress: exportState.progress,
            error: exportState.error,
            onExport,
          }}
        />
        <div className="mt-1 flex items-baseline justify-between gap-6 text-sm">
          <p className="font-semibold">{NOTICE}</p>
          <p className="text-ink-muted">
            Each district is coloured by its winner, darker for a wider margin. Boundaries: geoBoundaries and DataMeet, CC BY 2.5 IN.
          </p>
        </div>
      </footer>
    </>
  )
}
